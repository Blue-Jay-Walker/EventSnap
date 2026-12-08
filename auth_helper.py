import secrets
import base64
import hashlib
import logging
import urllib.parse
import requests
import streamlit as st
import streamlit.components.v1 as components
import hmac
import time
from cryptography.fernet import Fernet
from google.oauth2.credentials import Credentials
from config_secrets import get_google_oauth_config

logger = logging.getLogger(__name__)

REVOKE_URL = "https://oauth2.googleapis.com/revoke"

SCOPES = [
    "https://www.googleapis.com/auth/calendar.app.created",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
]

AUTH_BASE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


def generate_secure_state(mode: str) -> str:
    """Generate a cryptographically signed state parameter to prevent CSRF statelessly."""
    client_secret = get_google_oauth_config()["client_secret"]
    timestamp = int(time.time())
    random_part = secrets.token_urlsafe(16)
    payload = f"{random_part}__mode_{mode}__time_{timestamp}"
    
    # Compute HMAC-SHA256 signature using the client secret
    sig = hmac.new(client_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}__sig_{sig}"


def verify_secure_state(state: str) -> tuple[bool, str]:
    """Verify the signed state parameter and extract the mode.
    Returns (is_valid, mode)."""
    try:
        if not state:
            return False, "event"
            
        client_secret = get_google_oauth_config()["client_secret"]
        
        # Split payload and signature
        if "__sig_" not in state:
            return False, "event"
            
        payload, sig = state.split("__sig_", 1)
        
        # Recompute signature
        expected_sig = hmac.new(client_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        
        # Constant-time comparison to prevent timing attacks
        if not hmac.compare_digest(sig, expected_sig):
            return False, "event"
            
        # Parse payload
        parts = payload.split("__")
        mode = "event"
        timestamp = 0
        for part in parts:
            if part.startswith("mode_"):
                mode = part.split("_", 1)[1]
            elif part.startswith("time_"):
                timestamp = int(part.split("_", 1)[1])
                
        # Expire after 15 minutes (900 seconds)
        if time.time() - timestamp > 900:
            return False, "event"
            
        return True, mode
    except Exception:
        return False, "event"


def get_login_url(mode: str = "event") -> str:
    """Build the Google OAuth authorization URL."""
    oauth_cfg = get_google_oauth_config()
    client_id = oauth_cfg["client_id"]
    redirect_uri = oauth_cfg["redirect_uri"]

    state = generate_secure_state(mode)
    st.session_state["oauth_state"] = state

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "state": state,
    }

    return f"{AUTH_BASE_URL}?{urllib.parse.urlencode(params)}"


def exchange_code(code: str, returned_state: str = None) -> Credentials:
    """Exchange authorization code for Google OAuth credentials."""
    # Verify the returned state cryptographically
    is_valid, mode = verify_secure_state(returned_state)
    if not is_valid:
        logger.warning("OAuth state verification failed — possible CSRF attempt or expired session.")
        raise ValueError("Authentication failed: OAuth state mismatch or expired login session. Please try logging in again.")

    oauth_cfg = get_google_oauth_config()
    data = {
        "code": code,
        "client_id": oauth_cfg["client_id"],
        "client_secret": oauth_cfg["client_secret"],
        "redirect_uri": oauth_cfg["redirect_uri"],
        "grant_type": "authorization_code",
    }

    response = requests.post(TOKEN_URL, data=data, timeout=30)
    response.raise_for_status()
    tokens = response.json()
    # Store dynamic expiration timestamp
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
    return creds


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
    """Revoke a Google OAuth token (access or refresh) at Google's endpoint.
    Returns True if revocation succeeded, False otherwise."""
    try:
        response = requests.post(
            REVOKE_URL,
            params={"token": token},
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


def _get_fernet() -> Fernet:
    """Derive a Fernet key from the OAuth client_secret using SHA-256.
    Fernet provides AES-128-CBC encryption + HMAC-SHA256 authentication.
    """
    secret = get_google_oauth_config()["client_secret"].encode()
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key)


