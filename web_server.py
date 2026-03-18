"""
Flask web server for ParentOS multi-user platform.
Handles authentication, onboarding, dashboard, settings, and calendar confirmations.
"""

import os
import secrets
from pathlib import Path
from datetime import datetime

import yaml
from flask import Flask, render_template, render_template_string, redirect, url_for, flash, request, session

from database import Database
from auth import (
    login_required, onboarding_required, get_current_user, get_current_user_id,
    get_authorization_url, handle_oauth_callback, logout, get_user_credentials
)
from token_manager import TokenManager
from calendar_client import CalendarClient


# Initialize Flask app
app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))

# Load system config (not user-specific)
config_path = Path(__file__).parent / "config.yaml"
if config_path.exists():
    with open(config_path) as f:
        config = yaml.safe_load(f)
else:
    config = {}


# ============ AUTHENTICATION ROUTES ============

@app.route('/')
def index():
    """Landing page or redirect to dashboard if logged in."""
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('landing.html')


@app.route('/auth/login')
def auth_login():
    """Initiate Google OAuth login."""
    authorization_url, state = get_authorization_url()
    return redirect(authorization_url)


@app.route('/auth/callback')
def auth_callback():
    """Handle Google OAuth callback."""
    try:
        result = handle_oauth_callback(request.url)

        if result['is_new_user'] or not result['onboarding_complete']:
            flash('Welcome! Let\'s set up your account.', 'success')
            return redirect(url_for('onboard'))
        else:
            flash('Welcome back!', 'success')
            return redirect(url_for('dashboard'))

    except Exception as e:
        flash(f'Login failed: {str(e)}', 'error')
        return redirect(url_for('index'))


@app.route('/auth/logout')
def auth_logout():
    """Log out the user."""
    logout()
    flash('You have been logged out.', 'success')
    return redirect(url_for('index'))


# ============ ONBOARDING ROUTES ============

@app.route('/onboard')
@login_required
def onboard():
    """Onboarding start page."""
    db = Database()
    user = db.get_user(session['user_id'])

    # If already onboarded, go to dashboard
    if user and user.get('onboarding_complete'):
        return redirect(url_for('dashboard'))

    return render_template('onboard/start.html')


@app.route('/onboard/children', methods=['GET', 'POST'])
@login_required
def onboard_children():
    """Onboarding step 1: Add children."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        school = request.form.get('school', '').strip()
        class_identifier = request.form.get('class_identifier', '').strip()

        if name:
            db.add_child(user_id, name, school or None, class_identifier or None)
            flash(f'Added {name}!', 'success')

        return redirect(url_for('onboard_children'))

    children = db.get_user_children(user_id)
    return render_template('onboard/children.html', children=children)


@app.route('/onboard/categories', methods=['GET', 'POST'])
@login_required
def onboard_categories():
    """Onboarding step 2: Select content categories."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        categories = request.form.getlist('categories')
        if not categories:
            categories = ['school', 'sports_activities', 'medical', 'camps_programs', 'social', 'childcare']
        db.set_content_categories(user_id, categories)
        flash('Categories saved!', 'success')
        return redirect(url_for('onboard_senders'))

    return render_template('onboard/categories.html')


@app.route('/onboard/senders', methods=['GET', 'POST'])
@login_required
def onboard_senders():
    """Onboarding step 3: Add watched senders."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        sender_pattern = request.form.get('sender_pattern', '').strip()
        label = request.form.get('label', '').strip()

        if sender_pattern:
            db.add_watched_sender(user_id, sender_pattern, label or None)
            flash(f'Added {sender_pattern}!', 'success')

        return redirect(url_for('onboard_senders'))

    senders = db.get_user_watched_senders(user_id)
    return render_template('onboard/senders.html', senders=senders)


@app.route('/onboard/recipients', methods=['GET', 'POST'])
@login_required
def onboard_recipients():
    """Onboarding step 4: Add digest recipients."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        name = request.form.get('name', '').strip()
        relationship = request.form.get('relationship', '').strip()

        if email:
            db.add_recipient(user_id, email, name or None, relationship or None)
            flash(f'Added {email}!', 'success')

        return redirect(url_for('onboard_recipients'))

    recipients = db.get_user_recipients(user_id)
    return render_template('onboard/recipients.html', recipients=recipients)


