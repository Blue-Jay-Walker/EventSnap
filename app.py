import streamlit as st
import streamlit.components.v1 as components
import base64
import html
import json
import logging
import secrets
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from auth_helper import (
    get_login_url,
    exchange_code,
    revoke_token,
    set_tokens_cookie,
    delete_tokens_cookie,
    delete_pkce_cookie,
    strip_oauth_query_params,
    complete_oauth_browser_cookies,
    clear_all_auth_cookies,
    check_and_refresh_tokens,
    get_tokens_from_cookie,
    set_pending_share_cookie,
    get_pending_share_from_cookie,
    delete_pending_share_cookie,
    hash_user_identifier,
    get_or_issue_guest_device_id,
)
from config_secrets import get_google_oauth_config
from extractor import ImageValidationError, extract_event_result, inspect_image, make_preview_image
from calendar_api import (
    get_calendar_service,
    get_primary_calendar_id,
    get_or_create_calendar,
    add_event_to_calendar,
)
from ical_helper import generate_ics, build_ics_filename

logger = logging.getLogger(__name__)
if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO)
logger.setLevel(logging.INFO)

# --- Configuration ---
APP_VERSION = "9.4"
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
RATE_LIMIT_COOLDOWN_SECONDS = 3
RATE_LIMIT_DAILY_MAX = 30
AUTH_GLOBAL_HOURLY_MAX = 300
AUTH_GLOBAL_WINDOW_SECONDS = 60 * 60  # 1 hour
GUEST_RATE_LIMIT_MAX_REQUESTS = 3
GUEST_RATE_LIMIT_WINDOW_SECONDS = 10 * 60  # 10 minutes
GUEST_GLOBAL_HOURLY_MAX = 120
GUEST_GLOBAL_WINDOW_SECONDS = 60 * 60  # 1 hour

app_mode = "event"
APP_NAME = "EventSnap"
APP_ICON = "📅"
DEFAULT_CALENDAR = "Events to Decide"
TEXT_PLACEHOLDER = "e.g. Photography workshop in Zurich on June 15, 6-9pm\nOR\nhttps://eventbrite.com/..."
SUBTITLE = f"Capture interesting events directly to your calendar. · v{APP_VERSION}"

BANNER_LEAD = "Think of it as a Pocket where you throw in info about interesting events in a separate Google Calendar."
BANNER_EG = "e.g. an email with 5 events at your club or uni, a URL from meetup.com, or a photo/screenshot of a flyer or poster? Just paste or upload it."
BANNER_FEAT_2 = (
    "Event URLs (fetched by our server), event text, and uploaded images are sent to a third-party AI service "
    "(Anthropic API). Anthropic may temporarily save these submitted URLs, event texts, and images under the API "
    "key owner's account (for up to 30 days for safety monitoring) and does not use commercial API data to train "
    'models (<a href="https://www.anthropic.com/legal/privacy" target="_blank" '
    'rel="noopener noreferrer" style="color: #3B82F6;">Anthropic Privacy Policy</a>). '
    "Do not submit highly sensitive personal information."
)
BANNER_FEAT_3 = (
    f"It creates a separate calendar '{DEFAULT_CALENDAR}', leaving your main Calendar untouched. "
    "The app can read the <em>names</em> of your calendars to find its own. You can even use a different Google account if you want."
)

# --- Page Config & Mobile Styling ---
st.set_page_config(page_title=APP_NAME, page_icon=APP_ICON, layout="centered")

# --- Base URL Resolution & Privacy Policy Routing ---
try:
    candidate_base = get_google_oauth_config()["redirect_uri"]
    if "?" in candidate_base:
        candidate_base = candidate_base.split("?")[0]
    if candidate_base.endswith("/"):
        candidate_base = candidate_base[:-1]
    parsed_base = urlparse(candidate_base)
    if parsed_base.scheme in ("http", "https") and parsed_base.netloc:
        base_url = candidate_base
    else:
        base_url = "http://localhost:8501"
except Exception:
    base_url = "http://localhost:8501"

privacy_url = f"{base_url}/?page=privacy"
tos_url = f"{base_url}/?page=tos"

if st.query_params.get("page") == "privacy":
    st.title(f"Privacy Policy for {APP_NAME}")
    st.write("This application is designed with privacy and security in mind. Please review how your data is handled below:")

    st.subheader("Data Storage & Sessions")
    st.write(
        "The app has no database and keeps no copy of your events or uploaded images. Depending on the mode you choose:"
    )
    st.markdown(
        "- **Google Calendar Mode (Signed In):** Your events are written directly to YOUR Google Calendar. Login is "
        "handled by Google OAuth, and your sign-in session is stored in a temporary browser cookie. Clicking "
        "**Log Out** ends your local session and removes the cookie (you can revoke app access anytime in your Google Account settings).\n"
        "- **Guest `.iCAL` Mode (No Login):** No Google account or OAuth permissions are requested. Extracted events "
        "are generated in memory as a standard `.ics` (iCalendar) file and pushed directly to your device for download. "
        "To enforce the guest anti-abuse limit (3 extractions per 10 minutes per device), the app uses a random "
        "device cookie and keeps a short-lived in-memory hash of the device and request IP for 10 minutes only."
    )

    st.subheader("Device Timezone Detection")
    st.write(
        "The app reads your browser's reported IANA timezone (e.g., `Europe/Zurich`) to resolve relative dates like "
        "'tomorrow' and generate accurate local/UTC timestamps for Google Calendar and `.ics` files. It is not stored."
    )

    st.subheader("Third-Party AI Processing")
    st.markdown(
        "In both Google Calendar mode and Guest `.iCAL` mode, the **uploaded URLs** (and their scraped page content), "
        "**event texts**, and **uploaded images** you submit are sent to a third-party AI service (**Anthropic API**). "
        "Anthropic may retain and save these submitted URLs, event texts, and images associated with the **API key "
        "owner's account** (typically for up to 30 days for trust and safety monitoring), though Anthropic does not "
        "use commercial API data to train its models. See "
        "[Anthropic's Privacy Policy](https://www.anthropic.com/legal/privacy) for full details. "
        "Please do not submit confidential or highly sensitive personal information."
    )

    st.subheader("Server-Side URL Fetching")
    st.write(
        "URLs you paste are fetched by our server so that event details can be read and extracted."
    )

    st.subheader("Dedicated Calendar & Permissions (Google Login Only)")
    st.write(
        f"If you choose to sign in with Google, a dedicated calendar named **'{DEFAULT_CALENDAR}'** will be created "
        "and used to add items, leaving your main Calendar untouched. The app can read the *names* of your calendars "
        "to find its own. If you use **Guest `.iCAL` Mode**, no Google Calendar access is requested at all."
    )

    st.subheader("Hosting & Technical Logs")
    st.write(
        "The app is hosted on Streamlit Community Cloud (which sets its own analytics cookies and keeps technical "
        "logs) or Google Cloud Run (which keeps standard HTTP technical logs). The app itself logs only error "
        "messages, and uses keyed hashes in memory solely for per-account (signed-in) and per-device (guest) rate limiting."
    )

    st.subheader("Full Control")
    st.write(
        f"You can use **Guest `.iCAL` Mode** without linking any account, or if signed in, click **Log Out** at any "
        f"time or revoke permissions for {APP_NAME} via your Google Account settings."
    )

    st.write("---")
    st.info("You can close this tab to return to the app.")
    st.stop()

