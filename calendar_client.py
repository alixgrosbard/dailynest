"""
Google Calendar API client for adding events.
Uses the same OAuth credentials as Gmail.
"""

from datetime import datetime, timedelta
from typing import Dict, Optional

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


class CalendarClient:
    def __init__(self, credentials, calendar_id: str = 'primary', timezone: str = 'America/New_York'):
        """
        Initialize Calendar client with existing credentials.

        Args:
            credentials: Google OAuth2 credentials (from GmailClient)
            calendar_id: Calendar to add events to (default: 'primary')
            timezone: IANA timezone string (default: 'America/New_York')
        """
        self.service = build('calendar', 'v3', credentials=credentials)
        self.calendar_id = calendar_id
        self.timezone = timezone

    def add_event(self, title: str, start_time: str, end_time: str = None,
                  description: str = None, location: str = None,
                  all_day: bool = False) -> Dict:
        """
        Add an event to Google Calendar.

        Args:
            title: Event title
            start_time: Start time (YYYY-MM-DD for all-day, YYYY-MM-DDTHH:MM:SS for timed)
            end_time: End time (optional, defaults to 1 hour after start or same day for all-day)
            description: Event description
            location: Event location
            all_day: Whether this is an all-day event

        Returns:
            The created event object from Google Calendar API
        """
        event = {
            'summary': title,
            'description': description,
            'location': location,
        }

        if all_day:
            # All-day events use 'date' not 'dateTime'
            start_date = start_time[:10]  # Extract YYYY-MM-DD
            if end_time:
                end_date = end_time[:10]
            else:
                # All-day events need end date to be the next day
                end_dt = datetime.strptime(start_date, '%Y-%m-%d') + timedelta(days=1)
                end_date = end_dt.strftime('%Y-%m-%d')

            event['start'] = {'date': start_date}
            event['end'] = {'date': end_date}
        else:
            # Timed events: normalize start_time to proper ISO format
            start_time = self._normalize_datetime(start_time)

            if end_time:
                end_time = self._normalize_datetime(end_time)
            else:
                # Default to 1 hour duration
                try:
                    start_dt = datetime.fromisoformat(start_time)
                    end_dt = start_dt + timedelta(hours=1)
                    end_time = end_dt.isoformat()
                except ValueError:
                    end_time = start_time  # fallback, same time

            event['start'] = {'dateTime': start_time, 'timeZone': self.timezone}
            event['end'] = {'dateTime': end_time, 'timeZone': self.timezone}

        try:
            created_event = self.service.events().insert(
                calendarId=self.calendar_id,
                body=event
            ).execute()

            print(f"Calendar event created: {created_event.get('htmlLink')}")
            return created_event

        except HttpError as error:
            print(f"Error creating calendar event: {error}")
            raise

    def _normalize_datetime(self, dt_str: str) -> str:
        """Normalize various date/time formats to ISO 8601 (YYYY-MM-DDTHH:MM:SS)."""
        if not dt_str:
            return dt_str
        dt_str = dt_str.strip()

        # Already proper ISO
        if 'T' in dt_str and len(dt_str) >= 19:
            return dt_str

        # "2026-05-02 10:30" -> "2026-05-02T10:30:00"
        if ' ' in dt_str and ':' in dt_str:
            parts = dt_str.split(' ')
            date_part = parts[0][:10]
            time_part = parts[1].split('T')[0]  # strip any trailing T junk
            if len(time_part) == 5:  # HH:MM
                time_part += ':00'
            return f"{date_part}T{time_part}"

        # "2026-05-02" (date only, no time) -> add default 9am
        if len(dt_str) == 10 and '-' in dt_str:
            return f"{dt_str}T09:00:00"

        # "2026-05-02T10:30" (missing seconds)
        if 'T' in dt_str and len(dt_str) == 16:
            return f"{dt_str}:00"

        return dt_str

    def get_event(self, event_id: str) -> Optional[Dict]:
        """Get an event by ID."""
        try:
            return self.service.events().get(
                calendarId=self.calendar_id,
                eventId=event_id
            ).execute()
        except HttpError:
            return None

    def delete_event(self, event_id: str) -> bool:
        """Delete an event by ID."""
        try:
            self.service.events().delete(
                calendarId=self.calendar_id,
                eventId=event_id
            ).execute()
            return True
        except HttpError:
            return False


def generate_calendar_link(title: str, start_time: str, end_time: str = None,
                           description: str = None, location: str = None,
                           all_day: bool = False) -> str:
    """
    Generate a Google Calendar "Add Event" link.
    This opens Google Calendar's event creation page with pre-filled details.
    The user must click "Save" to actually add the event.

    NOTE: This is NOT used in DailyNest - we use our own confirmation page instead.
    Keeping this for reference.
    """
    base_url = "https://calendar.google.com/calendar/render"

    # Format dates for Google Calendar URL
    if all_day:
        # All-day format: YYYYMMDD/YYYYMMDD
        start_formatted = start_time[:10].replace('-', '')
        if end_time:
            end_formatted = end_time[:10].replace('-', '')
        else:
            end_dt = datetime.strptime(start_time[:10], '%Y-%m-%d') + timedelta(days=1)
            end_formatted = end_dt.strftime('%Y%m%d')
        dates = f"{start_formatted}/{end_formatted}"
    else:
        # Timed format: YYYYMMDDTHHmmssZ/YYYYMMDDTHHmmssZ
        start_formatted = start_time.replace('-', '').replace(':', '').replace(' ', 'T')
        if not start_formatted.endswith('Z'):
            start_formatted += 'Z'
        if end_time:
            end_formatted = end_time.replace('-', '').replace(':', '').replace(' ', 'T')
            if not end_formatted.endswith('Z'):
                end_formatted += 'Z'
        else:
            # Default 1 hour
            start_dt = datetime.strptime(start_time[:16], '%Y-%m-%dT%H:%M')
            end_dt = start_dt + timedelta(hours=1)
            end_formatted = end_dt.strftime('%Y%m%dT%H%M%S') + 'Z'
        dates = f"{start_formatted}/{end_formatted}"

    params = {
        'action': 'TEMPLATE',
        'text': title,
        'dates': dates,
    }

    if description:
        params['details'] = description
    if location:
        params['location'] = location

    # Build URL
    from urllib.parse import urlencode
    return f"{base_url}?{urlencode(params)}"