@app.route('/onboard/schedule', methods=['GET', 'POST'])
@login_required
def onboard_schedule():
    """Onboarding step 5: Set digest schedule."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        digest_time = request.form.get('digest_time', '19:00')
        timezone = request.form.get('timezone', 'America/New_York')
        digest_frequency = request.form.get('digest_frequency', 'daily')

        db.update_user(user_id, digest_time=digest_time, timezone=timezone,
                       digest_frequency=digest_frequency, onboarding_complete=1)
        flash('Setup complete! Your digest is scheduled.', 'success')
        return redirect(url_for('dashboard'))

    user = db.get_user(user_id)
    return render_template('onboard/schedule.html', user=user)


# ============ DASHBOARD & SETTINGS ROUTES ============

@app.route('/dashboard')
@onboarding_required
def dashboard():
    """User dashboard."""
    db = Database()
    user_id = session['user_id']

    user = db.get_user(user_id)
    children = db.get_user_children(user_id)
    senders = db.get_user_watched_senders(user_id)
    digests = db.get_user_digest_history(user_id, limit=5)
    recipients = db.get_user_recipients(user_id)

    # Build stats
    with db._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id = ?", (user_id,))
        emails_processed = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM pending_events WHERE user_id = ?", (user_id,))
        events_found = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM digest_history WHERE user_id = ?", (user_id,))
        digests_sent = cursor.fetchone()[0]

    stats = {
        'emails_processed': emails_processed,
        'events_found': events_found,
        'digests_sent': digests_sent,
        'recipients_count': len(recipients) + 1,  # +1 for the user themselves
    }

    return render_template('dashboard.html',
                          user=user,
                          children=children,
                          senders=senders,
                          digests=digests,
                          stats=stats)


@app.route('/settings')
@onboarding_required
def settings():
    """User settings page."""
    db = Database()
    user_id = session['user_id']

    user = db.get_user(user_id)
    children = db.get_user_children(user_id)
    senders = db.get_user_watched_senders(user_id)

    return render_template('settings.html',
                          user=user,
                          children=children,
                          senders=senders)


@app.route('/settings/digest', methods=['POST'])
@onboarding_required
def settings_digest():
    """Update digest preferences."""
    db = Database()
    user_id = session['user_id']

    digest_time = request.form.get('digest_time', '19:00')
    timezone = request.form.get('timezone', 'America/New_York')

    db.update_user(user_id, digest_time=digest_time, timezone=timezone)
    flash('Digest preferences saved!', 'success')
    return redirect(url_for('settings'))


@app.route('/settings/children', methods=['GET', 'POST'])
@onboarding_required
def settings_children():
    """Manage children."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        school = request.form.get('school', '').strip()
        class_identifier = request.form.get('class_identifier', '').strip()

        if name:
            db.add_child(user_id, name, school or None, class_identifier or None)
            flash(f'Added {name}!', 'success')

        return redirect(url_for('settings_children'))

    children = db.get_user_children(user_id)
    return render_template('settings_children.html', children=children)