if st.query_params.get("page") == "tos":
    st.title(f"Terms of Service for {APP_NAME}")
    st.write("By using this application, you agree to the following terms and usage constraints:")

    st.subheader("1. Fair Use & API Abuse Prevention")
    st.write("To ensure availability and manage API costs, the following constraints are enforced per Google account (per running server instance):")
    st.markdown("- **Input Length Limit:** Text submissions are capped at a maximum of **5,000 characters**.")
    st.markdown("- **Image Upload Limit:** Uploaded images are capped at **10 MB** and **50 megapixels**.")
    st.markdown("- **Scraping Limits:** A maximum of **3 event URLs** will be processed per capture submission.")
    st.markdown(f"- **Rate Limiting:** A minimum cooldown period of **{RATE_LIMIT_COOLDOWN_SECONDS} seconds** is enforced between consecutive capture submissions.")
    st.markdown(f"- **Daily Account Limit:** Signed-in accounts are limited to **{RATE_LIMIT_DAILY_MAX} capture requests per day** (UTC, subject to a global service cap of **{AUTH_GLOBAL_HOURLY_MAX} signed-in captures per hour**).")
    st.markdown(f"- **Guest (`.iCAL`) Limit:** Unauthenticated devices are limited to **{GUEST_RATE_LIMIT_MAX_REQUESTS} extractions per 10 minutes** (subject to a global service cap of **{GUEST_GLOBAL_HOURLY_MAX} guest extractions per hour**).")

    st.subheader("2. No Automated Requests")
    st.write("Automated scripts, bots, or scrape attempts designed to query the application's extraction endpoints directly are strictly prohibited.")

    st.subheader("3. Disclaimer of Liability & No Warranties")
    st.write(
        "This is experimental software provided free of charge on an \"as is\" and \"as available\" basis, with no "
        "warranties, guarantees, or claims whatsoever (express or implied), including accuracy, availability, or "
        "fitness for any particular purpose. The author assumes no liability for missed events, incorrect extractions, "
        "or service interruptions. You are solely responsible for verifying extracted calendar details, the content "
        "you submit, and any permissions granted to your Google Calendar account."
    )

    st.write("---")
    st.info("You can close this tab to return to the app.")
    st.stop()

icon_html = ""

