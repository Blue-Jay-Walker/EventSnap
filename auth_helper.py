import secrets
import base64
import hashlib
import logging
import json
import re
import threading
from typing import Optional
import urllib.parse
import requests
import streamlit as st
import streamlit.components.v1 as components
import hmac
import time
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from google.oauth2.credentials import Credentials
from config_secrets import get_google_oauth_config, get_app_secret_key

logger = logging.getLogger(__name__)

REVOKE_URL = "https://oauth2.googleapis.com/revoke"

SCOPES = [
    "https://www.googleapis.com/auth/calendar.app.created",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
]

AUTH_BASE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"

# HKDF domain-separation labels so every cryptographic context uses an isolated key
PURPOSE_OAUTH_STATE = b"eventsnap:oauth-state"
PURPOSE_TOKENS_COOKIE = b"eventsnap:cookie:google_tokens"
PURPOSE_PKCE_COOKIE = b"eventsnap:cookie:oauth_pkce"
PURPOSE_PENDING_SHARE = b"eventsnap:cookie:pending_share"
PURPOSE_RATE_LIMIT = b"eventsnap:rate-limit"
PURPOSE_DEVICE_ID = b"eventsnap:cookie:device_id"

# Cookie lifetimes (enforced both via browser max-age and server-side Fernet TTL)
TOKENS_COOKIE_MAX_AGE = 8 * 3600   # 8 hours
PKCE_COOKIE_MAX_AGE = 900          # 15 minutes
PENDING_SHARE_COOKIE_MAX_AGE = 600 # 10 minutes
DEVICE_ID_COOKIE_MAX_AGE = 30 * 86400  # 30 days
STATE_MAX_AGE = 900                # 15 minutes
STATE_MAX_FUTURE_SKEW = 60         # 1 minute clock-skew tolerance

_VALID_COOKIE_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _normalize_mode(mode: str) -> str:
    return "event"


def _derive_key(purpose: bytes) -> bytes:
    """Derive a 32-byte domain-separated key from APP_SECRET_KEY via HKDF-SHA256."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=purpose,
    ).derive(get_app_secret_key().encode("utf-8"))


def _get_fernet(purpose: bytes) -> Fernet:
    """Return a Fernet instance keyed uniquely for the given purpose."""
    key = base64.urlsafe_b64encode(_derive_key(purpose))
    return Fernet(key)


def _encrypt(data: str, purpose: bytes) -> str:
    """Encrypt a string with a purpose-specific Fernet key (AES-128-CBC + HMAC-SHA256)."""
    return _get_fernet(purpose).encrypt(data.encode("utf-8")).decode("ascii")


def _decrypt(data: str, purpose: bytes, ttl: Optional[int] = None) -> str:
    """Decrypt a Fernet-encrypted string with optional server-side TTL enforcement."""
    return _get_fernet(purpose).decrypt(data.encode("utf-8"), ttl=ttl).decode("utf-8")


def hash_user_identifier(raw_id: str) -> str:
    """Return a keyed SHA-256 hex digest for in-memory per-account rate limiting."""
    return hmac.new(
        _derive_key(PURPOSE_RATE_LIMIT),
        raw_id.strip().lower().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _pkce_pair() -> tuple[str, str]:
    """Generate a PKCE S256 (verifier, challenge) pair."""
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


def _pkce_challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )


def _cookie_security_attrs() -> str:
    """Use Secure flag on HTTPS deployments; omit on local http://localhost."""
    try:
        redirect_uri = get_google_oauth_config().get("redirect_uri", "")
        if redirect_uri.startswith("http://"):
            return "SameSite=Lax"
    except Exception:
        pass
    return "SameSite=Lax; Secure"


@st.cache_resource
def _get_pkce_store() -> dict:
    """Process-wide single-use PKCE verifier store (immune to iframe cookie blocking)."""
    return {"lock": threading.Lock(), "entries": {}}


