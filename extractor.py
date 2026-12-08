import streamlit as st
import requests
from bs4 import BeautifulSoup
from anthropic import Anthropic
from pydantic import BaseModel, Field
from typing import Optional, Literal
from urllib.parse import urlparse
import base64
import io
import re
from datetime import datetime, timedelta
import logging
from PIL import Image, ImageOps
from config_secrets import get_anthropic_api_key, get_anthropic_workspace_id

logger = logging.getLogger(__name__)

# Structured output definition
class EventDetails(BaseModel):
    title: str = Field(description="The title of the event")
    start_date: Optional[str] = Field(description="Start date in YYYY-MM-DD format.")
    start_time: Optional[str] = Field(description="Start time normalized to 24-hour HH:MM format (e.g., '18:30' instead of '6:30pm' or '18.30'). Null if not mentioned.")
    end_date: Optional[str] = Field(description="End date in YYYY-MM-DD format. Null if not mentioned.")
    end_time: Optional[str] = Field(description="End time normalized to 24-hour HH:MM format. Null if not mentioned.")
    category: Literal["Tech", "AI", "Investing", "Social", "Games", "Outdoor activity", "Spiritual", "Apartment Viewing"] = Field(description="Event category. Use 'Apartment Viewing' if the content is an apartment viewing schedule or listing.")
    price: str = Field(description="Ticket price or 'Free'.")
    location: Optional[str] = Field(description="Physical location or 'Online'.")
    description: str = Field(description="Short description of the event.")
    source_url: Optional[str] = Field(description="Source URL if provided.")
    available_from: Optional[str] = Field(default=None, description="For 'Apartment Viewing' only: the date when the apartment is available from (usually YYYY-MM-DD, or text if not clear). Leave null if it cannot be determined.")
    monthly_rent: Optional[str] = Field(default=None, description="For 'Apartment Viewing' only: monthly rent amount in CHF (e.g., '2500'). Leave null if it cannot be found.")
    source: Optional[str] = Field(default=None, description="For 'Apartment Viewing' only: the platform or website source of the listing (e.g. 'Flatfox', 'homegate.ch', or a text mention like 'an email'). Extract from either the text or the URL. Leave null if it cannot be found.")

def is_safe_url(url: str) -> bool:
    """Check if the URL is public and safe to scrape (prevents SSRF).
    Uses socket.getaddrinfo to resolve all A/AAAA records and rejects
    any address that is private, loopback, link-local, or multicast
    — covering both IPv4 and IPv6 ranges.
    """
    import socket
    import ipaddress
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        hostname = parsed.hostname
        if not hostname:
            return False

        # getaddrinfo resolves both IPv4 and IPv6 addresses
        results = socket.getaddrinfo(hostname, None)
        if not results:
            return False

        for info in results:
            ip_str = info[4][0]
            # Strip IPv6 scope id if present (e.g. "fe80::1%eth0")
            ip_str = ip_str.split("%")[0]
            ip = ipaddress.ip_address(ip_str)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                return False

        return True
    except Exception:
        return False

def scrape_url(url: str) -> str:
    """Fetch page, extract visible text, and prepend title information."""
    if not is_safe_url(url):
        return f"Access denied: URL points to an unsafe or private network address."
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get(url, headers=headers, timeout=10)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        # Title handling (page <title> and Open Graph)
        page_title = soup.title.string if soup.title else ""
        og_title = ""
        og_tag = soup.find("meta", property="og:title")
        if og_tag and og_tag.get("content"):
            og_title = og_tag["content"]
        combined_title = " ".join(filter(None, [page_title, og_title])).strip()
        # Extract structured data BEFORE decomposing scripts
        structured_data = []
        for script in soup.find_all("script", type="application/ld+json"):
            if script.string:
                structured_data.append(script.string)
        next_data = soup.find("script", id="__NEXT_DATA__")
        if next_data and next_data.string:
            structured_data.append(next_data.string)

        # Remove scripts, styles, nav, footer
        for tag in soup(["script", "style", "nav", "footer"]):
            tag.decompose()
        text = soup.get_text(separator=" ")
        # Collapse whitespace into clean lines
        lines = (ln.strip() for ln in text.splitlines())
        chunks = (ph.strip() for ln in lines for ph in ln.split("  "))
        cleaned = "\n".join(ch for ch in chunks if ch)
        
        if structured_data:
            # We truncate the structured data slightly to avoid massive blobs just in case
            structured_text = "\n".join(structured_data)[:15000]
            cleaned += "\n\nStructured Data:\n" + structured_text

        if combined_title:
            cleaned = combined_title + "\n" + cleaned
        return cleaned[:30000]
    except Exception as e:
        return f"Failed to scrape URL: {e}"