st.markdown("""
<style>
    /* Clean, compact mobile-first layout */
    html, body, [class*="css"] {
        font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
    }
    .block-container {
        max-width: 680px;
        padding-top: 1.25rem;
        padding-bottom: 2rem;
    }
    /* Hide default Streamlit chrome */
    header, #MainMenu, footer {
        visibility: hidden;
        height: 0;
    }
    /* Brand header */
    .app-hero {
        text-align: center;
        margin: 0.25rem 0 1.25rem 0;
    }
    .app-title {
        font-size: 1.85rem;
        font-weight: 700;
        letter-spacing: -0.02em;
        color: var(--text-color, inherit);
        margin: 0;
        line-height: 1.2;
    }
    .app-tagline {
        font-size: 0.98rem;
        font-weight: 500;
        color: var(--text-color, inherit);
        opacity: 0.92;
        margin: 0.45rem 0 0.15rem 0;
    }
    .app-subtitle {
        font-size: 0.85rem;
        color: var(--text-color, inherit);
        opacity: 0.65;
        margin: 0.15rem 0 0 0;
    }
    /* Landing action cards */
    .action-card {
        display: flex;
        flex-direction: column;
        justify-content: center;
        min-height: 92px;
        box-sizing: border-box;
        text-decoration: none !important;
        border-radius: 12px;
        padding: 1rem 1.15rem;
        transition: transform 0.12s ease, box-shadow 0.12s ease, border-color 0.12s ease;
        margin-bottom: 0.5rem;
    }
    .action-card:hover {
        transform: translateY(-1px);
        box-shadow: 0 6px 18px rgba(0, 0, 0, 0.18);
    }
    .action-card-primary {
        background: #2563EB;
        color: #FFFFFF !important;
        border: 1px solid #2563EB;
    }
    .action-card-primary .card-sub {
        color: #DBEAFE;
    }
    .action-card-secondary {
        background: rgba(128, 128, 128, 0.10);
        color: inherit !important;
        border: 1px solid rgba(128, 128, 128, 0.40);
    }
    .action-card-secondary:hover {
        background: rgba(128, 128, 128, 0.16);
        border-color: #2563EB;
    }
    .action-card-secondary code {
        background: rgba(128, 128, 128, 0.2);
        color: inherit;
        padding: 0.05rem 0.3rem;
        border-radius: 4px;
    }
    .card-title {
        font-size: 1.05rem;
        font-weight: 600;
        margin: 0 0 0.2rem 0;
    }
    .card-sub {
        font-size: 0.82rem;
        margin: 0;
        line-height: 1.35;
    }
    /* Top status bar */
    .mode-pill {
        display: inline-block;
        font-size: 0.78rem;
        font-weight: 500;
        color: inherit;
        background: rgba(128, 128, 128, 0.12);
        border: 1px solid rgba(128, 128, 128, 0.28);
        border-radius: 999px;
        padding: 0.25rem 0.7rem;
        margin-top: 0.2rem;
    }
    /* Primary action button */
    .stButton>button, .stDownloadButton>button {
        width: 100%;
        border-radius: 10px;
        height: 46px;
        font-weight: 600;
        font-size: 0.95rem;
        background-color: #16A34A;
        color: #FFFFFF;
        border: 1px solid #16A34A;
        transition: background-color 0.12s ease;
    }
    .stButton>button:hover, .stDownloadButton>button:hover {
        background-color: #15803D;
        border-color: #15803D;
        color: #FFFFFF;
    }
    .stButton>button:disabled {
        background-color: rgba(128, 128, 128, 0.25) !important;
        color: rgba(128, 128, 128, 0.85) !important;
        border-color: rgba(128, 128, 128, 0.25) !important;
        cursor: not-allowed !important;
    }
    /* Subtle outline Clear button */
    div.st-key-clearbtn button {
        background-color: transparent !important;
        color: inherit !important;
        border: 1px solid rgba(128, 128, 128, 0.42) !important;
    }
    div.st-key-clearbtn button:hover {
        background-color: rgba(128, 128, 128, 0.12) !important;
        border-color: rgba(128, 128, 128, 0.7) !important;
    }
    /* Compact Logout pill button */
    div.st-key-logoutbtn button {
        background-color: rgba(128, 128, 128, 0.14) !important;
        color: inherit !important;
        border: 1px solid rgba(128, 128, 128, 0.35) !important;
        height: 32px !important;
        padding: 0 12px !important;
        font-size: 0.8rem !important;
        border-radius: 999px !important;
        font-weight: 600 !important;
        width: auto !important;
        float: right;
    }
    div.st-key-logoutbtn button:hover {
        border-color: rgba(128, 128, 128, 0.65) !important;
    }
    /* Inputs */
    .stTextArea>div>div>textarea {
        border-radius: 10px;
        font-size: 0.95rem;
    }
    /* Sleek, compact, transparent file uploader that blends into the page */
    [data-testid="stFileUploader"] {
        margin-top: -0.25rem;
    }
    [data-testid="stFileUploaderDropzone"] {
        background: transparent !important;
        border: 1px dashed rgba(128, 128, 128, 0.35) !important;
        border-radius: 10px !important;
        padding: 0.45rem 0.75rem !important;
        min-height: 0 !important;
        display: flex !important;
        align-items: center !important;
        justify-content: space-between !important;
        gap: 0.75rem !important;
        transition: border-color 0.15s ease !important;
    }
    [data-testid="stFileUploaderDropzone"]:hover {
        border-color: rgba(128, 128, 128, 0.65) !important;
    }
    [data-testid="stFileUploaderDropzoneInstructions"] {
        margin: 0 !important;
        gap: 0.4rem !important;
    }
    [data-testid="stFileUploaderDropzoneInstructions"] svg,
    [data-testid="stFileUploaderDropzoneInstructions"] small {
        display: none !important;
    }
    [data-testid="stFileUploaderDropzoneInstructions"] span {
        font-size: 0.84rem !important;
        opacity: 0.72 !important;
    }
    [data-testid="stFileUploaderDropzone"] button {
        background: transparent !important;
        color: var(--text-color, inherit) !important;
        border: 1px solid rgba(128, 128, 128, 0.42) !important;
        border-radius: 8px !important;
        padding: 0.3rem 0.85rem !important;
        font-size: 0.84rem !important;
        font-weight: 500 !important;
        min-height: 0 !important;
        height: auto !important;
        white-space: nowrap !important;
    }
    [data-testid="stFileUploaderDropzone"] button:hover {
        border-color: #3B82F6 !important;
        color: #3B82F6 !important;
    }
    /* Minimal footer */
    .app-footer {
        text-align: center;
        font-size: 0.8rem;
        color: var(--text-color, inherit);
        opacity: 0.7;
        margin-top: 1.5rem;
        padding-top: 0.75rem;
        border-top: 1px solid rgba(128, 128, 128, 0.2);
    }
    .app-footer a {
        color: var(--text-color, inherit);
        text-decoration: none;
        font-weight: 500;
    }
    .app-footer a:hover {
        text-decoration: underline;
    }
</style>
""", unsafe_allow_html=True)


# --- Process-Wide Per-Account & Guest Device Rate Limit Store ---
@st.cache_resource
def _get_rate_limit_store():
    return {
        "lock": threading.Lock(),
        "usage": {},
        "auth_global_window": [],
        "guest_windows": {},
        "guest_global_window": [],
        "guest_monthly": {
            "month": datetime.now(timezone.utc).strftime("%Y-%m"),
            "unique_devices": set(),
            "total_extractions": 0,
        },
    }


def _get_client_ip() -> str:
    """Resolve the user's real client IP cleanly across Streamlit Community Cloud and Cloud Run.
    Avoids picking rotating CDN/edge proxy IPs appended on the right of X-Forwarded-For.
    """
    import ipaddress

    def _valid_public_ip(raw: str) -> str:
        if not raw:
            return ""
        try:
            ip = ipaddress.ip_address(raw.strip().split("%")[0])
            if getattr(ip, "ipv4_mapped", None) is not None:
                ip = ip.ipv4_mapped
            return str(ip) if ip.is_global else ""
        except ValueError:
            return ""

    try:
        # 1. Prefer Streamlit's native st.context.ip_address (>= 1.45) when globally routable
        ctx_ip = getattr(getattr(st, "context", None), "ip_address", None)
        if ctx_ip:
            pub = _valid_public_ip(str(ctx_ip))
            if pub:
                return pub

        headers = getattr(st, "context", None) and getattr(st.context, "headers", None)
        if not headers:
            return ""

        # 2. Prefer single-value edge client IP headers if provided
        for hdr in ("CF-Connecting-IP", "cf-connecting-ip", "True-Client-IP", "true-client-ip", "X-Real-Ip", "x-real-ip"):
            val = headers.get(hdr)
            if val:
                pub = _valid_public_ip(str(val))
                if pub:
                    return pub

        # 3. X-Forwarded-For: on Streamlit Community Cloud, format is "<client_ip>, <rotating_edge_ip>"
        xff = headers.get("X-Forwarded-For") or headers.get("x-forwarded-for") or ""
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            for candidate in parts:
                pub = _valid_public_ip(candidate)
                if pub:
                    return pub
            if parts:
                return parts[0]
        return ""
    except Exception:
        return ""


