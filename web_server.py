"""
Flask web server for handling calendar confirmation clicks.
Shows a confirmation page and adds events to Google Calendar when approved.
"""

import os
from pathlib import Path

import yaml
from flask import Flask, render_template_string, redirect, url_for, flash

from database import Database
from gmail_client import GmailClient
from calendar_client import CalendarClient


app = Flask(__name__)
app.secret_key = os.urandom(24)

# Load config
config_path = Path(__file__).parent / "config.yaml"
with open(config_path) as f:
    config = yaml.safe_load(f)

# Initialize components
db = Database()
gmail_client = None
calendar_client = None


def get_calendar_client():
    """Lazy-load calendar client (needs OAuth)."""
    global gmail_client, calendar_client
    if calendar_client is None:
        gmail_client = GmailClient()
        calendar_client = CalendarClient(
            gmail_client.get_credentials(),
            config.get('calendar', {}).get('calendar_id', 'primary')
        )
    return calendar_client


# HTML Templates
CONFIRM_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Add to Calendar - ParentOS</title>
    <style>
        * {
            box-sizing: border-box;
        }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 500px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f5f5f5;
        }
        .container {
            background-color: white;
            border-radius: 12px;
            padding: 24px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        .header {
            text-align: center;
            margin-bottom: 24px;
        }
        .header h1 {
            margin: 0;
            color: #2c3e50;
            font-size: 22px;
        }
        .event-card {
            background-color: #f8f9fa;
            border-radius: 8px;
            padding: 16px;
            margin-bottom: 20px;
            border-left: 4px solid #4285f4;
        }
        .event-title {
            font-size: 18px;
            font-weight: 600;
            color: #2c3e50;
            margin-bottom: 8px;
        }
        .event-detail {
            font-size: 14px;
            color: #666;
            margin-bottom: 4px;
        }
        .child-tag {
            display: inline-block;
            padding: 2px 8px;
            border-radius: 12px;
            font-size: 11px;
            font-weight: 600;
            background-color: #667eea;
            color: white;
            margin-bottom: 8px;
        }
        .buttons {
            display: flex;
            gap: 12px;
            justify-content: center;
        }
        .btn {
            padding: 12px 24px;
            border-radius: 8px;
            font-size: 16px;
            font-weight: 500;
            text-decoration: none;
            cursor: pointer;
            border: none;
            transition: transform 0.1s, box-shadow 0.1s;
        }
        .btn:hover {
            transform: translateY(-1px);
            box-shadow: 0 2px 8px rgba(0,0,0,0.2);
        }
        .btn-primary {
            background-color: #4285f4;
            color: white;
        }
        .btn-secondary {
            background-color: #e0e0e0;
            color: #333;
        }
        .flash {
            padding: 12px;
            border-radius: 8px;
            margin-bottom: 16px;
            text-align: center;
        }
        .flash-success {
            background-color: #d4edda;
            color: #155724;
        }
        .flash-error {
            background-color: #f8d7da;
            color: #721c24;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>📅 Add to Calendar</h1>
        </div>

        {% with messages = get_flashed_messages(with_categories=true) %}
            {% if messages %}
                {% for category, message in messages %}
                    <div class="flash flash-{{ category }}">{{ message }}</div>
                {% endfor %}
            {% endif %}
        {% endwith %}

        <div class="event-card">
            {% if event.child_name %}
                <span class="child-tag">{{ event.child_name }}</span>
            {% endif %}
            <div class="event-title">{{ event.title }}</div>
            <div class="event-detail">📅 {{ event.start_time }}</div>
            {% if event.description %}
                <div class="event-detail">📝 {{ event.description }}</div>
            {% endif %}
        </div>

        <p style="text-align: center; color: #666; font-size: 14px;">
            Click below to add this event to your Google Calendar
        </p>

        <div class="buttons">
            <a href="{{ url_for('add_event', event_id=event.event_id) }}" class="btn btn-primary">
                ✓ Add to Calendar
            </a>
            <a href="javascript:window.close()" class="btn btn-secondary">
                Cancel
            </a>
        </div>
    </div>
</body>
</html>
"""

SUCCESS_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Event Added - ParentOS</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 500px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f5f5f5;
            text-align: center;
        }
        .container {
            background-color: white;
            border-radius: 12px;
            padding: 40px 24px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        .checkmark {
            font-size: 64px;
            margin-bottom: 16px;
        }
        h1 {
            color: #27ae60;
            margin-bottom: 8px;
        }
        p {
            color: #666;
        }
        .btn {
            display: inline-block;
            padding: 12px 24px;
            background-color: #4285f4;
            color: white;
            border-radius: 8px;
            text-decoration: none;
            margin-top: 16px;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="checkmark">✅</div>
        <h1>Event Added!</h1>
        <p><strong>{{ title }}</strong> has been added to your Google Calendar.</p>
        <a href="https://calendar.google.com" class="btn" target="_blank">
            Open Google Calendar
        </a>
        <p style="margin-top: 20px; font-size: 14px;">You can close this window.</p>
    </div>
</body>
</html>
"""

ALREADY_ADDED_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Already Added - ParentOS</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 500px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f5f5f5;
            text-align: center;
        }
        .container {
            background-color: white;
            border-radius: 12px;
            padding: 40px 24px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        .icon {
            font-size: 64px;
            margin-bottom: 16px;
        }
        h1 {
            color: #3498db;
            margin-bottom: 8px;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="icon">ℹ️</div>
        <h1>Already Added</h1>
        <p>This event has already been added to your calendar.</p>
        <p style="margin-top: 20px; font-size: 14px;">You can close this window.</p>
    </div>
</body>
</html>
"""

NOT_FOUND_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Not Found - ParentOS</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 500px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f5f5f5;
            text-align: center;
        }
        .container {
            background-color: white;
            border-radius: 12px;
            padding: 40px 24px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        .icon {
            font-size: 64px;
            margin-bottom: 16px;
        }
        h1 {
            color: #e74c3c;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="icon">❌</div>
        <h1>Event Not Found</h1>
        <p>This event link has expired or is invalid.</p>
        <p style="font-size: 14px; color: #666;">Calendar links expire after 30 days.</p>
    </div>
</body>
</html>
"""


@app.route('/')
def index():
    """Home page - just a simple status."""
    return """
    <html>
    <head><title>ParentOS</title></head>
    <body style="font-family: sans-serif; text-align: center; padding: 50px;">
        <h1>🏠 ParentOS</h1>
        <p>Your Family Command Center is running!</p>
        <p style="color: #666;">Calendar confirmation links from digest emails will work through this server.</p>
    </body>
    </html>
    """


@app.route('/confirm/<event_id>')
def confirm_event(event_id):
    """Show confirmation page for an event."""
    event = db.get_pending_event(event_id)

    if not event:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    if event.get('confirmed'):
        return render_template_string(ALREADY_ADDED_TEMPLATE)

    return render_template_string(CONFIRM_TEMPLATE, event=event)


@app.route('/add/<event_id>')
def add_event(event_id):
    """Actually add the event to Google Calendar."""
    event = db.get_pending_event(event_id)

    if not event:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    if event.get('confirmed'):
        return render_template_string(ALREADY_ADDED_TEMPLATE)

    try:
        # Get calendar client and add event
        cal = get_calendar_client()

        # Build event title with child name
        title = event['title']
        if event.get('child_name') and event['child_name'] not in title:
            title = f"[{event['child_name']}] {title}"

        created_event = cal.add_event(
            title=title,
            start_time=event['start_time'],
            end_time=event.get('end_time'),
            description=event.get('description'),
            all_day=bool(event.get('all_day'))
        )

        # Mark as confirmed in database
        db.confirm_event(event_id, created_event.get('id', ''))

        return render_template_string(SUCCESS_TEMPLATE, title=event['title'])

    except Exception as e:
        flash(f"Error adding event: {str(e)}", 'error')
        return redirect(url_for('confirm_event', event_id=event_id))


@app.route('/health')
def health():
    """Health check endpoint."""
    return {'status': 'ok'}


def run_server(host='0.0.0.0', port=5000, debug=False):
    """Run the Flask server."""
    print(f"Starting ParentOS web server on http://{host}:{port}")
    app.run(host=host, port=port, debug=debug)


if __name__ == '__main__':
    run_server(debug=True)
