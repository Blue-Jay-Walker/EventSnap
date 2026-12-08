import streamlit as st
import base64
import os
import logging
from auth_helper import (
    get_login_url,
    exchange_code,
    revoke_token,
    set_tokens_cookie,
    delete_tokens_cookie,
    check_and_refresh_tokens,
    get_tokens_from_cookie,
    set_pending_share_cookie,
    get_pending_share_from_cookie,
    delete_pending_share_cookie,
)
from config_secrets import get_google_oauth_config
from extractor import extract_event_info
from calendar_api import get_calendar_service, get_or_create_calendar, add_event_to_calendar

logger = logging.getLogger(__name__)

# --- Mode Resolution & Configuration ---
APP_VERSION = "6.5"
app_mode = st.query_params.get("mode", "event")

if app_mode == "apartment":
    APP_NAME = "HomeSnap"
    APP_ICON = "🏠"
    DEFAULT_CALENDAR = "Apartment Visits"
    TEXT_PLACEHOLDER = "e.g. Viewing on Friday July 3rd at 6pm, rent is 2200 CHF at Bahnhofstrasse 10\nOR\nhttps://flatfox.ch/..."
    SUBTITLE = f"Capture apartment search viewings directly to your calendar. · v{APP_VERSION}"
    
    BANNER_LEAD = "Think of it as a Pocket where you throw in details about apartment viewings and visits in a separate Google Calendar."
    BANNER_EG = "e.g. an email confirmation with viewing details, a URL from flatfox.ch or homegate.ch, or a screenshot/photo of a listing? Just paste or upload it."
    BANNER_FEAT_2 = "The apartment listing URLs, description text, or uploaded pictures will be sent to Anthropic's API for processing. Anthropic retains API data for up to 30 days for safety monitoring, and does not use commercial API data to train models. Do not submit highly sensitive personal information."
    BANNER_FEAT_3 = f"It will create a new calendar '{DEFAULT_CALENDAR}' and add viewings, not touching your main Calendar. You can even use a different Google account if you want."
else:
    APP_NAME = "EventSnap"
    APP_ICON = "📅"
    DEFAULT_CALENDAR = "Events to Decide"
    TEXT_PLACEHOLDER = "e.g. Photography workshop in Zurich on June 15, 6-9pm\nOR\nhttps://eventbrite.com/..."
    SUBTITLE = f"Capture interesting events directly to your calendar. · v{APP_VERSION}"
    
    BANNER_LEAD = "Think of it as a Pocket where you throw in infos. about interesting events in a separate Google Calendar."
    BANNER_EG = "e.g. an email with 5 events at your club or uni, a URL from meetup.com, or a photo/screenshot of a flyer or poster? Just paste or upload it."
    BANNER_FEAT_2 = "The event URLs, text, or uploaded pictures will be sent to Anthropic's API for processing. Anthropic retains API data for up to 30 days for safety monitoring, and does not use commercial API data to train models. Do not submit highly sensitive personal information."
    BANNER_FEAT_3 = f"It will create a new calendar '{DEFAULT_CALENDAR}' and add events, not touching your main Calendar. You can even use a different Google account if you want."

# --- Page Config & Mobile Styling ---
st.set_page_config(page_title=APP_NAME, page_icon=APP_ICON, layout="centered")

# --- Base URL Resolution & Privacy Policy Routing ---
try:
    base_url = get_google_oauth_config()["redirect_uri"]
    if "?" in base_url:
        base_url = base_url.split("?")[0]
    if base_url.endswith("/"):
        base_url = base_url[:-1]
except Exception:
    base_url = "http://localhost:8501"

privacy_url = f"{base_url}/?page=privacy&mode={app_mode}"
tos_url = f"{base_url}/?page=tos&mode={app_mode}"

