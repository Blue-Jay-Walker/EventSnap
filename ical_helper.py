"""RFC 5545 iCalendar (.ics) file generator for EventSnap & HomeSnap."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import re
import urllib.parse
import uuid


DEFAULT_TZ_NAME = "Europe/Zurich"


def _resolve_tz(user_timezone: str) -> ZoneInfo:
    try:
        return ZoneInfo(user_timezone or DEFAULT_TZ_NAME)
    except Exception:
        return ZoneInfo(DEFAULT_TZ_NAME)


def _escape_ics_text(text: str) -> str:
    """Escape special characters per RFC 5545 Section 3.3.11."""
    if not text:
        return ""
    text = text.replace("\\", "\\\\")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\n", "\\n")
    text = text.replace(";", "\\;")
    text = text.replace(",", "\\,")
    return text


def _fold_ics_line(line: str, max_octets: int = 75) -> str:
    """Fold a content line to <= 75 UTF-8 octets per RFC 5545 Section 3.1."""
    encoded = line.encode("utf-8")
    if len(encoded) <= max_octets:
        return line

    folded_parts = []
    current = ""
    limit = max_octets
    for ch in line:
        ch_len = len(ch.encode("utf-8"))
        if len(current.encode("utf-8")) + ch_len > limit:
            folded_parts.append(current)
            current = ch
            limit = max_octets - 1  # account for leading space on continuation lines
        else:
            current += ch
    if current:
        folded_parts.append(current)

    return "\r\n ".join(folded_parts)


def _build_description(event_details) -> str:
    """Mirror calendar_api.py's structured description layout."""
    description_text = (
        f"{event_details.description}\n\n"
        f"Category: {event_details.category}\n"
        f"Price: {event_details.price}\n\n"
        f"Source: {event_details.source_url or 'Manual Text Input'}"
    )

    if event_details.category == "Apartment Viewing":
        available_from = getattr(event_details, "available_from", None) or ""
        monthly_rent = getattr(event_details, "monthly_rent", None) or ""
        source = getattr(event_details, "source", None) or ""
        description_text += (
            f"\n\nAvailable From: {available_from}\n"
            f"Monthly Rent: {monthly_rent}\n"
            f"Source Platform: {source}"
        )

    if event_details.location and event_details.location.lower() != "online":
        encoded_location = urllib.parse.quote(event_details.location)
        maps_link = f"https://www.google.com/maps/search/?api=1&query={encoded_location}"
        description_text += f"\n\nGoogle Maps: {maps_link}"

    return description_text


def _format_utc(dt_local: datetime, local_tz: ZoneInfo) -> str:
    """Convert device-local naive datetime to UTC RFC 5545 format."""
    aware = dt_local.replace(tzinfo=local_tz).astimezone(timezone.utc)
    return aware.strftime("%Y%m%dT%H%M%SZ")


def generate_ics(events_list: list, user_timezone: str = DEFAULT_TZ_NAME) -> bytes:
    """Generate a standards-compliant RFC 5545 .ics file (UTF-8 bytes) for one or more EventDetails."""
    local_tz = _resolve_tz(user_timezone)
    now_utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    today_local = datetime.now(local_tz).strftime("%Y-%m-%d")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//EventSnap//EventSnap & HomeSnap//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]

    for details in events_list:
        uid = f"{uuid.uuid4()}@eventsnap"
        start_date = details.start_date or today_local
        start_time = details.start_time
        end_date = details.end_date or start_date
        end_time = details.end_time

        default_duration = (
            timedelta(minutes=30)
            if details.category == "Apartment Viewing"
            else timedelta(hours=2)
        )

        start_dt = None
        if start_time:
            try:
                start_dt = datetime.strptime(f"{start_date} {start_time}", "%Y-%m-%d %H:%M")
            except ValueError:
                start_dt = None

        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:{uid}")
        lines.append(f"DTSTAMP:{now_utc}")

        if start_dt:
            if end_time:
                try:
                    end_dt = datetime.strptime(f"{end_date} {end_time}", "%Y-%m-%d %H:%M")
                    if end_dt <= start_dt:
                        end_dt = start_dt + default_duration
                except ValueError:
                    end_dt = start_dt + default_duration
            else:
                end_dt = start_dt + default_duration

            lines.append(f"DTSTART:{_format_utc(start_dt, local_tz)}")
            lines.append(f"DTEND:{_format_utc(end_dt, local_tz)}")
        else:
            # All-day event: DTEND is exclusive per RFC 5545
            try:
                start_d = datetime.strptime(start_date, "%Y-%m-%d")
                end_d = datetime.strptime(end_date, "%Y-%m-%d")
                if end_d <= start_d:
                    end_d = start_d + timedelta(days=1)
                lines.append(f"DTSTART;VALUE=DATE:{start_d.strftime('%Y%m%d')}")
                lines.append(f"DTEND;VALUE=DATE:{end_d.strftime('%Y%m%d')}")
            except ValueError:
                fallback_d = datetime.now(local_tz)
                lines.append(f"DTSTART;VALUE=DATE:{fallback_d.strftime('%Y%m%d')}")
                lines.append(f"DTEND;VALUE=DATE:{(fallback_d + timedelta(days=1)).strftime('%Y%m%d')}")

        lines.append(f"SUMMARY:{_escape_ics_text(details.title)}")
        lines.append(f"DESCRIPTION:{_escape_ics_text(_build_description(details))}")

        if details.location:
            lines.append(f"LOCATION:{_escape_ics_text(details.location)}")

        if details.source_url:
            lines.append(f"URL:{details.source_url}")

        lines.append("STATUS:TENTATIVE")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")

    folded = [_fold_ics_line(ln) for ln in lines]
    return ("\r\n".join(folded) + "\r\n").encode("utf-8")


def build_ics_filename(events_list: list) -> str:
    """Create a clean, filesystem-safe .ics filename."""
    if not events_list:
        return "eventsnap.ics"
    if len(events_list) == 1:
        raw_title = (events_list[0].title or "event").strip().lower()
        slug = re.sub(r"[^a-z0-9]+", "_", raw_title).strip("_")[:48]
        return f"{slug or 'event'}.ics"
    return f"eventsnap_{len(events_list)}_events.ics"