def _get_client_user_agent() -> str:
    try:
        headers = getattr(st, "context", None) and getattr(st.context, "headers", None)
        if not headers:
            return ""
        return str(headers.get("User-Agent") or headers.get("user-agent") or "").strip()
    except Exception:
        return ""


def _resolve_guest_device_keys(cookies_obj) -> tuple[str, list[str]]:
    """Return (device_hash, list_of_rate_keys) for guest rate limiting and monthly unique-guest logging."""
    raw_dev_cookie = cookies_obj.get("eventsnap_device_id") if cookies_obj else None
    device_id = get_or_issue_guest_device_id(raw_dev_cookie)
    dev_hash = hash_user_identifier(device_id)
    keys = [f"guest_dev:{dev_hash}"]

    client_ip = _get_client_ip()
    if client_ip:
        keys.append(f"guest_ip:{hash_user_identifier(client_ip)}")
    return dev_hash, keys


def _check_and_record_guest_rate_limit(dev_hash: str, guest_keys: list[str]):
    """Atomically enforce global 120/hour guest hard cap + per-device 3-per-10-min limit, and log monthly guest metrics."""
    store = _get_rate_limit_store()
    now = time.monotonic()
    device_cutoff = now - GUEST_RATE_LIMIT_WINDOW_SECONDS
    global_cutoff = now - GUEST_GLOBAL_WINDOW_SECONDS
    current_month = datetime.now(timezone.utc).strftime("%Y-%m")

    with store["lock"]:
        # 1. Prune global hourly guest window
        global_window = [t for t in store.setdefault("guest_global_window", []) if t > global_cutoff]
        store["guest_global_window"] = global_window

        if len(global_window) >= GUEST_GLOBAL_HOURLY_MAX:
            logger.warning(
                "[GUEST_METRICS] Global hourly guest cap reached (%d/%d) for month=%s",
                len(global_window),
                GUEST_GLOBAL_HOURLY_MAX,
                current_month,
            )
            return (
                f"🚫 Guest service is temporarily at capacity ({GUEST_GLOBAL_HOURLY_MAX} guest extractions/hour). "
                "Please try again shortly or click **Google Login** above."
            )

        # 2. Prune per-device 10-minute windows
        windows = store.setdefault("guest_windows", {})
        empty_keys = []
        for k, ts_list in windows.items():
            fresh = [t for t in ts_list if t > device_cutoff]
            if fresh:
                windows[k] = fresh
            else:
                empty_keys.append(k)
        for k in empty_keys:
            del windows[k]

        for k in guest_keys:
            recent = windows.get(k, [])
            if len(recent) >= GUEST_RATE_LIMIT_MAX_REQUESTS:
                wait_secs = max(1, int(GUEST_RATE_LIMIT_WINDOW_SECONDS - (now - recent[0])) + 1)
                mins, secs = divmod(wait_secs, 60)
                wait_str = f"{mins}m {secs}s" if mins else f"{secs}s"
                return (
                    f"🕒 Guest limit reached (maximum {GUEST_RATE_LIMIT_MAX_REQUESTS} extractions per 10 minutes "
                    f"without logging in). Please wait **{wait_str}**, or click **Google Login** above."
                )

        # 3. Record usage BEFORE calling Anthropic so failed/abusive requests still count
        global_window.append(now)
        for k in guest_keys:
            windows.setdefault(k, []).append(now)

        # 4. Update monthly guest counter (automatically resets on the 1st of every UTC month)
        monthly = store.setdefault(
            "guest_monthly",
            {"month": current_month, "unique_devices": set(), "total_extractions": 0},
        )
        if monthly["month"] != current_month:
            monthly["month"] = current_month
            monthly["unique_devices"] = set()
            monthly["total_extractions"] = 0

        monthly["unique_devices"].add(dev_hash)
        monthly["total_extractions"] += 1

        logger.info(
            "[GUEST_METRICS] month=%s unique_guests=%d total_guest_extractions=%d hourly_guest_extractions=%d/%d",
            current_month,
            len(monthly["unique_devices"]),
            monthly["total_extractions"],
            len(global_window),
            GUEST_GLOBAL_HOURLY_MAX,
        )
        return None


def _resolve_user_rate_key(credentials) -> str:
    """Return a keyed hash for per-account (or guest IP/session) cooldown and daily rate limiting.
    For signed-in users, raises ValueError if the Google account cannot be identified (prevents daily-limit bypass).
    """
    cached = st.session_state.get("user_id_hash")
    if cached:
        return cached
    if credentials is not None:
        try:
            service = get_calendar_service(credentials)
            primary_id = get_primary_calendar_id(service)
            if primary_id:
                hashed = hash_user_identifier(primary_id)
                st.session_state["user_id_hash"] = hashed
                return hashed
        except Exception as e:
            logger.warning(f"Could not derive per-account rate-limit key: {e}")
        raise ValueError(
            "Unable to verify your Google account identity (calendar list permission is required). "
            "Please log out and sign in again with calendar list access enabled, or use Guest `.iCAL` Mode."
        )
    else:
        client_ip = _get_client_ip()
        if client_ip:
            hashed = f"guest:{hash_user_identifier(client_ip)}"
            st.session_state["user_id_hash"] = hashed
            return hashed
    fallback = f"session:{secrets.token_hex(16)}"
    st.session_state["user_id_hash"] = fallback
    return fallback


def _get_device_timezone(default: str = "Europe/Zurich") -> str:
    """Detect the user's device IANA timezone from the browser via st.context.timezone."""
    try:
        raw_tz = getattr(getattr(st, "context", None), "timezone", None)
        if raw_tz and isinstance(raw_tz, str):
            ZoneInfo(raw_tz)
            return raw_tz
    except Exception:
        pass
    return default