if st.query_params.get("page") == "privacy":
    st.title(f"Privacy Policy for {APP_NAME}")
    st.write(f"This application is designed with privacy and security in mind. Please review how your data is handled below:")
    
    st.subheader("No Data Storage")
    if app_mode == "apartment":
        st.write(f"The App does not store any data. The apartment viewings are stored directly in YOUR Google calendar. Login is handled securely by Google Login (OAuth).")
    else:
        st.write(f"The App does not store any data. The events are stored directly in YOUR Google calendar. Login is handled securely by Google Login (OAuth).")
    
    st.subheader("Public LLM Processing")
    if app_mode == "apartment":
        st.write(f"The listing URLs or description text you submit will be interpreted by a public LLM, in this case Anthropic (Claude). Do not submit highly sensitive personal text.")
    else:
        st.write(f"The event URLs or Text you submit will be interpreted by a public LLM, in this case Anthropic (Claude). Do not submit highly sensitive personal text.")
    
    st.subheader("Dedicated Calendar")
    st.write(f"A new calendar named **'{DEFAULT_CALENDAR}'** will be created and used to add items. Your main Calendar remains completely untouched. You can even use a different Google account if you want.")
    
    st.subheader("Full Control")
    st.write(f"You can revoke the permissions from your Google account anytime for {APP_NAME} via your Google Account settings.")
    
    st.write("---")
    st.info("You can close this tab to return to the app.")
    st.stop()

if st.query_params.get("page") == "tos":
    st.title(f"Terms of Service for {APP_NAME}")
    st.write(f"By using this application, you agree to the following terms and usage constraints:")
    
    st.subheader("1. Fair Use & API Abuse Prevention")
    st.write("To ensure availability and manage API costs, the following constraints are enforced per user:")
    st.markdown("- **Input Length Limit:** Text submissions are capped at a maximum of **5,000 characters**.")
    st.markdown("- **Scraping Limits:** A maximum of **3 listing/event URLs** will be processed per capture submission.")
    st.markdown("- **Rate Limiting:** A minimum cooldown period of **5 seconds** is enforced between consecutive capture submissions.")
    st.markdown("- **Session Limit:** Users are limited to **30 capture requests per session**. Reaching this limit requires refreshing the page to start a new session.")
    
    st.subheader("2. No Automated Requests")
    st.write("Automated scripts, bots, or scrape attempts designed to query the application's extraction endpoints directly are strictly prohibited.")

    st.subheader("3. Disclaimer of Liability")
    st.write("This tool is provided 'as is' without warranties of any kind. You are responsible for the content you submit and the permissions granted to access your Google Calendar account.")
    
    st.write("---")
    st.info("You can close this tab to return to the app.")
    st.stop()

icon_html = ""

st.markdown("""
<style>
    /* Mobile-first constraints */
    .block-container {
        max-width: 900px;
        padding-top: 2rem;
        padding-bottom: 2rem;
    }
    .stButton>button {
        width: 100%;
        border-radius: 8px;
        height: 50px;
        font-weight: 600;
        background-color: #4CAF50;
        color: white;
    }
    /* Style Clear button red */
    div.st-key-clearbtn button {
        background-color: #d32f2f !important;
        color: white !important;
        border: 1px solid #d32f2f !important;
    }
    div.st-key-clearbtn button:hover {
        background-color: #b71c1c !important;
        border: 1px solid #b71c1c !important;
    }
    /* Style Logout button orange */
    div.st-key-logoutbtn button {
        background-color: #FF9800 !important; /* Orange */
        color: white !important;
        height: 32px !important;
        padding: 0 10px !important;
        font-size: 0.8rem !important;
        border-radius: 6px !important;
        margin-top: 4px !important;
        font-weight: 600 !important;
        width: auto !important;
    }
    div.st-key-logoutbtn button:hover {
        background-color: #e65100 !important;
    }
    /* Style image picker as a compact button with an image icon */
    div.st-key-img_picker_wrap [data-testid="stFileUploader"] {
        width: 100%;
    }
    div.st-key-img_picker_wrap [data-testid="stFileUploaderDropzone"] {
        padding: 0 !important;
        background: transparent !important;
        border: none !important;
        min-height: 0 !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
    }
    div.st-key-img_picker_wrap [data-testid="stFileUploaderDropzoneInstructions"],
    div.st-key-img_picker_wrap [data-testid="stFileUploaderFile"],
    div.st-key-img_picker_wrap ul,
    div.st-key-img_picker_wrap small {
        display: none !important;
    }
    div.st-key-img_picker_wrap [data-testid="stFileUploaderDropzone"] > span,
    div.st-key-img_picker_wrap [data-testid="stFileUploaderDropzone"] > div {
        width: 100% !important;
    }
    div.st-key-img_picker_wrap [data-testid="stFileUploaderDropzone"] button {
        width: 100% !important;
        height: 50px !important;
        border-radius: 8px !important;
        background-color: #1976D2 !important;
        border: 1px solid #1976D2 !important;
        color: transparent !important;
        font-size: 0 !important;
        padding: 0 !important;
        margin: 0 !important;
        background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24' viewBox='0 0 24 24' fill='none' stroke='white' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='3' width='18' height='18' rx='2' ry='2'/%3E%3Ccircle cx='8.5' cy='8.5' r='1.5'/%3E%3Cpolyline points='21 15 16 10 5 21'/%3E%3C/svg%3E") !important;
        background-repeat: no-repeat !important;
        background-position: center !important;
        background-size: 24px 24px !important;
        cursor: pointer !important;
    }
    div.st-key-img_picker_wrap [data-testid="stFileUploaderDropzone"] button * {
        display: none !important;
    }
    div.st-key-img_picker_wrap [data-testid="stFileUploaderDropzone"] button:hover {
        background-color: #1565C0 !important;
        border-color: #1565C0 !important;
    }
    .stTextInput>div>div>input {
        border-radius: 8px;
    }
    .stTextArea>div>div>textarea {
        border-radius: 8px;
    }
    .title {
        text-align: center;
        font-family: 'Inter', sans-serif;
        color: #1E1E1E;
    }
    .subtitle {
        text-align: center;
        color: #666;
        margin-bottom: 2rem;
    }
    /* Hide top header */
    header {visibility: hidden;}
</style>
""", unsafe_allow_html=True)

