# HomeSnap 🏠 & EventSnap 📸

A secure, stateless Streamlit Progressive Web App (PWA) that extracts events and apartment viewing details from text or URLs using Anthropic (`claude-haiku-5-5`), adding them directly to your Google Calendar.

---

## 🌟 Key Features

* **Multi-Mode & Smart Calendar Routing:** Access the app in **Event Mode (EventSnap)** or **Apartment Hunting Mode (HomeSnap)** via query parameters (`?mode=apartment`). Extracted items classified as `"Apartment Viewing"` are automatically routed to `"Apartment Visits"`, while general events go to `"Events to Decide"`.
* **Android PWA & Web Share Target:** Installable as a Progressive Web App on Android (Chrome / Samsung Internet / Edge) and Desktop Chrome. Share URLs or text directly from Flatfox, Homegate, WhatsApp, Gmail, or Chrome into **EventSnap** via the system Share Sheet.
* **Smart LLM Extraction:** Automatically parses titles, prices/rents, locations, and descriptions. Uses your local timezone context to correctly resolve relative descriptions like *"Tomorrow at 18:30"* or *"Tonight"*.
* **Unified Context Merging:** Send a listing URL and a separate viewing date/time text block in the same paste; the app automatically scrapes the webpage and correlates it with your visit schedule into a single calendar entry.
* **Persistent Login:** A secure 24-hour cookie-based auto-login preserves your session across tab closures, silently refreshing expired tokens in the background.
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
  --set-env-vars "ANTHROPIC_API_KEY=YOUR_ANTHROPIC_KEY,GOOGLE_OAUTH_CLIENT_ID=YOUR_CLIENT_ID,GOOGLE_OAUTH_CLIENT_SECRET=YOUR_CLIENT_SECRET,GOOGLE_OAUTH_REDIRECT_URI=https://YOUR_CLOUD_RUN_URL"
```

*(Tip: On the first deploy, set a placeholder for `GOOGLE_OAUTH_REDIRECT_URI`, copy the generated `https://eventsnap-xxxx.europe-west6.run.app` URL from the output, add that URL under **Authorized redirect URIs** and **Authorized JavaScript origins** in Google Cloud Console -> Credentials, and update the env var with `gcloud run services update eventsnap --region europe-west6 --update-env-vars GOOGLE_OAUTH_REDIRECT_URI=https://eventsnap-xxxx.europe-west6.run.app`.)*

### 2. Install as a Web Share Target on Mobile
* **Android (Chrome / Edge / Samsung Internet):**
  1. Open your deployed `https://...run.app` URL in Chrome and log in with Google once (sets the 24h encrypted cookie).
  2. Tap the browser menu (**⋮**) -> **Add to Home screen / Install app**.
  3. **EventSnap** now appears natively in the Android **Share** menu across all apps (Chrome, Flatfox, Homegate, WhatsApp, Gmail). Long-pressing the home-screen icon also exposes quick shortcuts for **Event** and **Viewing** modes.
* **iOS (Safari):**
  * Because Apple WebKit does not support PWA `share_target`, create a 2-step **Apple Shortcut** (*Receive Any input from Share Sheet* -> *URL Encode* -> *Open URLs* `https://YOUR_CLOUD_RUN_URL/?text=[Encoded Input]`).

---

## 🔒 Security Measures

* **Stateless CSRF Prevention:** Integrates HMAC-SHA256 tokens using the client secret to sign redirect parameters, securing authentication statelessly without relying on fickle memory sessions.
* **Scraper SSRF Filtering:** Resolves target domain IPs and blocks requests attempting to access local networks (`localhost`) or cloud metadata endpoints (`169.254.169.254`).
* **API Abuse Controls:** Limits text inputs to 5,000 characters, scrapes a maximum of 3 URLs per request, and enforces a 5-second cooldown alongside session caps to prevent automated token depletion.

---

## 📄 License
This project is licensed under the MIT License.
