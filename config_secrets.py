import os
from typing import Optional
import streamlit as st


def get_anthropic_api_key() -> str:
    """Resolve ANTHROPIC_API_KEY from environment variables (Cloud Run) or st.secrets (local)."""
    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_key:
        return env_key

    try:
        secret_key = st.secrets["ANTHROPIC_API_KEY"]
        if secret_key:
            return str(secret_key).strip()
    except Exception:
        pass

    raise RuntimeError(
        "ANTHROPIC_API_KEY is not configured. Set the ANTHROPIC_API_KEY environment variable or add it to .streamlit/secrets.toml."
    )


def get_anthropic_workspace_id() -> Optional[str]:
    """Resolve optional ANTHROPIC_WORKSPACE_ID for org-level Anthropic API keys."""
    env_ws = os.environ.get("ANTHROPIC_WORKSPACE_ID", "").strip()
    if env_ws:
        return env_ws

    try:
        secret_ws = st.secrets["ANTHROPIC_WORKSPACE_ID"]
        if secret_ws:
            return str(secret_ws).strip()
    except Exception:
        pass

    return None


def get_google_oauth_config() -> dict:
    """Resolve Google OAuth settings from environment variables (Cloud Run) or st.secrets (local)."""
    client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    redirect_uri = os.environ.get("GOOGLE_OAUTH_REDIRECT_URI", "").strip()

    if not (client_id and client_secret and redirect_uri):
        try:
            oauth_secrets = st.secrets["google_oauth"]
            client_id = client_id or str(oauth_secrets.get("client_id", "")).strip()
            client_secret = client_secret or str(oauth_secrets.get("client_secret", "")).strip()
            redirect_uri = redirect_uri or str(oauth_secrets.get("redirect_uri", "")).strip()
        except Exception:
            pass

    if not (client_id and client_secret and redirect_uri):
        raise RuntimeError(
            "Google OAuth configuration is incomplete. Set GOOGLE_OAUTH_CLIENT_ID, "
            "GOOGLE_OAUTH_CLIENT_SECRET, and GOOGLE_OAUTH_REDIRECT_URI (or [google_oauth] in .streamlit/secrets.toml)."
        )

    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
    }


def get_app_secret_key() -> str:
    """Resolve dedicated APP_SECRET_KEY used to derive cookie encryption and OAuth state keys."""
    env_key = os.environ.get("APP_SECRET_KEY", "").strip()
    if env_key:
        return env_key

    try:
        secret_key = st.secrets["APP_SECRET_KEY"]
        if secret_key:
            return str(secret_key).strip()
    except Exception:
        pass

    raise RuntimeError(
        "APP_SECRET_KEY is not configured. Generate one with "
        "`python -c \"import secrets; print(secrets.token_urlsafe(48))\"` "
        "and set APP_SECRET_KEY in environment variables or .streamlit/secrets.toml."
    )