def _compute_client_binding(client_ip: str = "", user_agent: str = "") -> str:
    """Compute a keyed hash binding an OAuth PKCE flow to the initiating client (IP + User-Agent)."""
    raw = f"{(client_ip or '').strip()}|{(user_agent or '').strip()}"
    return hmac.new(
        _derive_key(PURPOSE_PKCE_COOKIE),
        raw.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _save_pkce_verifier(nonce: str, verifier: str, client_binding: str = "") -> None:
    store = _get_pkce_store()
    now = time.time()
    with store["lock"]:
        entries = store["entries"]
        expired = [k for k, item in entries.items() if item[1] <= now]
        for k in expired:
            del entries[k]
        if len(entries) >= 2000:
            oldest_key = min(entries, key=lambda k: entries[k][1])
            del entries[oldest_key]
        entries[nonce] = (verifier, now + PKCE_COOKIE_MAX_AGE, client_binding)


def _pop_pkce_verifier(nonce: str) -> tuple[Optional[str], str]:
    if not nonce:
        return None, ""
    store = _get_pkce_store()
    now = time.time()
    with store["lock"]:
        entries = store["entries"]
        item = entries.pop(nonce, None)
        if not item or len(item) < 2:
            return None, ""
        verifier = item[0]
        expires_at = item[1]
        stored_binding = item[2] if len(item) >= 3 else ""
        if expires_at <= now:
            return None, ""
        return verifier, stored_binding


def _set_cookie(name: str, value: str, max_age: int) -> None:
    """Write a cookie to the browser via JavaScript."""
    if not _VALID_COOKIE_NAME_RE.match(name):
        raise ValueError("Invalid cookie name")
    js_name = json.dumps(name)
    js_val = json.dumps(value)
    sec_attrs = _cookie_security_attrs()
    components.html(
        f"""
        <script>
        const cookieStr = {js_name} + "=" + encodeURIComponent({js_val}) + "; path=/; max-age={int(max_age)}; {sec_attrs}";
        try {{ window.top.document.cookie = cookieStr; }} catch(e) {{}}
        try {{ window.parent.document.cookie = cookieStr; }} catch(e) {{}}
        try {{ document.cookie = cookieStr; }} catch(e) {{}}
        </script>
        """,
        height=1,
    )


def _delete_cookies(names: list[str]) -> None:
    """Delete one or more browser cookies in a single JS execution."""
    sec_attrs = _cookie_security_attrs()
    lines = []
    for name in names:
        if not _VALID_COOKIE_NAME_RE.match(name):
            raise ValueError("Invalid cookie name")
        js_name = json.dumps(name)
        lines.append(
            f'{{ const c = {js_name} + "=; path=/; max-age=0; {sec_attrs}"; '
            f'try {{ window.top.document.cookie = c; }} catch(e) {{}} '
            f'try {{ window.parent.document.cookie = c; }} catch(e) {{}} '
            f'try {{ document.cookie = c; }} catch(e) {{}} }}'
        )
    script_body = "\n".join(lines)
    components.html(f"<script>\n{script_body}\n</script>", height=1)


def generate_secure_state(mode: str) -> str:
    """Generate a cryptographically signed state parameter using an HKDF-derived key."""
    safe_mode = _normalize_mode(mode)
    state_key = _derive_key(PURPOSE_OAUTH_STATE)
    timestamp = int(time.time())
    random_part = secrets.token_urlsafe(16)
    payload = f"{random_part}__mode_{safe_mode}__time_{timestamp}"

    sig = hmac.new(state_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}__sig_{sig}"


def verify_secure_state(state: str) -> tuple[bool, str]:
    """Verify the signed state parameter and extract the mode.
    Returns (is_valid, mode)."""
    try:
        if not state or not isinstance(state, str):
            return False, "event"

        state_key = _derive_key(PURPOSE_OAUTH_STATE)

        if "__sig_" not in state:
            return False, "event"

        payload, sig = state.split("__sig_", 1)
        expected_sig = hmac.new(state_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()

        if not hmac.compare_digest(sig, expected_sig):
            return False, "event"

        parts = payload.split("__")
        mode = None
        timestamp = 0
        for part in parts:
            if part.startswith("mode_"):
                mode = part.split("_", 1)[1]
            elif part.startswith("time_"):
                timestamp = int(part.split("_", 1)[1])

        if mode != "event" or timestamp <= 0:
            return False, "event"

        now = time.time()
        if now - timestamp > STATE_MAX_AGE or timestamp > now + STATE_MAX_FUTURE_SKEW:
            return False, "event"

        return True, mode
    except Exception:
        return False, "event"


def get_login_url(mode: str = "event", client_ip: str = "", user_agent: str = "") -> str:
    """Build the Google OAuth authorization URL with PKCE bound to the browser cookie and client fingerprint."""
    safe_mode = _normalize_mode(mode)
    oauth_cfg = get_google_oauth_config()
    client_id = oauth_cfg["client_id"]
    redirect_uri = oauth_cfg["redirect_uri"]

    # Reuse state and PKCE verifier within the same pre-login session to avoid churning the PKCE store on reruns
    state = st.session_state.get("oauth_state")
    if not state or not verify_secure_state(state)[0]:
        state = generate_secure_state(safe_mode)
        st.session_state["oauth_state"] = state
    state_nonce = state.split("__", 1)[0]

    # Reuse verifier within the same pre-login session so reruns stay consistent with the cookie
    verifier = st.session_state.get("oauth_pkce_verifier")
    if not verifier:
        verifier, challenge = _pkce_pair()
        st.session_state["oauth_pkce_verifier"] = verifier
    else:
        challenge = _pkce_challenge(verifier)

    # Save PKCE verifier server-side (bound to client IP + User-Agent) and in encrypted browser cookie
    binding = _compute_client_binding(client_ip, user_agent)
    _save_pkce_verifier(state_nonce, verifier, client_binding=binding)
    set_pkce_cookie(verifier)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }

    return f"{AUTH_BASE_URL}?{urllib.parse.urlencode(params)}"


def exchange_code(
    code: str,
    returned_state: str = None,
    pkce_cookie: str = None,
    client_ip: str = "",
    user_agent: str = "",
) -> tuple[Credentials, str]:
    """Exchange authorization code for Google OAuth credentials with state + PKCE + browser/client binding.
    Returns (Credentials, verified_mode)."""
    is_valid, mode = verify_secure_state(returned_state)
    if not is_valid:
        logger.warning("OAuth state verification failed — possible CSRF attempt or expired session.")
        raise ValueError("Invalid or expired OAuth state. Please try logging in again.")

    state_nonce = returned_state.split("__", 1)[0] if isinstance(returned_state, str) else ""
    server_verifier, stored_binding = _pop_pkce_verifier(state_nonce)

    cookie_verifier = None
    if pkce_cookie:
        try:
            cookie_verifier = _decrypt(
                urllib.parse.unquote(pkce_cookie),
                purpose=PURPOSE_PKCE_COOKIE,
                ttl=PKCE_COOKIE_MAX_AGE,
            )
        except Exception:
            logger.warning("OAuth PKCE cookie could not be decrypted or expired.")
            raise ValueError("Login session expired or invalid. Please click Log In again.")

    if cookie_verifier:
        # Strongest path (Cloud Run / localhost): verify browser cookie and single-use server verifier match
        if server_verifier is not None and not hmac.compare_digest(server_verifier, cookie_verifier):
            logger.warning("OAuth PKCE cookie mismatch against server verifier — possible Login CSRF.")
            raise ValueError("Login session verification failed. Please click Log In again.")
        verifier = cookie_verifier
    elif server_verifier:
        # Streamlit Community Cloud path (proxy strips custom JS cookies): enforce single-use server verifier
        # strictly bound to the initiating client's IP + User-Agent (blocks cross-user Login CSRF).
        current_binding = _compute_client_binding(client_ip, user_agent)
        if not stored_binding or not hmac.compare_digest(stored_binding, current_binding):
            logger.warning("OAuth PKCE client binding mismatch — possible Login CSRF.")
            raise ValueError("Login session did not match this browser/device. Please click Log In again.")
        verifier = server_verifier
    else:
        logger.warning("OAuth PKCE verifier missing from both cookie and server store.")
        raise ValueError("Login session expired or not found. Please click Log In again.")

    oauth_cfg = get_google_oauth_config()
    data = {
        "code": code,
        "client_id": oauth_cfg["client_id"],
        "client_secret": oauth_cfg["client_secret"],
        "redirect_uri": oauth_cfg["redirect_uri"],
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }

    response = requests.post(TOKEN_URL, data=data, timeout=30)
    if not response.ok:
        err_code = "unknown_error"
        try:
            err_json = response.json()
            err_code = err_json.get("error", err_code)
            err_desc = err_json.get("error_description", "")
            logger.warning(f"Google OAuth token exchange failed ({response.status_code}): {err_code} - {err_desc}")
        except Exception:
            logger.warning(f"Google OAuth token exchange failed ({response.status_code}).")
        raise ValueError(f"Google OAuth rejected the login ({err_code}). Check your redirect_uri and OAuth credentials.")
    tokens = response.json()
    tokens["expiry_timestamp"] = time.time() + tokens.get("expires_in", 3600)

    granted_scopes = tokens.get("scope", "").split()

    creds = Credentials(
        token=tokens["access_token"],
        refresh_token=tokens.get("refresh_token"),
        token_uri=TOKEN_URL,
        client_id=oauth_cfg["client_id"],
        client_secret=oauth_cfg["client_secret"],
        scopes=granted_scopes or SCOPES,
    )

    st.session_state["google_tokens"] = tokens
    st.session_state.pop("oauth_pkce_verifier", None)
    st.session_state.pop("oauth_state", None)
    return creds, mode


def refresh_access_token(refresh_token: str) -> dict:
    """Refresh an expired Google access token using a refresh token."""
    oauth_cfg = get_google_oauth_config()
    data = {
        "client_id": oauth_cfg["client_id"],
        "client_secret": oauth_cfg["client_secret"],
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }

    response = requests.post(TOKEN_URL, data=data, timeout=30)
    response.raise_for_status()
    return response.json()


def revoke_token(token: str) -> bool:
    """Revoke a Google OAuth token (access or refresh) at Google's endpoint via POST body.
    Returns True if revocation succeeded, False otherwise."""
    try:
        response = requests.post(
            REVOKE_URL,
            data={"token": token},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=10,
        )
        if response.status_code == 200:
            logger.info("Google OAuth token revoked successfully.")
            return True
        else:
            logger.warning(f"Token revocation returned status {response.status_code}.")
            return False
    except Exception:
        logger.exception("Failed to revoke Google OAuth token.")
        return False


def set_pkce_cookie(verifier: str) -> None:
    """Store the PKCE code_verifier in a short-lived (15 min) encrypted browser cookie."""
    try:
        encrypted_val = _encrypt(verifier, purpose=PURPOSE_PKCE_COOKIE)
        _set_cookie("oauth_pkce", encrypted_val, max_age=PKCE_COOKIE_MAX_AGE)
    except Exception as e:
        logger.error(f"Failed to set PKCE cookie: {e}")


def delete_pkce_cookie() -> None:
    """Delete the temporary oauth_pkce cookie."""
    try:
        _delete_cookies(["oauth_pkce"])
    except Exception as e:
        logger.warning(f"Failed to delete PKCE cookie: {e}")


def complete_oauth_browser_cookies(tokens: dict) -> None:
    """Atomically set google_tokens, clear oauth_pkce, and strip ?code=&state= from the URL without reloading."""
    try:
        val_str = json.dumps(tokens)
        encrypted_val = _encrypt(val_str, purpose=PURPOSE_TOKENS_COOKIE)
        sec_attrs = _cookie_security_attrs()
        js_val = json.dumps(encrypted_val)
        components.html(
            f"""
            <script>
            (function() {{
                const setTok = "google_tokens=" + encodeURIComponent({js_val}) + "; path=/; max-age={int(TOKENS_COOKIE_MAX_AGE)}; {sec_attrs}";
                const delPkce = "oauth_pkce=; path=/; max-age=0; {sec_attrs}";
                for (const win of [window.top, window.parent, window]) {{
                    try {{ win.document.cookie = setTok; }} catch(e) {{}}
                    try {{ win.document.cookie = delPkce; }} catch(e) {{}}
                }}
                for (const win of [window.top, window.parent, window]) {{
                    try {{
                        const u = new URL(win.location.href);
                        if (u.searchParams.has("code") || u.searchParams.has("state")) {{
                            u.searchParams.delete("code");
                            u.searchParams.delete("state");
                            u.searchParams.delete("scope");
                            win.history.replaceState({{}}, "", u.pathname + u.search + u.hash);
                        }}
                    }} catch(e) {{}}
                }}
            }})();
            </script>
            """,
            height=1,
        )
    except Exception as e:
        logger.error(f"Failed to finalize OAuth browser cookies: {e}")


def set_tokens_cookie(tokens: dict) -> None:
    """Write the tokens to a browser cookie using JavaScript (valid for 8 hours, encrypted)."""
    try:
        val_str = json.dumps(tokens)
        encrypted_val = _encrypt(val_str, purpose=PURPOSE_TOKENS_COOKIE)
        _set_cookie("google_tokens", encrypted_val, max_age=TOKENS_COOKIE_MAX_AGE)
    except Exception as e:
        logger.error(f"Failed to set tokens cookie: {e}")


def get_tokens_from_cookie(cookie_val: str) -> Optional[dict]:
    """Decrypt and parse the tokens dictionary from the cookie value with server-side TTL check."""
    if not cookie_val:
        return None
    try:
        cookie_decoded = urllib.parse.unquote(cookie_val)
        decrypted_str = _decrypt(
            cookie_decoded,
            purpose=PURPOSE_TOKENS_COOKIE,
            ttl=TOKENS_COOKIE_MAX_AGE,
        )
        parsed = json.loads(decrypted_str)
        if not isinstance(parsed, dict) or not parsed.get("access_token"):
            return None
        return parsed
    except Exception as e:
        logger.warning(f"Failed to decrypt/parse tokens cookie: {e}")
        return None


def delete_tokens_cookie() -> None:
    """Delete the tokens browser cookie using JavaScript."""
    try:
        _delete_cookies(["google_tokens"])
    except Exception as e:
        logger.error(f"Failed to delete tokens cookie: {e}")


def clear_all_auth_cookies() -> None:
    """Delete session and share cookies in a single browser script (leaves oauth_pkce to be overwritten by login link)."""
    try:
        _delete_cookies(["google_tokens", "pending_share"])
    except Exception as e:
        logger.error(f"Failed to clear auth cookies: {e}")


def check_and_refresh_tokens(tokens: dict) -> tuple[dict, bool]:
    """Check if the access token is close to expiry, and refresh it if needed.
    Returns (updated_tokens, was_refreshed)."""
    expiry = tokens.get("expiry_timestamp", 0)
    if expiry - time.time() < 300:
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            raise ValueError("No refresh token available.")

        refreshed_data = refresh_access_token(refresh_token)
        tokens["access_token"] = refreshed_data["access_token"]
        tokens["expiry_timestamp"] = time.time() + refreshed_data.get("expires_in", 3600)
        return tokens, True
    return tokens, False


def encrypt_tokens(tokens: dict) -> str:
    """Encrypt a tokens dict to a URL-safe string for cookie storage."""
    return _encrypt(json.dumps(tokens), purpose=PURPOSE_TOKENS_COOKIE)


def set_pending_share_cookie(shared_text: str) -> None:
    """Temporarily store shared payload in an encrypted 10-minute cookie across OAuth redirect."""
    if not shared_text:
        return
    try:
        encrypted_val = _encrypt(shared_text[:4000], purpose=PURPOSE_PENDING_SHARE)
        _set_cookie("pending_share", encrypted_val, max_age=PENDING_SHARE_COOKIE_MAX_AGE)
    except Exception as e:
        logger.warning(f"Failed to set pending_share cookie: {e}")


def get_pending_share_from_cookie(cookie_val: str) -> str:
    """Decrypt pending shared text from temporary cookie with server-side TTL check."""
    if not cookie_val:
        return ""
    try:
        cookie_decoded = urllib.parse.unquote(cookie_val)
        return _decrypt(
            cookie_decoded,
            purpose=PURPOSE_PENDING_SHARE,
            ttl=PENDING_SHARE_COOKIE_MAX_AGE,
        )
    except Exception:
        return ""


def delete_pending_share_cookie() -> None:
    """Delete the temporary pending_share cookie."""
    try:
        _delete_cookies(["pending_share"])
    except Exception:
        pass


def get_or_issue_guest_device_id(existing_cookie: Optional[str]) -> str:
    """Return a stable, tamper-proof device ID for guest rate limiting (backed by an encrypted 30-day cookie)."""
    if existing_cookie:
        try:
            decoded = urllib.parse.unquote(existing_cookie)
            device_id = _decrypt(decoded, purpose=PURPOSE_DEVICE_ID, ttl=DEVICE_ID_COOKIE_MAX_AGE)
            if device_id:
                return device_id
        except Exception:
            pass

    session_dev_id = st.session_state.get("guest_device_id")
    if not session_dev_id:
        session_dev_id = secrets.token_hex(16)
        st.session_state["guest_device_id"] = session_dev_id

    try:
        encrypted_val = _encrypt(session_dev_id, purpose=PURPOSE_DEVICE_ID)
        _set_cookie("eventsnap_device_id", encrypted_val, max_age=DEVICE_ID_COOKIE_MAX_AGE)
    except Exception as e:
        logger.warning(f"Failed to set guest device_id cookie: {e}")

    return session_dev_id
