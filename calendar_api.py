from googleapiclient.discovery import build
import json
import logging
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

CALENDAR_SUMMARY = "Events to Decide"

def get_calendar_service(credentials):
    """Builds and returns the Google Calendar API service."""
    return build('calendar', 'v3', credentials=credentials)

def get_primary_calendar_id(service) -> Optional[str]:
    """Return the user's primary calendar ID (account email) using calendarlist.readonly."""
    try:
        entry = service.calendarList().get(calendarId='primary').execute()
        cal_id = entry.get('id')
        return str(cal_id).strip() if cal_id else None
    except Exception as e:
        logger.warning(f"Could not resolve primary calendar ID: {e}")
        return None

def get_or_create_calendar(service, calendar_summary=CALENDAR_SUMMARY, user_timezone: str = "Europe/Zurich"):
    """Finds the calendar by summary, creates it if not found, and returns its ID."""
    page_token = None
    while True:
        calendar_list = service.calendarList().list(pageToken=page_token).execute()
        for calendar_list_entry in calendar_list.get('items', []):
            if calendar_list_entry['summary'] == calendar_summary:
                return calendar_list_entry['id']
        page_token = calendar_list.get('nextPageToken')
        if not page_token:
            break
            
    # If we get here, the calendar doesn't exist. Create it.
    calendar = {
        'summary': calendar_summary,
        'timeZone': user_timezone or 'Europe/Zurich'
    }
    created_calendar = service.calendars().insert(body=calendar).execute()
    return created_calendar['id']

def add_event_to_calendar(service, calendar_id: str, event_details, user_timezone: str = "Europe/Zurich"):
    """Adds the extracted event to the specified calendar."""
    import urllib.parse
    
    description_text = f"{event_details.description}\n\nCategory: {event_details.category}\nPrice: {event_details.price}\n\nSource: {event_details.source_url or 'Manual Text Input'}"
    
    if event_details.category == "Apartment Viewing":
        available_from = getattr(event_details, "available_from", None) or ""
        monthly_rent = getattr(event_details, "monthly_rent", None) or ""
        source = getattr(event_details, "source", None) or ""
        description_text += f"\n\nAvailable From: {available_from}\nMonthly Rent: {monthly_rent}\nSource Platform: {source}"
    
    if event_details.location and event_details.location.lower() != 'online':
        encoded_location = urllib.parse.quote(event_details.location)
        maps_link = f"https://www.google.com/maps/search/?api=1&query={encoded_location}"
        description_text += f"\n\nGoogle Maps: {maps_link}"

    event_body = {
        'summary': event_details.title,
        'description': description_text,
        'status': 'tentative',
    }
    
    if event_details.location:
        event_body['location'] = event_details.location

    from datetime import timedelta
    from zoneinfo import ZoneInfo

    tz_name = user_timezone or "Europe/Zurich"
    try:
        local_tz = ZoneInfo(tz_name)
    except Exception:
        tz_name = "Europe/Zurich"
        local_tz = ZoneInfo(tz_name)
    
    # Determine start date (default to today in device timezone if missing)
    start_date = event_details.start_date
    if not start_date:
        start_date = datetime.now(local_tz).strftime("%Y-%m-%d")
        
    start_time = event_details.start_time
    
    # Build start datetime if start_time is present
    if start_time:
        try:
            start_dt = datetime.strptime(f"{start_date} {start_time}", "%Y-%m-%d %H:%M")
        except ValueError:
            start_dt = None
    else:
        start_dt = None

    # Handle end date/time
    end_date = event_details.end_date or start_date
    end_time = event_details.end_time
    
    # Default duration: 30 minutes for apartment viewings, 2 hours for other events
    if event_details.category == "Apartment Viewing":
        default_duration = timedelta(minutes=30)
    else:
        default_duration = timedelta(hours=2)
        
    if start_dt:
        if end_time:
            try:
                end_dt = datetime.strptime(f"{end_date} {end_time}", "%Y-%m-%d %H:%M")
            except ValueError:
                end_dt = start_dt + default_duration
        else:
            # Default if end time is not specified
            end_dt = start_dt + default_duration
            
        event_body['start'] = {
            'dateTime': start_dt.strftime("%Y-%m-%dT%H:%M:00"),
            'timeZone': tz_name
        }
        event_body['end'] = {
            'dateTime': end_dt.strftime("%Y-%m-%dT%H:%M:00"),
            'timeZone': tz_name
        }
    else:
        # All-day event
        # Google Calendar requires the end date to be exclusive for all-day events.
        # If end_date is identical to start_date, increment it by 1 day.
        if end_date == start_date:
            try:
                start_dt_parsed = datetime.strptime(start_date, "%Y-%m-%d")
                end_dt_parsed = start_dt_parsed + timedelta(days=1)
                end_date = end_dt_parsed.strftime("%Y-%m-%d")
            except Exception:
                pass
        event_body['start'] = {'date': start_date}
        event_body['end'] = {'date': end_date}
        
    created_event = service.events().insert(calendarId=calendar_id, body=event_body).execute()
    return created_event.get('htmlLink')