def is_url(text: str) -> bool:
    try:
        result = urlparse(text.strip())
        return result.scheme in ("http", "https") and bool(result.netloc)
    except Exception:
        return False


def extract_urls(text: str) -> list[str]:
    """Extract all valid HTTP(S) URLs from text, including inline shared links."""
    raw_matches = re.findall(r"https?://[^\s<>\"']+", text)
    seen = set()
    urls = []
    for match in raw_matches:
        cleaned_url = match.rstrip(".,;:!?)")
        if is_url(cleaned_url) and cleaned_url not in seen:
            seen.add(cleaned_url)
            urls.append(cleaned_url)
    return urls


class EventDetailsList(BaseModel):
    events: list[EventDetails]


MAX_IMAGE_EDGE = 1280
SUPPORTED_MEDIA_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def prepare_image_for_llm(image_bytes: bytes, media_type: Optional[str] = None) -> tuple[str, str]:
    """Auto-orient, downscale (max 1280px edge to minimize vision tokens), and
    base64-encode an image for Anthropic's Messages API.
    Returns (base64_data, normalized_media_type).
    """
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if max(img.size) > MAX_IMAGE_EDGE:
                img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            # Flatten alpha onto white background before JPEG encoding for crisp text readability
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85, optimize=True)
            encoded = base64.b64encode(buf.getvalue()).decode("ascii")
            return encoded, "image/jpeg"
    except Exception as e:
        norm_type = (media_type or "").lower()
        if norm_type == "image/jpg":
            norm_type = "image/jpeg"
        if norm_type in SUPPORTED_MEDIA_TYPES and len(image_bytes) <= 5 * 1024 * 1024:
            logger.warning(f"Image preprocessing failed ({e}); sending original {norm_type} bytes.")
            return base64.b64encode(image_bytes).decode("ascii"), norm_type
        raise ValueError(f"Unsupported or unreadable image file: {e}")