def _trigger_ics_auto_download(ics_bytes: bytes, filename: str) -> None:
    """Push the generated .ics file to the browser for automatic download."""
    b64_data = base64.b64encode(ics_bytes).decode("ascii")
    js_filename = json.dumps(filename)
    js_b64 = json.dumps(b64_data)
    components.html(
        f"""
        <script>
        (function() {{
            try {{
                const binary = atob({js_b64});
                const bytes = new Uint8Array(binary.length);
                for (let i = 0; i < binary.length; i++) {{
                    bytes[i] = binary.charCodeAt(i);
                }}
                const blob = new Blob([bytes], {{ type: "text/calendar;charset=utf-8" }});
                const url = URL.createObjectURL(blob);
                const a = document.createElement("a");
                a.href = url;
                a.download = {js_filename};
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                setTimeout(() => URL.revokeObjectURL(url), 5000);
            }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0,
    )


def _check_and_record_rate_limit(user_key: str, is_authenticated: bool = True):
    """Enforce per-account cooldown, daily capture cap, and global signed-in hourly cap. Returns error message or None."""
    store = _get_rate_limit_store()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    now = time.monotonic()

    with store["lock"]:
        if is_authenticated:
            auth_cutoff = now - AUTH_GLOBAL_WINDOW_SECONDS
            auth_global = [t for t in store.setdefault("auth_global_window", []) if t > auth_cutoff]
            store["auth_global_window"] = auth_global
            if len(auth_global) >= AUTH_GLOBAL_HOURLY_MAX:
                logger.warning("Global hourly signed-in cap reached (%d/%d).", len(auth_global), AUTH_GLOBAL_HOURLY_MAX)
                return (
                    f"🚫 Service is temporarily at capacity ({AUTH_GLOBAL_HOURLY_MAX} captures/hour). "
                    "Please try again shortly."
                )

        usage = store["usage"]
        # Prune stale date entries to keep memory bounded
        stale_keys = [k for k in usage if k[1] != today]
        for k in stale_keys:
            del usage[k]

        entry = usage.get((user_key, today))
        if entry is None:
            entry = {"count": 0, "last_ts": 0.0}
            usage[(user_key, today)] = entry

        if entry["last_ts"] and (now - entry["last_ts"]) < RATE_LIMIT_COOLDOWN_SECONDS:
            return f"🕒 Please wait {RATE_LIMIT_COOLDOWN_SECONDS} seconds before capturing another event."

        if entry["count"] >= RATE_LIMIT_DAILY_MAX:
            return f"🚫 Daily account limit reached (maximum {RATE_LIMIT_DAILY_MAX} captures per day). Please try again tomorrow."

        # Record usage BEFORE calling the external API so failed/abusive requests still count
        entry["count"] += 1
        entry["last_ts"] = now
        if is_authenticated:
            store["auth_global_window"].append(now)
        return None


# --- Authentication & Auto-Login from Cookie ---
if "credentials" not in st.session_state:
    st.session_state["credentials"] = None

cookies = getattr(st, "context", None) and getattr(st.context, "cookies", None)

# Attempt automatic login from cookie if no active session credentials and user didn't just log out
if (
    not st.session_state["credentials"]
    and not st.session_state.get("logged_out")
    and cookies
    and "google_tokens" in cookies
):
    try:
        encrypted_cookie = cookies["google_tokens"]
        if encrypted_cookie:
            from google.oauth2.credentials import Credentials

            tokens = get_tokens_from_cookie(encrypted_cookie)
            if not tokens:
                raise ValueError("Corrupted, expired, or undecryptable token cookie")

            # Check and refresh access token if it's close to expiry
            tokens, was_refreshed = check_and_refresh_tokens(tokens)
            if was_refreshed:
                set_tokens_cookie(tokens)
                st.session_state["google_tokens"] = tokens
                st.session_state["auth_cookie_log"] = "🍪 Auth session refreshed."

            from auth_helper import SCOPES, TOKEN_URL
            oauth_cfg = get_google_oauth_config()
            creds = Credentials(
                token=tokens["access_token"],
                refresh_token=tokens.get("refresh_token"),
                token_uri=TOKEN_URL,
                client_id=oauth_cfg["client_id"],
                client_secret=oauth_cfg["client_secret"],
                scopes=tokens.get("scope", "").split() or SCOPES,
            )
            st.session_state["credentials"] = creds
            st.session_state["google_tokens"] = tokens
            if "auth_cookie_log" not in st.session_state:
                st.session_state["auth_cookie_log"] = "🍪 Signed in automatically from saved session."
    except Exception as e:
        logger.warning(f"Automatic cookie login failed: {e}")
        st.session_state["auth_cookie_log"] = "⚠️ Saved login session expired or was invalid. Please log in again."
        delete_tokens_cookie()

# Check query params for OAuth callback code or OAuth error
query_params = st.query_params
auth_error_msg = None
if "error" in query_params and not st.session_state["credentials"]:
    oauth_err = query_params["error"][0] if isinstance(query_params["error"], list) else query_params["error"]
    logger.warning(f"Google OAuth returned error: {oauth_err}")
    auth_error_msg = f"Google sign-in was cancelled or denied ({oauth_err}). Please try again."
    st.query_params.clear()
elif "code" in query_params and not st.session_state["credentials"] and not st.session_state.get("pending_oauth_login"):
    try:
        code_val = query_params["code"][0] if isinstance(query_params["code"], list) else query_params["code"]
        state_val = query_params["state"][0] if isinstance(query_params["state"], list) else query_params.get("state")
        pkce_cookie = cookies.get("oauth_pkce") if cookies else None

        creds, redirect_mode, cookie_verified = exchange_code(
            code_val,
            state_val,
            pkce_cookie=pkce_cookie,
        )
        tokens = st.session_state.get("google_tokens")

        # Verify Google account identity right away
        primary_email = get_primary_calendar_id(get_calendar_service(creds))
        if not primary_email:
            raise ValueError(
                "Could not verify your Google account email (calendar list permission is required). Please try again."
            )

        if cookie_verified:
            st.session_state["credentials"] = creds
            st.session_state["user_email"] = primary_email
            st.session_state["user_id_hash"] = hash_user_identifier(primary_email)
            st.session_state.pop("logged_out", None)
            if tokens:
                complete_oauth_browser_cookies(tokens)
                st.session_state["auth_cookie_log"] = f"✅ Signed in as {primary_email}."
            else:
                delete_pkce_cookie()
                strip_oauth_query_params()
        else:
            # Proxy stripped the oauth_pkce cookie: require 1-click confirmation of the account email
            # to deterministically block Login CSRF without relying on flaky IP/UA headers.
            st.session_state["pending_oauth_login"] = {
                "creds": creds,
                "tokens": tokens,
                "email": primary_email,
            }
            strip_oauth_query_params()
    except ValueError as exc:
        logger.warning(f"Authentication failed during code exchange: {exc}")
        st.query_params.clear()
        delete_pkce_cookie()
        auth_error_msg = f"Authentication failed: {exc}"
    except Exception:
        logger.exception("Authentication failed during code exchange.")
        st.query_params.clear()
        delete_pkce_cookie()
        auth_error_msg = "Authentication failed. Please try logging in again."

is_logged_in = st.session_state["credentials"] is not None

# --- Web Share Target & Guest .iCAL Mode Resolution ---
SHARE_PARAM_KEYS = ("shared_title", "shared_text", "shared_url", "title", "text", "url")


def _get_query_str(qp, key: str) -> str:
    val = qp.get(key, "")
    if isinstance(val, list):
        val = val[0] if val else ""
    return str(val).strip()


if is_logged_in:
    st.session_state["guest_ical_mode"] = False
elif _get_query_str(st.query_params, "guest").lower() == "ical":
    st.session_state["guest_ical_mode"] = True

is_ical_guest = (not is_logged_in) and bool(st.session_state.get("guest_ical_mode", False))
can_use_app = is_logged_in or is_ical_guest


def _extract_shared_payload(qp) -> str:
    s_title = _get_query_str(qp, "shared_title") or _get_query_str(qp, "title")
    s_text = _get_query_str(qp, "shared_text") or _get_query_str(qp, "text")
    s_url = _get_query_str(qp, "shared_url") or _get_query_str(qp, "url")

    parts = []
    if s_title and s_title not in s_text:
        parts.append(s_title)
    if s_text:
        parts.append(s_text)
    if s_url and s_url not in s_text:
        parts.append(s_url)

    return "\n".join(parts).strip()[:5000]


incoming_shared_payload = _extract_shared_payload(st.query_params)

if can_use_app:
    # Check if there was a shared payload saved right before OAuth login
    pending_cookie_raw = cookies.get("pending_share") if cookies else None
    restored_share = get_pending_share_from_cookie(pending_cookie_raw) if pending_cookie_raw else ""

    effective_share = incoming_shared_payload or restored_share
    if effective_share:
        st.session_state["event_text"] = effective_share
        st.session_state["share_loaded_notice"] = True
        if restored_share:
            delete_pending_share_cookie()
        for k in SHARE_PARAM_KEYS:
            if k in st.query_params:
                del st.query_params[k]

# Render toast / status notification if auth cookie log exists
if "auth_cookie_log" in st.session_state:
    st.toast(st.session_state.pop("auth_cookie_log"))


def render_title():
    st.markdown(
        f"""
        <div class="app-hero">
            <h1 class="app-title">{icon_html}{html.escape(APP_NAME)} {APP_ICON}</h1>
            <p class="app-tagline">Don't create calendar entries, capture them! URL, Picture, or free text.</p>
            <p class="app-subtitle">{html.escape(SUBTITLE)}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_info_banner():
    safe_privacy_url = html.escape(privacy_url, quote=True)
    safe_tos_url = html.escape(tos_url, quote=True)
    safe_app_name = html.escape(APP_NAME)

    with st.expander("ℹ️ How it works, Privacy & Limits", expanded=False):
        st.markdown(
            f"""
            <div style="font-size: 0.88rem; line-height: 1.55; color: var(--text-color, inherit);">
                <p style="margin: 0 0 0.4rem 0; font-weight: 600;">{BANNER_LEAD}</p>
                <p style="margin: 0 0 0.75rem 0; font-size: 0.83rem; opacity: 0.75; font-style: italic;">{BANNER_EG}</p>
                <ul style="margin: 0; padding-left: 1.25rem;">
                    <li>No database: events go straight to your Google Calendar or download as a local <code>.ics</code> file.</li>
                    <li>{BANNER_FEAT_2}</li>
                    <li>{BANNER_FEAT_3}</li>
                    <li>Guest <code>.iCAL</code> mode allows up to {GUEST_RATE_LIMIT_MAX_REQUESTS} extractions per 10 minutes per device; signed-in accounts allow up to {RATE_LIMIT_DAILY_MAX}/day.</li>
                    <li>You can log out anytime or revoke access for {safe_app_name} in your Google Account settings.</li>
                </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown(
        f"""
        <div class="app-footer">
            <div>
                <a href="{safe_privacy_url}" target="_blank" rel="noopener noreferrer">Privacy Policy</a>
                &nbsp;·&nbsp;
                <a href="{safe_tos_url}" target="_blank" rel="noopener noreferrer">Terms of Service</a>
                &nbsp;·&nbsp;
                v{html.escape(APP_VERSION)}
            </div>
            <div style="margin-top: 0.45rem; font-size: 0.74rem; opacity: 0.85;">
                Experimental software provided free of charge on an &ldquo;as is&rdquo; basis with no warranties or claims whatsoever.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


if not can_use_app:
    render_title()
    if auth_error_msg:
        st.error(auth_error_msg)

    pending_login = st.session_state.get("pending_oauth_login")
    if pending_login:
        pending_email = pending_login["email"]
        st.info(f"Confirm sign-in as **{pending_email}** to connect your Google Calendar:")
        col_confirm, col_cancel = st.columns([3, 1.5])
        with col_confirm:
            if st.button(f"✅ Continue as {pending_email}", use_container_width=True, key="confirm_login_btn"):
                st.session_state["credentials"] = pending_login["creds"]
                st.session_state["user_email"] = pending_email
                st.session_state["user_id_hash"] = hash_user_identifier(pending_email)
                st.session_state.pop("logged_out", None)
                st.session_state.pop("pending_oauth_login", None)
                if pending_login.get("tokens"):
                    st.session_state["google_tokens"] = pending_login["tokens"]
                    st.session_state["pending_set_tokens_cookie"] = pending_login["tokens"]
                st.session_state["auth_cookie_log"] = f"✅ Signed in as {pending_email}."
                st.rerun()
        with col_cancel:
            if st.button("Cancel", use_container_width=True, key="clearbtn"):
                st.session_state.pop("pending_oauth_login", None)
                st.session_state.pop("google_tokens", None)
                st.rerun()
        render_info_banner()
        st.stop()

    if st.session_state.pop("just_logged_out", False):
        # Execute browser cookie deletion on this clean logged-out render
        clear_all_auth_cookies()
        st.success("You have been logged out and your browser sign-in cookie has been removed.")
    elif incoming_shared_payload:
        set_pending_share_cookie(incoming_shared_payload)
        st.info("📲 Shared item ready! Choose **Log In with Google** or **get .iCAL** below to pre-fill it.")

    # Generate login URL (and its hidden PKCE cookie iframe) BEFORE columns so both cards align cleanly
    login_url = None
    login_url_error = False
    try:
        login_url = get_login_url(app_mode)
    except Exception:
        logger.exception("Could not generate login URL.")
        login_url_error = True

    col_auth, col_ical = st.columns(2, gap="medium")
    with col_auth:
        if login_url_error or not login_url:
            st.error("Could not generate login URL. Please try again later.")
        else:
            safe_login_url = html.escape(login_url, quote=True)
            st.markdown(
                f"""
                <a class="action-card action-card-primary" href="{safe_login_url}" target="_blank" rel="noopener noreferrer">
                    <p class="card-title">🔗 Log In with Google</p>
                    <p class="card-sub">Save directly to your dedicated Google Calendar.</p>
                </a>
                """,
                unsafe_allow_html=True,
            )
    with col_ical:
        st.markdown(
            """
            <a class="action-card action-card-secondary" href="?guest=ical" target="_self">
                <p class="card-title">📅 get .iCAL</p>
                <p class="card-sub">No login needed · download an <code>.ics</code> file (3 / 10 min).</p>
            </a>
            """,
            unsafe_allow_html=True,
        )

    render_info_banner()
    st.stop()

def _handle_logout():
    """Clear local session state BEFORE the next script rerun (without revoking Google OAuth permissions)."""
    st.session_state["credentials"] = None
    st.session_state["logged_out"] = True
    st.session_state["just_logged_out"] = True
    st.session_state.pop("google_tokens", None)
    st.session_state.pop("user_id_hash", None)
    st.session_state.pop("user_email", None)
    st.session_state.pop("pending_oauth_login", None)
    st.session_state.pop("oauth_pkce_verifier", None)
    st.session_state.pop("oauth_state", None)


if st.session_state.get("pending_set_tokens_cookie"):
    complete_oauth_browser_cookies(st.session_state.pop("pending_set_tokens_cookie"))

# --- Compact Top Bar ---
if is_logged_in:
    col_status, col_action = st.columns([8, 3])
    with col_status:
        acct_label = st.session_state.get("user_email") or DEFAULT_CALENDAR
        st.markdown(
            f'<span class="mode-pill">● {html.escape(acct_label)} · {html.escape(DEFAULT_CALENDAR)}</span>',
            unsafe_allow_html=True,
        )
    with col_action:
        st.button("Log Out", key="logoutbtn", on_click=_handle_logout)
else:
    col_status, col_action = st.columns([7, 4])
    with col_status:
        st.markdown(
            f'<span class="mode-pill">📅 Guest .iCAL · {GUEST_RATE_LIMIT_MAX_REQUESTS} / 10 min</span>',
            unsafe_allow_html=True,
        )
    with col_action:
        try:
            login_url = get_login_url(app_mode)
            safe_login_url = html.escape(login_url, quote=True)
            st.markdown(
                f'<div style="text-align: right; margin-top: 0.3rem;"><a href="{safe_login_url}" target="_blank" rel="noopener noreferrer" style="font-size: 0.85rem; font-weight: 600; color: #3B82F6; text-decoration: none;">🔗 Google Login</a></div>',
                unsafe_allow_html=True,
            )
        except Exception:
            pass

# --- Main App Title ---
render_title()

if st.session_state.pop("share_loaded_notice", False):
    st.info("📲 Shared content loaded! Edit if needed, or tap Capture below.")

if "event_text" not in st.session_state:
    st.session_state["event_text"] = ""
if "uploader_key" not in st.session_state:
    st.session_state["uploader_key"] = 0


def clear_event_text():
    st.session_state["event_text"] = ""
    st.session_state["uploader_key"] = st.session_state.get("uploader_key", 0) + 1
    st.session_state.pop("last_ical_file", None)


# Calculate dynamic height based on lines (compact default for mobile)
current_text = st.session_state.get("event_text", "")
num_lines = current_text.count("\n") + 1
dynamic_height = max(120, min(num_lines * 24 + 36, 480))

input_label = "Paste an event URL or description"
image_label = "Or attach a picture (flyer, poster, screenshot)"
button_label = "Get .iCAL" if is_ical_guest else "Capture Event"

event_input = st.text_area(
    input_label,
    key="event_text",
    height=dynamic_height,
    placeholder=TEXT_PLACEHOLDER,
    max_chars=5000,
)

# Omit strict `type=` filter: Android Chrome / Gallery content:// URIs often get silently rejected
# by react-dropzone's extension/MIME matcher. Actual file bytes are strictly validated below via inspect_image().
uploaded_image = st.file_uploader(
    image_label,
    key=f"event_image_{st.session_state['uploader_key']}",
    help="Supports JPG, PNG, HEIC/HEIF, WEBP, GIF (max 10 MB).",
)

image_error = None
image_meta = None
if uploaded_image is not None:
    if uploaded_image.size > MAX_IMAGE_BYTES:
        image_error = "Image is too large (maximum 10 MB). Please select a smaller picture."
    else:
        try:
            img_w, img_h, img_fmt = inspect_image(uploaded_image.getvalue())
            image_meta = (img_w, img_h, img_fmt)
        except ImageValidationError as exc:
            image_error = str(exc)

    if image_error:
        st.error(f"❌ Picture upload failed: {image_error}")
    else:
        size_kb = uploaded_image.size / 1024
        size_str = f"{size_kb / 1024:.1f} MB" if size_kb >= 1024 else f"{size_kb:.0f} KB"
        safe_filename = uploaded_image.name.replace("`", "")
        col_thumb, col_meta = st.columns([1.2, 3.8], vertical_alignment="center")
        with col_thumb:
            st.image(make_preview_image(uploaded_image.getvalue()), width=110)
        with col_meta:
            st.success(f"✅ Ready: `{safe_filename}` ({size_str} · {image_meta[0]}×{image_meta[1]} px)")

has_text = bool(event_input.strip())
has_valid_image = (uploaded_image is not None) and (image_error is None)
can_capture = (has_text or has_valid_image) and (image_error is None)

if not can_capture and image_error is None:
    st.caption("ℹ️ Enter text/URL above or finish uploading a picture to enable Capture.")

# Align Clear on the left, Capture on the right (Capture stays disabled until text or a valid upload is ready)
col_btn1, col_space, col_btn2 = st.columns([2, 5.5, 2.5])
with col_btn1:
    clear_btn = st.button("Clear", on_click=clear_event_text, use_container_width=True, key="clearbtn")
with col_btn2:
    submitted = st.button(
        button_label,
        use_container_width=True,
        disabled=not can_capture,
        help="Enter text/URL or finish uploading a valid picture first." if not can_capture else None,
    )

if submitted:
    input_error = "Please enter a URL, event description, or select a picture."
    spinner_msg = "Extracting event details..."

    if not event_input.strip() and uploaded_image is None:
        st.error(input_error)
    elif image_error:
        st.error(f"❌ Cannot extract: {image_error}")
    else:
        # Rate limiting (checked in order: account identity + 3s cooldown + global cap, then guest 120/hr + 3/10min limits)
        try:
            user_rate_key = _resolve_user_rate_key(st.session_state["credentials"])
        except ValueError as exc:
            st.error(str(exc))
            st.stop()

        rate_limit_error = _check_and_record_rate_limit(user_rate_key, is_authenticated=is_logged_in)
        if rate_limit_error:
            st.error(rate_limit_error)
            st.stop()

        if is_ical_guest:
            dev_hash, guest_keys = _resolve_guest_device_keys(cookies)
            guest_limit_error = _check_and_record_guest_rate_limit(dev_hash, guest_keys)
            if guest_limit_error:
                st.error(guest_limit_error)
                st.stop()

        st.session_state.pop("last_ical_file", None)
        images_payload = (
            [(uploaded_image.getvalue(), uploaded_image.type)]
            if uploaded_image is not None
            else None
        )
        with st.status(spinner_msg, expanded=True) as status:
            try:
                if uploaded_image is not None:
                    safe_filename = uploaded_image.name.replace("`", "")
                    st.write(f"📷 Picture `{safe_filename}` validated and attached for AI extraction.")
                if event_input.strip():
                    st.write("📝 Including text / URL details in extraction request.")
                user_timezone = _get_device_timezone()
                st.write(f"🤖 Sending input and event attributes schema to AI (timezone: `{user_timezone}`)...")

                # 1. Extract & validate event info
                extraction = extract_event_result(
                    event_input,
                    model="claude-haiku-5-5",
                    images=images_payload,
                    user_timezone=user_timezone,
                )

                if not extraction.is_valid_event or not extraction.events:
                    summary = (
                        extraction.rejection_reason
                        or "The submitted content does not represent a valid calendar event and was ignored."
                    )
                    st.warning(f"**Ignored — no calendar entry created:** {summary}")
                    status.update(
                        label="⚠️ No valid calendar event found — input ignored",
                        state="error",
                        expanded=True,
                    )
                else:
                    details_list = extraction.events
                    if is_ical_guest:
                        st.write(f"✅ Validated {len(details_list)} calendar entry(s). Generating `.ics` file...")
                        ics_bytes = generate_ics(details_list, user_timezone=user_timezone)
                        ics_filename = build_ics_filename(details_list)
                        st.session_state["last_ical_file"] = {
                            "bytes": ics_bytes,
                            "filename": ics_filename,
                            "details": [d.model_dump() for d in details_list],
                        }
                        _trigger_ics_auto_download(ics_bytes, ics_filename)
                        status.update(
                            label=f"✅ Generated `.ics` file with {len(details_list)} calendar entry(s)!",
                            state="complete",
                            expanded=True,
                        )
                    else:
                        st.write(f"✅ Validated {len(details_list)} calendar entry(s). Saving to Google Calendar...")

                        # 2. Save each extracted event to Google Calendar
                        service = get_calendar_service(st.session_state["credentials"])
                        calendar_id = get_or_create_calendar(
                            service,
                            DEFAULT_CALENDAR,
                            user_timezone=user_timezone,
                        )
                        added_count = 0
                        failed_count = 0

                        for idx, details in enumerate(details_list, start=1):
                            st.subheader(f"Event #{idx}")
                            try:
                                event_link = add_event_to_calendar(
                                    service,
                                    calendar_id,
                                    details,
                                    user_timezone=user_timezone,
                                )
                                added_count += 1
                                st.success(f"🎉 Event #{idx} added to '{DEFAULT_CALENDAR}' calendar! [View in Google Calendar]({event_link})")
                            except Exception:
                                failed_count += 1
                                logger.exception(f"Failed to add event #{idx} to calendar.")
                                st.error(f"Failed to add Event #{idx} to calendar. Please check your Google connection and try again.")
                            with st.expander("Extracted Details", expanded=False):
                                st.json(details.model_dump())

                        if failed_count == 0:
                            status.update(
                                label=f"✅ Successfully added {added_count} calendar entry(s)!",
                                state="complete",
                                expanded=True,
                            )
                        else:
                            status.update(
                                label=f"⚠️ Added {added_count} entry(s), {failed_count} failed",
                                state="error",
                                expanded=True,
                            )

            except ImageValidationError as exc:
                logger.warning(f"Image validation error during event extraction: {exc}")
                st.error(str(exc))
                status.update(label="❌ Picture could not be processed", state="error", expanded=True)
            except Exception:
                logger.exception("Error during event extraction.")
                st.error("Something went wrong while processing your input. Please try again.")
                status.update(label="❌ Extraction failed", state="error", expanded=True)

# Persistent .iCAL download card in guest mode (survives reruns & acts as fallback if browser blocks auto-download)
if is_ical_guest and st.session_state.get("last_ical_file"):
    ical_data = st.session_state["last_ical_file"]
    st.success(f"📅 Your iCalendar file `{ical_data['filename']}` is ready! Download should start automatically — or tap below:")
    st.download_button(
        label=f"⬇️ Download {ical_data['filename']}",
        data=ical_data["bytes"],
        file_name=ical_data["filename"],
        mime="text/calendar",
        use_container_width=True,
        key="download_ical_btn",
    )
    for idx, item_dict in enumerate(ical_data["details"], start=1):
        with st.expander(f"Extracted Details #{idx}: {item_dict.get('title', 'Event')}", expanded=False):
            st.json(item_dict)

# --- Information Banner at the Bottom ---
render_info_banner()