@app.route('/settings/senders', methods=['GET', 'POST'])
@onboarding_required
def settings_senders():
    """Manage watched senders."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        sender_pattern = request.form.get('sender_pattern', '').strip()
        label = request.form.get('label', '').strip()

        if sender_pattern:
            db.add_watched_sender(user_id, sender_pattern, label or None)
            flash(f'Added {sender_pattern}!', 'success')

        return redirect(url_for('settings_senders'))

    senders = db.get_user_watched_senders(user_id)
    return render_template('settings_senders.html', senders=senders)


@app.route('/delete/child/<child_id>', methods=['POST'])
@login_required
def delete_child(child_id):
    """Delete a child."""
    db = Database()
    db.delete_child(child_id)
    flash('Child removed.', 'success')

    # Redirect back to wherever we came from
    next_url = request.referrer or url_for('settings_children')
    return redirect(next_url)


@app.route('/delete/sender/<int:sender_id>', methods=['POST'])
@login_required
def delete_sender(sender_id):
    """Delete a watched sender."""
    db = Database()
    db.delete_watched_sender(sender_id)
    flash('Sender removed.', 'success')

    next_url = request.referrer or url_for('settings_senders')
    return redirect(next_url)


@app.route('/delete/recipient/<recipient_id>', methods=['POST'])
@login_required
def delete_recipient(recipient_id):
    """Delete a digest recipient."""
    db = Database()
    db.delete_recipient(recipient_id)
    flash('Recipient removed.', 'success')

    next_url = request.referrer or url_for('settings_recipients')
    return redirect(next_url)


@app.route('/settings/recipients', methods=['GET', 'POST'])
@onboarding_required
def settings_recipients():
    """Manage digest recipients."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        name = request.form.get('name', '').strip()
        relationship = request.form.get('relationship', '').strip()

        if email:
            db.add_recipient(user_id, email, name or None, relationship or None)
            flash(f'Added {email}!', 'success')

        return redirect(url_for('settings_recipients'))

    recipients = db.get_user_recipients(user_id)
    return render_template('settings_recipients.html', recipients=recipients)


@app.route('/digest/<int:digest_id>')
@onboarding_required
def view_digest(digest_id):
    """View a past digest's full content."""
    db = Database()
    content = db.get_digest_content(digest_id)

    if not content:
        flash('Digest not found.', 'error')
        return redirect(url_for('dashboard'))

    # The digest content is stored as HTML, render it directly
    return render_template_string(content)


@app.route('/settings/pause', methods=['POST'])
@onboarding_required
def settings_pause():
    """Toggle digest active/paused state."""
    db = Database()
    user_id = session['user_id']
    user = db.get_user(user_id)

    new_state = 0 if user.get('is_active') else 1
    db.update_user(user_id, is_active=new_state)

    if new_state:
        flash('Digests resumed.', 'success')
    else:
        flash('Digests paused.', 'success')

    return redirect(url_for('dashboard'))


@app.route('/trigger-digest', methods=['POST'])
@onboarding_required
def trigger_digest():
    """Manually trigger a digest for the current user."""
    # Import here to avoid circular dependency
    from main import run_digest_for_user

    user_id = session['user_id']

    try:
        run_digest_for_user(user_id)
        flash('Digest sent! Check your email.', 'success')
    except Exception as e:
        flash(f'Error sending digest: {str(e)}', 'error')

    return redirect(url_for('dashboard'))


# ============ CALENDAR CONFIRMATION ROUTES ============