# --- Authentication & Auto-Login from Cookie ---
if "credentials" not in st.session_state:
    st.session_state["credentials"] = None

# Attempt automatic login from cookie if no active session credentials
cookies = getattr(st, "context", None) and getattr(st.context, "cookies", None)
if not st.session_state["credentials"] and cookies and "google_tokens" in cookies:
    try:
        encrypted_cookie = cookies["google_tokens"]
        if encrypted_cookie:
            from google.oauth2.credentials import Credentials

            tokens = get_tokens_from_cookie(encrypted_cookie)
            if not tokens:
                raise ValueError("Corrupted or undecryptable token cookie")

            # Check and refresh access token if it's close to expiry
            tokens, was_refreshed = check_and_refresh_tokens(tokens)
            if was_refreshed:
                set_tokens_cookie(tokens)
                st.session_state["google_tokens"] = tokens
                st.session_state["auth_cookie_log"] = "🍪 Auth cookie refreshed and re-saved."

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
                st.session_state["auth_cookie_log"] = "🍪 Found existing auth cookie ('google_tokens'). Auto-logged in successfully!"
    except Exception as e:
        logger.warning(f"Automatic cookie login failed: {e}")
        st.session_state["auth_cookie_log"] = f"⚠️ Cookie auto-login failed: {e}"
        delete_tokens_cookie()

# Check query params for auth code
query_params = st.query_params
if "code" in query_params and not st.session_state["credentials"]:
    try:
        # If code is a list (Streamlit older behavior), get the first item
        code_val = query_params["code"][0] if isinstance(query_params["code"], list) else query_params["code"]
        state_val = query_params["state"][0] if isinstance(query_params["state"], list) else query_params.get("state")
        creds = exchange_code(code_val, state_val)
        st.session_state["credentials"] = creds

        tokens = st.session_state.get("google_tokens")

        # Clean the ?code=&state= from the address bar
        redirect_mode = "apartment" if (state_val and "__mode_apartment" in state_val) else "event"
        st.query_params.clear()
        if redirect_mode == "apartment":
            st.query_params["mode"] = "apartment"

        if tokens:
            set_tokens_cookie(tokens)
            st.session_state["auth_cookie_log"] = "✅ OAuth exchange complete. Encrypted auth cookie ('google_tokens') placed in browser."
        else:
            st.rerun()
    except Exception as e:
        logger.exception("Authentication failed during code exchange.")
        st.error("Authentication failed. Please try logging in again.")

is_logged_in = st.session_state["credentials"] is not None

# --- Web Share Target Payload Extraction ---
SHARE_PARAM_KEYS = ("shared_title", "shared_text", "shared_url", "title", "text", "url")


def _get_query_str(qp, key: str) -> str:
    val = qp.get(key, "")
    if isinstance(val, list):
        val = val[0] if val else ""
    return str(val).strip()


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

if is_logged_in:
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
    st.markdown(f"<h1 class='title'>{icon_html}{APP_NAME} {APP_ICON}</h1>", unsafe_allow_html=True)
    st.markdown(f"<p class='subtitle'>{SUBTITLE}</p>", unsafe_allow_html=True)