def extract_event_info(
    input_text: str = "",
    model: str = "claude-haiku-5-5",
    images: Optional[list[tuple[bytes, Optional[str]]]] = None,
):
    """Extract event details using Anthropic Claude.
    Returns list[EventDetails].
    Scrapes URLs and combines them with any accompanying text and/or images for unified LLM extraction."""
    input_text = input_text or ""
    images = images or []

    # Find all URLs in the input (both standalone lines and inline mobile shares)
    urls = extract_urls(input_text)

    # Limit to maximum 3 URLs per request to prevent token/request abuse
    if len(urls) > 3:
        st.warning("⚠️ To prevent API overload, only the first 3 URLs will be processed.")
        urls = urls[:3]

    def build_prompt():
        from zoneinfo import ZoneInfo
        zurich_tz = ZoneInfo("Europe/Zurich")
        now = datetime.now(zurich_tz)
        current_date_str = now.strftime("%Y-%m-%d")
        current_time_str = now.strftime("%H:%M")
        current_day_name = now.strftime("%A")
        return (
            f"You are an event extraction assistant. Extract details from the provided text, scraped web content, and/or attached images (such as event flyers, posters, screenshots, or apartment listings). "
            f"If both an image and accompanying text are provided, combine all details from both. "
            f"Interpret dates/times as Europe/Zurich local time. "
            f"Today's reference date is {current_date_str} ({current_day_name}) and the current local time is {current_time_str} (Europe/Zurich timezone). "
            f"Use this reference date and time to resolve relative date/time descriptions like 'tomorrow', 'today', 'next Wednesday', etc. "
            f"If a year is missing, assume the year from today's date ({now.year}). "
            f"Provide dates in YYYY-MM-DD format. "
            f"Convert all start and end times to strict 24-hour 'HH:MM' format, cleaning up any separators like '.' or ';' and converting from AM/PM if necessary (e.g., '14:00' instead of '14.00' or '2pm'). "
            f"Do NOT invent times; return null if not present. "
            f"Check if the text, image, or URL has information like rooms and rents; if so, it is about an apartment viewing/visit. "
            f"Apartment viewings can be provided as a combination of a URL or image (containing flat details) and text (containing the date/time of the visit). "
            f"If the entry is an apartment viewing/visit: "
            f"- Set the category to 'Apartment Viewing'. "
            f"- Set the price to the rent (e.g., '1500 CHF' or '1500/month'). "
            f"- Set the location to the apartment's physical address. "
            f"- Set the title to include the street name and number of the apartment (e.g., 'Apartment Viewing: [Street Name] [Number]')."
            f"- Set 'available_from' to the date the apartment is available from (usually YYYY-MM-DD, or leave blank/null if it cannot be determined)."
            f"- Set 'monthly_rent' to the rent amount in CHF (e.g. '2500', or leave blank/null if it cannot be found)."
            f"- Set 'source' to the source website/platform (either from the text, image, or URL, e.g. 'Flatfox', 'homegate.ch', or leave blank/null if it cannot be found)."
        )

    # Scrape all URLs
    scraped_contents = []
    for url in urls:
        scraped = scrape_url(url)
        scraped_contents.append(f"--- Scraped Content from {url} ---\n{scraped}")

    # Combine scraped contents and the original input
    combined_content = ""
    if scraped_contents:
        combined_content += "\n\n".join(scraped_contents) + "\n\n"

    if input_text.strip():
        combined_content += f"--- User Input ---\n{input_text}"
    elif images:
        combined_content += "Extract all event or apartment viewing details from the attached image(s)."

    if images:
        user_content = []
        for img_bytes, media_type in images:
            b64_data, norm_media_type = prepare_image_for_llm(img_bytes, media_type)
            user_content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": norm_media_type,
                        "data": b64_data,
                    },
                }
            )
        user_content.append({"type": "text", "text": combined_content})
    else:
        user_content = combined_content

    system_prompt = build_prompt()
    try:
        workspace_id = get_anthropic_workspace_id()
        default_headers = {"Accept-Encoding": "gzip, deflate"}
        if workspace_id:
            default_headers["anthropic-workspace-id"] = workspace_id
        client = Anthropic(
            api_key=get_anthropic_api_key(),
            default_headers=default_headers,
        )
        response = client.messages.parse(
            model=model,
            max_tokens=4096,
            system=system_prompt,
            messages=[
                {"role": "user", "content": user_content}
            ],
            output_format=EventDetailsList,
            thinking={"type": "disabled"},
        )
        if response.parsed_output is None:
            raise ValueError("LLM returned no structured event output.")
        details_list = response.parsed_output.events
        
        # Ensure source_url is populated and calculate default end times if missing
        for details in details_list:
            if urls and not details.source_url:
                details.source_url = urls[0]
                
            # If start_time is present but end_time is missing, calculate default end time
            if details.start_date and details.start_time and not details.end_time:
                try:
                    start_dt = datetime.strptime(f"{details.start_date} {details.start_time}", "%Y-%m-%d %H:%M")
                    
                    if details.category == "Apartment Viewing":
                        duration = timedelta(minutes=30)
                    else:
                        duration = timedelta(hours=2)
                        
                    end_dt = start_dt + duration
                    details.end_date = end_dt.strftime("%Y-%m-%d")
                    details.end_time = end_dt.strftime("%H:%M")
                except Exception:
                    pass
                
        return details_list
    except Exception as e:
        logger.error(f"LLM extraction failed: {e}")
        raise e