# Keep the old inline templates for calendar confirmations (they work in emails)
CONFIRM_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Add to Calendar - ParentOS</title>
    <style>
        * { box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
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
        .header { text-align: center; margin-bottom: 24px; }
        .header h1 { margin: 0; color: #2c3e50; font-size: 22px; }
        .event-card {
            background-color: #f8f9fa;
            border-radius: 8px;
            padding: 16px;
            margin-bottom: 20px;
            border-left: 4px solid #4285f4;
        }
        .event-title { font-size: 18px; font-weight: 600; color: #2c3e50; margin-bottom: 8px; }
        .event-detail { font-size: 14px; color: #666; margin-bottom: 4px; }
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
        .buttons { display: flex; gap: 12px; justify-content: center; }
        .btn {
            padding: 12px 24px;
            border-radius: 8px;
            font-size: 16px;
            font-weight: 500;
            text-decoration: none;
            cursor: pointer;
            border: none;
        }
        .btn-primary { background-color: #4285f4; color: white; }
        .btn-secondary { background-color: #e0e0e0; color: #333; }
    </style>
</head>
<body>
    <div class="container">
        <div class="header"><h1>Add to Calendar</h1></div>
        <div class="event-card">
            {% if event.child_name %}<span class="child-tag">{{ event.child_name }}</span>{% endif %}
            <div class="event-title">{{ event.title }}</div>
            <div class="event-detail">{{ event.start_time }}</div>
            {% if event.description %}<div class="event-detail">{{ event.description }}</div>{% endif %}
        </div>
        <p style="text-align: center; color: #666; font-size: 14px;">
            Click below to add this event to your Google Calendar
        </p>
        <div class="buttons">
            <a href="{{ url_for('add_event', event_id=event.event_id) }}" class="btn btn-primary">Add to Calendar</a>
            <a href="javascript:window.close()" class="btn btn-secondary">Cancel</a>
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
    <title>Event Added - ParentOS</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            text-align: center;
            padding: 50px 20px;
            background-color: #f5f5f5;
        }
        .container {
            background: white;
            max-width: 400px;
            margin: 0 auto;
            padding: 40px;
            border-radius: 12px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }
        .checkmark { font-size: 64px; }
        h1 { color: #27ae60; }
    </style>
</head>
<body>
    <div class="container">
        <div class="checkmark">✅</div>
        <h1>Event Added!</h1>
        <p><strong>{{ title }}</strong> has been added to your calendar.</p>
        <p style="color: #666; font-size: 14px;">You can close this window.</p>
    </div>
</body>
</html>
"""

ALREADY_ADDED_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Already Added - ParentOS</title>
    <style>
        body {
            font-family: -apple-system, sans-serif;
            text-align: center;
            padding: 50px 20px;
            background-color: #f5f5f5;
        }
        .container {
            background: white;
            max-width: 400px;
            margin: 0 auto;
            padding: 40px;
            border-radius: 12px;
        }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 64px;">ℹ️</div>
        <h1 style="color: #3498db;">Already Added</h1>
        <p>This event has already been added to your calendar.</p>
    </div>
</body>
</html>
"""

NOT_FOUND_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Not Found - ParentOS</title>
    <style>
        body {
            font-family: -apple-system, sans-serif;
            text-align: center;
            padding: 50px 20px;
            background-color: #f5f5f5;
        }
        .container {
            background: white;
            max-width: 400px;
            margin: 0 auto;
            padding: 40px;
            border-radius: 12px;
        }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 64px;">❌</div>
        <h1 style="color: #e74c3c;">Event Not Found</h1>
        <p>This event link has expired or is invalid.</p>
    </div>
</body>
</html>
"""


@app.route('/confirm/<event_id>')
def confirm_event(event_id):
    """Show confirmation page for an event."""
    db = Database()
    event = db.get_pending_event(event_id)

    if not event:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    if event.get('confirmed'):
        return render_template_string(ALREADY_ADDED_TEMPLATE)

    return render_template_string(CONFIRM_TEMPLATE, event=event)


@app.route('/add/<event_id>')
def add_event(event_id):
    """Add event to Google Calendar."""
    db = Database()
    event = db.get_pending_event(event_id)

    if not event:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    if event.get('confirmed'):
        return render_template_string(ALREADY_ADDED_TEMPLATE)

    try:
        # Get calendar client for the event's user
        user_id = event.get('user_id')
        if user_id:
            creds = get_user_credentials(user_id)
        else:
            # Legacy single-user mode
            from gmail_client import GmailClient
            gmail = GmailClient()
            creds = gmail.get_credentials()

        calendar_client = CalendarClient(
            creds,
            config.get('calendar', {}).get('calendar_id', 'primary')
        )

        # Build event title with child name
        title = event['title']
        if event.get('child_name') and event['child_name'] not in title:
            title = f"[{event['child_name']}] {title}"

        created_event = calendar_client.add_event(
            title=title,
            start_time=event['start_time'],
            end_time=event.get('end_time'),
            description=event.get('description'),
            all_day=bool(event.get('all_day'))
        )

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