def _encrypt(data: str) -> str:
    """Encrypt a string with Fernet (AES-128-CBC + HMAC-SHA256)."""
    return _get_fernet().encrypt(data.encode()).decode()


def _decrypt(data: str) -> str:
    """Decrypt a Fernet-encrypted string. Raises InvalidToken on tampering."""
    return _get_fernet().decrypt(data.encode()).decode()


def set_tokens_cookie(tokens: dict):
    """Write the tokens to a browser cookie using JavaScript (valid for 24 hours, encrypted)."""
    import json
    try:
        val_str = json.dumps(tokens)
        encrypted_val = _encrypt(val_str)
        components.html(f"""
        <script>
        const cookieStr = "google_tokens=" + encodeURIComponent('{encrypted_val}') + "; path=/; max-age=86400; SameSite=Lax; Secure";
        try {{ window.parent.document.cookie = cookieStr; }} catch(e) {{}}
        try {{ document.cookie = cookieStr; }} catch(e) {{}}
        </script>
        """, height=1)
    except Exception as e:
        logger.error(f"Failed to set tokens cookie: {e}")


def get_tokens_from_cookie(cookie_val: str) -> dict:
    """Decrypt and parse the tokens dictionary from the cookie value."""
    import json
    import urllib.parse
    if not cookie_val:
        return None
    try:
        cookie_decoded = urllib.parse.unquote(cookie_val)
        decrypted_str = _decrypt(cookie_decoded)
        return json.loads(decrypted_str)
    except Exception as e:
        logger.warning(f"Failed to decrypt/parse tokens cookie: {e}")
        return None


def delete_tokens_cookie():
    """Delete the tokens browser cookie using JavaScript."""
    try:
        components.html("""
        <script>
        const cookieStr = "google_tokens=; path=/; max-age=0; SameSite=Lax; Secure";
        try { window.parent.document.cookie = cookieStr; } catch(e) {}
        try { document.cookie = cookieStr; } catch(e) {}
        </script>
        """, height=1)
    except Exception as e:
        logger.error(f"Failed to delete tokens cookie: {e}")


def check_and_refresh_tokens(tokens: dict) -> tuple[dict, bool]:
    """Check if the access token is close to expiry, and refresh it if needed.
    Returns (updated_tokens, was_refreshed)."""
    expiry = tokens.get("expiry_timestamp", 0)
    # If expiring in less than 5 minutes, refresh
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
    import json
    return _encrypt(json.dumps(tokens))


def set_pending_share_cookie(shared_text: str):
    """Temporarily store shared payload in an encrypted 10-minute cookie across OAuth redirect."""
    if not shared_text:
        return
    try:
        encrypted_val = _encrypt(shared_text[:4000])
        components.html(f"""
        <script>
        const cookieStr = "pending_share=" + encodeURIComponent('{encrypted_val}') + "; path=/; max-age=600; SameSite=Lax; Secure";
        try {{ window.parent.document.cookie = cookieStr; }} catch(e) {{}}
        try {{ document.cookie = cookieStr; }} catch(e) {{}}
        </script>
        """, height=1)
    except Exception as e:
        logger.warning(f"Failed to set pending_share cookie: {e}")


def get_pending_share_from_cookie(cookie_val: str) -> str:
    """Decrypt pending shared text from temporary cookie."""
    if not cookie_val:
        return ""
    try:
        cookie_decoded = urllib.parse.unquote(cookie_val)
        return _decrypt(cookie_decoded)
    except Exception:
        return ""


def delete_pending_share_cookie():
    """Delete the temporary pending_share cookie."""
    try:
        components.html("""
        <script>
        const cookieStr = "pending_share=; path=/; max-age=0; SameSite=Lax; Secure";
        try { window.parent.document.cookie = cookieStr; } catch(e) {}
        try { document.cookie = cookieStr; } catch(e) {}
        </script>
        """, height=1)
    except Exception:
        pass
