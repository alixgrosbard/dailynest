"""
Google Calendar API client for adding events.
Uses the same OAuth credentials as Gmail.
"""

from datetime import datetime, timedelta
from typing import Dict, Optional

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


class CalendarClient:
    def __init__(self, credentials, calendar_id: str = 'primary'):
        """
        Initialize Calendar client with existing credentials.

        Args:
            credentials: Google OAuth2 credentials (from GmailClient)
            calendar_id: Calendar to add events to (default: 'primary')
        """
        self.service = build('calendar', 'v3', credentials=credentials)
        self.calendar_id = calendar_id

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
            # Timed events
            # Ensure proper ISO format with timezone
            if 'T' not in start_time:
                start_time = f"{start_time}T09:00:00"
            if not start_time.endswith('Z') and '+' not in start_time and '-' not in start_time[-6:]:
                start_time = f"{start_time}-05:00"  # Default to ET

            if end_time:
                if 'T' not in end_time:
                    end_time = f"{end_time}T10:00:00"
                if not end_time.endswith('Z') and '+' not in end_time and '-' not in end_time[-6:]:
                    end_time = f"{end_time}-05:00"
            else:
                # Default to 1 hour duration
                start_dt = datetime.fromisoformat(start_time.replace('Z', '+00:00'))
                end_dt = start_dt + timedelta(hours=1)
                end_time = end_dt.isoformat()

            event['start'] = {'dateTime': start_time, 'timeZone': 'America/New_York'}
            event['end'] = {'dateTime': end_time, 'timeZone': 'America/New_York'}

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