def render_info_banner():
    st.markdown(f"""
    <div style="
        background: linear-gradient(135deg, #e8f4fd 0%, #f0e6ff 100%);
        border-left: 4px solid #4285F4;
        border-radius: 10px;
        padding: 1.2rem 1.5rem;
        margin-top: 2rem;
        margin-bottom: 1.5rem;
        font-size: 0.92rem;
        line-height: 1.6;
        color: #333;
    ">
        <p style="margin: 0 0 0.4rem 0; font-weight: 600; font-size: 1rem;">
            {BANNER_LEAD}
        </p>
        <p style="margin: 0 0 0.8rem 0; font-size: 0.85rem; color: #555; font-style: italic;">
            {BANNER_EG}
        </p>
        <p style="margin: 0 0 0.4rem 0; font-weight: 600;">Key Features:</p>
        <ol style="margin: 0; padding-left: 1.4rem;">
            <li>The App does not store any data. The entries are stored in YOUR Google calendar. Login is handled by Google OAuth.</li>
            <li>{BANNER_FEAT_2}</li>
            <li>{BANNER_FEAT_3}</li>
            <li>View and manage the added appointments using Google Calendar App on mobile or desktop.</li>
            <li>You can revoke the permissions from your Google account anytime for {APP_NAME}.</li>
        </ol>
        <p style="margin-top: 1rem; text-align: center;">
            <a href="{privacy_url}" target="_blank" style="color: #4285F4; text-decoration: none; font-weight: 600;">🔒 View Privacy Policy</a>
            <span style="color: #ccc; margin: 0 10px;">|</span>
            <a href="{tos_url}" target="_blank" style="color: #4285F4; text-decoration: none; font-weight: 600;">📄 Terms of Service</a>
        </p>
    </div>
    """, unsafe_allow_html=True)

if not is_logged_in:
    render_title()
    if incoming_shared_payload:
        set_pending_share_cookie(incoming_shared_payload)
        st.info("📲 Shared link/details received! Log in below and your shared item will be pre-filled automatically.")
    render_info_banner()
    st.warning("Please log in to your Google Account to capture events.")

    try:
        login_url = get_login_url(app_mode)
        st.markdown(f"### [🔗 Log In with Google]({login_url})")
    except Exception as e:
        logger.exception("Could not generate login URL.")
        st.error("Could not generate login URL. Please try again later.")

    with st.expander("🔍 Cookie & Authentication Status", expanded=False):
        cookies = getattr(st, "context", None) and getattr(st.context, "cookies", None)
        raw_cookie = cookies.get("google_tokens") if cookies else None
        if raw_cookie:
            st.success(f"🍪 `google_tokens` cookie detected in browser! (Length: {len(str(raw_cookie))} chars)")
        else:
            st.info("ℹ️ No `google_tokens` cookie found in current browser request.")

    st.stop()

# --- Top Right Header (Logout Only) ---
col_space, col_logout = st.columns([9, 2])
with col_logout:
    if st.button("Log Out", key="logoutbtn"):
        # Attempt to revoke the Google OAuth token before clearing session
        tokens = st.session_state.get("google_tokens")
        if tokens:
            # Prefer revoking the refresh token (revokes both); fall back to access token
            token_to_revoke = tokens.get("refresh_token") or tokens.get("access_token")
            if token_to_revoke:
                revoked = revoke_token(token_to_revoke)
                if revoked:
                    st.toast("Google access has been revoked.")
                else:
                    st.toast("Could not revoke Google access. You can revoke it manually in your Google Account security settings.")
        st.session_state["credentials"] = None
        st.session_state.pop("google_tokens", None)
        delete_tokens_cookie()
        st.rerun()

# --- Main App Title ---
render_title()

if st.session_state.pop("share_loaded_notice", False):
    st.info("📲 Shared content loaded! Add any extra notes (such as a viewing date/time) if needed, or tap Capture below.")

if "event_text" not in st.session_state:
    st.session_state["event_text"] = ""
if "uploader_key" not in st.session_state:
    st.session_state["uploader_key"] = 0

def clear_event_text():
    st.session_state["event_text"] = ""
    st.session_state["uploader_key"] = st.session_state.get("uploader_key", 0) + 1

# Calculate dynamic height based on lines
current_text = st.session_state.get("event_text", "")
num_lines = current_text.count("\n") + 1
dynamic_height = max(150, min(num_lines * 24 + 40, 800))  # 150px min, 800px max

