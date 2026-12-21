# EventSnap 📅

Don't create calendar entries, capture them! A secure, stateless Streamlit Progressive Web App (PWA) that extracts event details from URLs, pictures/flyers (including HEIC/HEIF), or free text using Anthropic (`claude-haiku-5-5`) — saving directly to Google Calendar or exporting a standard `.ics` (iCalendar) file without logging in.

---

## 🌟 Key Features

* **Two Capture Modes:**
  * **Google Calendar Mode:** Sign in with Google OAuth (PKCE) to save events directly into a dedicated `"Events to Decide"` Google Calendar, leaving your primary calendar untouched.
  * **Guest `.iCAL` Mode (`?guest=ical`):** No Google login required — extract event details and automatically download a standards-compliant `.ics` file for Apple Calendar, Google Calendar, Outlook, or any calendar app.
* **URL, Picture & Free-Text Input:** Paste an event URL, upload a flyer/poster/screenshot (JPG, PNG, HEIC/HEIF, WEBP, GIF), or type free text.
* **Automatic Device Timezone:** Detects your browser's local IANA timezone (`st.context.timezone`) to resolve relative dates like *"Tomorrow at 18:30"* accurately.
* **Android PWA & Web Share Target:** Installable as a Progressive Web App on Android (Chrome / Samsung Internet / Edge) and Desktop Chrome. Share URLs or text directly from Chrome, WhatsApp, Gmail, or Meetup into **EventSnap** via the system Share Sheet.
* **Stateless & Private:** Uses least-privilege Google Calendar scopes (`calendar.app.created` + `calendar.calendarlist.readonly`) and stores no database of user events or images.

---

## 🛠️ Local Setup & Configuration

### 1. Prerequisites
Ensure you have **Python 3.10+** installed.

### 2. Clone and Install Dependencies
```bash
git clone https://github.com/your-username/EventSnap.git
cd EventSnap

python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

pip install -r requirements.txt
```

### 3. Configure Google OAuth Credentials
1. Go to the [Google Cloud Console API & Services](https://console.cloud.google.com/).
2. Create a new project and enable the **Google Calendar API**.
3. Configure the **OAuth Consent Screen** with scopes `.../auth/calendar.app.created` and `.../auth/calendar.calendarlist.readonly`.
4. Create an **OAuth Client ID** (Web application) and add `http://localhost:8501` (and your production URL) under **Authorized redirect URIs**.

### 4. Create Streamlit Secrets
Create `.streamlit/secrets.toml` in the project root:

```toml
ANTHROPIC_API_KEY = "your-anthropic-api-key"
# Generate with: python -c "import secrets; print(secrets.token_urlsafe(48))"
APP_SECRET_KEY = "your-random-48-byte-app-secret-key"
# Optional: required only if using an org-level (non-workspace-scoped) Anthropic API key
# ANTHROPIC_WORKSPACE_ID = "wrkspc_..."

[google_oauth]
client_id = "your-google-oauth-client-id.apps.googleusercontent.com"
client_secret = "your-google-oauth-client-secret"
redirect_uri = "http://localhost:8501"
```

> [!WARNING]
> Never commit `.streamlit/secrets.toml` to GitHub! It is ignored by default in `.gitignore`.

### 5. Run Locally
```bash
# Optional: install PWA manifest & service worker into your local venv's Streamlit static root
python pwa_setup.py

streamlit run app.py
```
Open `http://localhost:8501` in your browser (or `http://localhost:8501/?guest=ical` for Guest `.iCAL` mode).

---

## ☁️ Deploying to Google Cloud Run (Recommended)

Running on **Google Cloud Run** (`europe-west6` Zürich) eliminates Streamlit Community Cloud hibernation screens, enables root-level PWA `share_target` support, and scales to zero within Google Cloud's free tier.

Store sensitive keys (`ANTHROPIC_API_KEY`, `GOOGLE_OAUTH_CLIENT_SECRET`, `APP_SECRET_KEY`) in Google Cloud Secret Manager and reference them via `--set-secrets`:

```powershell
gcloud run deploy eventsnap `
  --source . `
  --region europe-west6 `
  --platform managed `
  --allow-unauthenticated `
  --cpu-boost `
  --session-affinity `
  --timeout 3600 `
  --min-instances 0 `
  --max-instances 2 `
  --set-env-vars "GOOGLE_OAUTH_CLIENT_ID=YOUR_CLIENT_ID,GOOGLE_OAUTH_REDIRECT_URI=https://YOUR_CLOUD_RUN_URL" `
  --set-secrets "ANTHROPIC_API_KEY=anthropic-api-key:latest,GOOGLE_OAUTH_CLIENT_SECRET=google-oauth-client-secret:latest,APP_SECRET_KEY=eventsnap-app-secret-key:latest"
```

---

## 🔒 Security Measures & Known Limitations

* **OAuth Login CSRF Defense (HMAC State + PKCE):** Uses a dedicated `APP_SECRET_KEY` with HKDF-SHA256 domain separation to derive isolated keys for OAuth `state` signing, session cookies, and PKCE S256 verification (server-side single-use store with cookie fallback).
* **Redirect-Safe SSRF Filtering:** Validates every redirect hop (up to 5 hops) against globally routable public IPs on HTTP(S) ports (blocking loopback, private, link-local, CGNAT `100.64.0.0/10`, multicast, and IPv4-mapped IPv6 addresses) and caps response bodies at 2 MB with a 15-second total timeout. *Accepted risk:* DNS rebinding between DNS validation and socket connect is a known limitation.
* **iCalendar Injection Defense:** Escapes all RFC 5545 text fields, folds lines to 75 octets, and strips CR/LF characters while enforcing `http(s)://` validation on `URL:` fields.
* **API Abuse & Upload Controls:** Limits text inputs to 5,000 characters, images to 10 MB / 65 megapixels (validated by Pillow and re-encoded to clean JPEG), scrapes at most 3 URLs per request, caps extracted events at 10 per submission, enforces a 3-second cooldown, 30 captures/day for signed-in accounts, and 3 extractions/10 minutes per guest device with a global hard cap of 120 guest extractions/hour (using rightmost proxy IP parsing). Set a hard monthly spend cap in the Anthropic Console as an additional safeguard.

---

## ⚠️ Disclaimer
This is experimental software provided free of charge on an "as is" basis with no warranties or claims whatsoever. Always verify extracted event details before relying on them.

---

## 📄 License
This project is licensed under the MIT License.
