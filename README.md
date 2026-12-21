# HomeSnap 🏠 & EventSnap 📸

A secure, stateless Streamlit Progressive Web App (PWA) that extracts events and apartment viewing details from text or URLs using Anthropic (`claude-haiku-5-5`), adding them directly to your Google Calendar.

---

## 🌟 Key Features

* **Multi-Mode & Smart Calendar Routing:** Access the app in **Event Mode (EventSnap)** or **Apartment Hunting Mode (HomeSnap)** via query parameters (`?mode=apartment`). Extracted items classified as `"Apartment Viewing"` are automatically routed to `"Apartment Visits"`, while general events go to `"Events to Decide"`.
* **Android PWA & Web Share Target:** Installable as a Progressive Web App on Android (Chrome / Samsung Internet / Edge) and Desktop Chrome. Share URLs or text directly from Flatfox, Homegate, WhatsApp, Gmail, or Chrome into **EventSnap** via the system Share Sheet.
* **Smart LLM Extraction:** Automatically parses titles, prices/rents, locations, and descriptions. Uses your local timezone context to correctly resolve relative descriptions like *"Tomorrow at 18:30"* or *"Tonight"*.
* **Unified Context Merging:** Send a listing URL and a separate viewing date/time text block in the same paste; the app automatically scrapes the webpage and correlates it with your visit schedule into a single calendar entry.
* **Persistent Login:** An encrypted 8-hour browser cookie preserves your session across tab closures, silently refreshing expired tokens in the background. Clicking **Log Out** deletes the cookie and revokes access.
* **Stateless & Private:** The app requests the least-privilege scope (`calendar.app.created`), meaning it **cannot** read or edit your primary personal calendar. No user credentials or event details are stored on any backend database.
* **Production-Ready Security:** Hardened against Cross-Site Request Forgery (CSRF) via cryptographic state signatures and protected from Server-Side Request Forgery (SSRF) during URL scraping.

---

## 🛠️ Local Setup & Configuration

Follow these steps to run the application locally:

### 1. Prerequisites
Ensure you have **Python 3.9+** installed.

### 2. Clone and Install Dependencies
```bash
# Clone the repository
git clone https://github.com/your-username/EventSnap.git
cd EventSnap

# Create a virtual environment
python -m venv venv
source venv/bin/activate  # On Windows use: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Configure Google OAuth Credentials
1. Go to the [Google Cloud Console API & Services](https://console.cloud.google.com/).
2. Create a new project.
3. Configure the **OAuth Consent Screen** (User Type: External, Publishing Status: Testing).
   * Request scope: `.../auth/calendar.app.created` (minimum scope to write app-owned events).
4. Go to **Credentials**, click **Create Credentials** -> **OAuth Client ID**.
   * Application type: Web application.
   * Authorized redirect URIs: Add `http://localhost:8501` (and your deployed Streamlit URL when hosting in production).

### 4. Create Streamlit Secrets
Create a file named `.streamlit/secrets.toml` in the project root:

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
> Never commit `.streamlit/secrets.toml` to GitHub! It is ignored by default in the project's `.gitignore` file.

### 5. Run the Application Locally
```bash
# Optional: install PWA manifest & service worker into your local venv's Streamlit static root
python pwa_setup.py

streamlit run app.py
```
Open `http://localhost:8501` in your browser. To access the Apartment Hunting mode directly, navigate to `http://localhost:8501/?mode=apartment`.

---

## ☁️ Deploying to Google Cloud Run (Recommended)

Running on **Google Cloud Run** (`europe-west6` Zürich) eliminates Streamlit Community Cloud hibernation screens, enables root-level PWA `share_target` support, and scales to zero within Google Cloud's free tier.

### 1. Deploy from Source
From the `EventSnap` directory (with the [Google Cloud SDK](https://cloud.google.com/sdk) installed and authenticated):

Store sensitive keys (`ANTHROPIC_API_KEY`, `GOOGLE_OAUTH_CLIENT_SECRET`, `APP_SECRET_KEY`) in Google Cloud Secret Manager and reference them via `--set-secrets` rather than passing them in plaintext `--set-env-vars`:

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

*(Tip: On the first deploy, set a placeholder for `GOOGLE_OAUTH_REDIRECT_URI`, copy the generated `https://eventsnap-xxxx.europe-west6.run.app` URL from the output, add that URL under **Authorized redirect URIs** and **Authorized JavaScript origins** in Google Cloud Console -> Credentials, and update the env var with `gcloud run services update eventsnap --region europe-west6 --update-env-vars GOOGLE_OAUTH_REDIRECT_URI=https://eventsnap-xxxx.europe-west6.run.app`.)*

### 2. Install as a Web Share Target on Mobile
* **Android (Chrome / Edge / Samsung Internet):**
  1. Open your deployed `https://...run.app` URL in Chrome and log in with Google once (sets the 8h encrypted cookie).
  2. Tap the browser menu (**⋮**) -> **Add to Home screen / Install app**.
  3. **EventSnap** now appears natively in the Android **Share** menu across all apps (Chrome, Flatfox, Homegate, WhatsApp, Gmail). Long-pressing the home-screen icon also exposes quick shortcuts for **Event** and **Viewing** modes.
* **iOS (Safari):**
  * Because Apple WebKit does not support PWA `share_target`, create a 2-step **Apple Shortcut** (*Receive Any input from Share Sheet* -> *URL Encode* -> *Open URLs* `https://YOUR_CLOUD_RUN_URL/?text=[Encoded Input]`).

---

## 🔒 Security Measures & Known Limitations

* **OAuth Login CSRF Defense (HMAC State + PKCE):** Uses a dedicated `APP_SECRET_KEY` with HKDF-SHA256 domain separation to derive isolated keys for OAuth `state` signing, encrypted session cookies (`google_tokens`, 8h server-side + browser TTL), temporary share cookies (`pending_share`, 10m TTL), and PKCE verifiers (`oauth_pkce`, 15m TTL) binding OAuth callbacks to the initiating browser.
* **Redirect-Safe SSRF Filtering:** Validates every redirect hop (up to 5 hops) against globally routable public IPs on HTTP(S) ports (blocking loopback, private, link-local, CGNAT `100.64.0.0/10`, multicast, and IPv4-mapped IPv6 addresses) and caps response bodies at 2 MB with a 15-second total timeout. *Accepted risk:* DNS rebinding between DNS validation and socket connect is documented as a known limitation for this project.
* **API Abuse & Upload Controls:** Limits text inputs to 5,000 characters, images to 10 MB / 65 megapixels (validated by Pillow with no raw-byte fallback), scrapes at most 3 URLs per request, caps extracted events at 10 per submission, and enforces a 5-second cooldown and 30-capture daily limit per Google account (in-memory per server instance). Set a hard monthly spend cap in the Anthropic Console as an additional safeguard.
* **Security Headers (Platform Limitation):** HTTP security headers (`Content-Security-Policy`, `Strict-Transport-Security`, `X-Frame-Options`) cannot be configured on Streamlit Community Cloud. If strict response headers are required, self-host the included `Dockerfile` behind a reverse proxy or Cloud Load Balancer that injects those headers.

---

## 📄 License
This project is licensed under the MIT License.