input_label = "Paste an apartment listing URL or viewing invitation details:" if app_mode == "apartment" else "Paste an event URL or description:"
image_label = (
    "Or select a picture from your gallery / PC (listing screenshot, invitation):"
    if app_mode == "apartment"
    else "Or select a picture from your gallery / PC (event flyer, poster, screenshot):"
)
button_label = "Capture Viewing" if app_mode == "apartment" else "Capture Event"

event_input = st.text_area(
    input_label,
    key="event_text",
    height=dynamic_height,
    placeholder=TEXT_PLACEHOLDER,
    max_chars=5000
)

# Align Clear + Image Picker on the left, Capture on the right
col_btn1, col_img, col_space, col_btn2 = st.columns([2, 1.3, 4.2, 2.5])
with col_btn1:
    clear_btn = st.button("Clear", on_click=clear_event_text, use_container_width=True, key="clearbtn")
with col_img:
    with st.container(key="img_picker_wrap"):
        uploaded_image = st.file_uploader(
            image_label,
            type=["png", "jpg", "jpeg", "webp", "gif"],
            key=f"event_image_{st.session_state['uploader_key']}",
            label_visibility="collapsed",
        )
with col_btn2:
    submitted = st.button(button_label, use_container_width=True)

if uploaded_image is not None:
    st.image(uploaded_image, caption=f"Selected picture: {uploaded_image.name}", width=280)
        
if submitted:
    import time
    
    # 1. Cooldown Rate-Limiter (5 seconds)
    if "last_capture_time" in st.session_state:
        elapsed = time.time() - st.session_state["last_capture_time"]
        if elapsed < 5:
            st.error("🕒 Please wait 5 seconds before capturing another event.")
            st.stop()
            
    # 2. Session API Call Cap (30 calls per session)
    if "api_calls_count" not in st.session_state:
        st.session_state["api_calls_count"] = 0
    if st.session_state["api_calls_count"] >= 30:
        st.error("🚫 Session limit reached (maximum 30 captures per session). Please refresh the page to reset.")
        st.stop()

    input_error = (
        "Please enter a URL, viewing details, or select a picture."
        if app_mode == "apartment"
        else "Please enter a URL, event description, or select a picture."
    )
    spinner_msg = "Extracting viewing details..." if app_mode == "apartment" else "Extracting event details..."
    
    if not event_input.strip() and uploaded_image is None:
        st.error(input_error)
    elif uploaded_image is not None and uploaded_image.size > 10 * 1024 * 1024:
        st.error("⚠️ Image is too large (maximum 10 MB). Please select a smaller picture.")
    else:
        images_payload = (
            [(uploaded_image.getvalue(), uploaded_image.type)]
            if uploaded_image is not None
            else None
        )
        with st.spinner(spinner_msg):
            try:
                # 1. Extract Info
                details_list = extract_event_info(
                    event_input,
                    model="claude-haiku-5-5",
                    images=images_payload,
                )
                
                # Process each extracted event with smart calendar routing
                service = get_calendar_service(st.session_state["credentials"])
                calendar_id_cache = {}

                for idx, details in enumerate(details_list, start=1):
                    is_apartment_entry = (app_mode == "apartment") or (details.category == "Apartment Viewing")
                    target_calendar = "Apartment Visits" if is_apartment_entry else "Events to Decide"
                    entry_type = "Viewing" if is_apartment_entry else "Event"

                    st.subheader(f"{entry_type} #{idx}")
                    # 3. Save to Calendar for each event
                    try:
                        if target_calendar not in calendar_id_cache:
                            calendar_id_cache[target_calendar] = get_or_create_calendar(service, target_calendar)
                        calendar_id = calendar_id_cache[target_calendar]
                        event_link = add_event_to_calendar(service, calendar_id, details)
                        st.success(f"🎉 {entry_type} #{idx} added to '{target_calendar}' calendar! [View in Google Calendar]({event_link})")
                    except Exception as e:
                        logger.exception(f"Failed to add event #{idx} to calendar.")
                        st.error(f"Failed to add {entry_type} #{idx} to calendar. Please check your Google connection and try again.")
                    # Show extracted preview (optional, for UX)
                    with st.expander("Extracted Details", expanded=False):
                        st.json(details.model_dump())
                        
                st.session_state["api_calls_count"] = st.session_state.get("api_calls_count", 0) + 1
                st.session_state["last_capture_time"] = time.time()
            except Exception as e:
                logger.exception("Error during event extraction.")
                st.error(f"An unexpected error occurred: {e}. Please try again.")

# --- Information Banner at the Bottom ---
render_info_banner()
