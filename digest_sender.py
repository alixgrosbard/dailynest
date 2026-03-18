"""
Digest email generator and sender.
Creates a beautiful HTML digest email with all extracted information.
"""

import hashlib
import uuid
from datetime import datetime
from typing import Dict, List, Any

from database import Database


class DigestSender:
    def __init__(self, gmail_client, base_url: str, database: Database, user_id: str = None):
        """
        Initialize digest sender.

        Args:
            gmail_client: Authenticated GmailClient instance
            base_url: Base URL for the web server (for calendar confirmation links)
            database: Database instance for storing pending events
            user_id: User ID for multi-user mode (optional for legacy single-user)
        """
        self.gmail = gmail_client
        self.base_url = base_url.rstrip('/')
        self.db = database
        self.user_id = user_id

    def generate_and_send(self, to_emails, parsed_data: Dict[str, Any],
                          email_count: int) -> bool:
        """
        Generate and send the digest email.

        Args:
            to_emails: Recipient email address (str) or list of recipient email addresses
            parsed_data: Parsed data from Claude (events, action_items, etc.)
            email_count: Number of emails processed

        Returns:
            True if sent successfully
        """
        # Normalize to list
        if isinstance(to_emails, str):
            to_emails = [to_emails]

        html_content = self._generate_html(parsed_data, email_count)
        text_content = self._generate_text(parsed_data, email_count)

        subject = self._generate_subject(parsed_data)

        for recipient_email in to_emails:
            self.gmail.send_email(
                to=recipient_email,
                subject=subject,
                html_body=html_content,
                text_body=text_content
            )

        # Log the digest with full HTML content
        items_count = (
            len(parsed_data.get('events', [])) +
            len(parsed_data.get('action_items', [])) +
            len(parsed_data.get('schedule_changes', [])) +
            len(parsed_data.get('items_to_bring', []))
        )
        self.db.log_digest(email_count, items_count, html_content)

        return True

    def _generate_subject(self, parsed_data: Dict) -> str:
        """Generate an informative email subject line."""
        today = datetime.now().strftime('%b %d')

        # Count important items
        schedule_changes = len(parsed_data.get('schedule_changes', []))
        high_urgency = sum(
            1 for item in parsed_data.get('action_items', [])
            if item.get('urgency') == 'high'
        )

        if schedule_changes > 0:
            return f"🚨 ParentOS {today}: {schedule_changes} Schedule Change(s)!"
        elif high_urgency > 0:
            return f"⚡ ParentOS {today}: {high_urgency} Urgent Action(s) Needed"
        else:
            events = len(parsed_data.get('events', []))
            actions = len(parsed_data.get('action_items', []))
            if events or actions:
                return f"📋 ParentOS {today}: {events} Event(s), {actions} Action(s)"
            else:
                return f"✅ ParentOS {today}: All Quiet"

    def _generate_html(self, parsed_data: Dict, email_count: int) -> str:
        """Generate the HTML email content."""
        today = datetime.now().strftime('%A, %B %d, %Y')

        # Start building HTML
        html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 600px;
            margin: 0 auto;
            padding: 20px;
            background-color: #f5f5f5;
        }}
        .container {{
            background-color: white;
            border-radius: 12px;
            padding: 24px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }}
        .header {{
            text-align: center;
            border-bottom: 2px solid #e0e0e0;
            padding-bottom: 16px;
            margin-bottom: 24px;
        }}
        .header h1 {{
            margin: 0;
            color: #2c3e50;
            font-size: 24px;
        }}
        .header .date {{
            color: #666;
            font-size: 14px;
            margin-top: 4px;
        }}
        .summary {{
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 16px;
            border-radius: 8px;
            margin-bottom: 24px;
        }}
        .summary h2 {{
            margin: 0 0 8px 0;
            font-size: 16px;
        }}
        .section {{
            margin-bottom: 24px;
        }}
        .section-header {{
            display: flex;
            align-items: center;
            margin-bottom: 12px;
            padding-bottom: 8px;
            border-bottom: 1px solid #e0e0e0;
        }}
        .section-header .icon {{
            font-size: 20px;
            margin-right: 8px;
        }}
        .section-header h2 {{
            margin: 0;
            font-size: 18px;
            color: #2c3e50;
        }}
        .item {{
            background-color: #f8f9fa;
            border-radius: 8px;
            padding: 12px;
            margin-bottom: 8px;
            border-left: 4px solid #667eea;
        }}
        .item.urgent {{
            border-left-color: #e74c3c;
            background-color: #fdf2f2;
        }}
        .item.schedule-change {{
            border-left-color: #f39c12;
            background-color: #fffbf0;
        }}
        .item-title {{
            font-weight: 600;
            color: #2c3e50;
            margin-bottom: 4px;
        }}
        .item-meta {{
            font-size: 13px;
            color: #666;
        }}
        .child-tag {{
            display: inline-block;
            padding: 2px 8px;
            border-radius: 12px;
            font-size: 11px;
            font-weight: 600;
            margin-right: 4px;
        }}
        .child-tag[data-child] {{
            color: white;
        }}
        .calendar-btn {{
            display: inline-block;
            background-color: #4285f4;
            color: white;
            padding: 8px 16px;
            border-radius: 6px;
            text-decoration: none;
            font-size: 13px;
            font-weight: 500;
            margin-top: 8px;
        }}
        .calendar-btn:hover {{
            background-color: #3367d6;
        }}
        .deadline {{
            color: #e74c3c;
            font-weight: 600;
        }}
        .empty-state {{
            text-align: center;
            color: #999;
            padding: 20px;
            font-style: italic;
        }}
        .footer {{
            text-align: center;
            margin-top: 24px;
            padding-top: 16px;
            border-top: 1px solid #e0e0e0;
            font-size: 12px;
            color: #999;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🏠 ParentOS Daily Digest</h1>
            <div class="date">{today}</div>
            <div class="date">{email_count} school email(s) processed</div>
        </div>

        <div class="summary">
            <h2>📝 Quick Summary</h2>
            <p style="margin: 0;">{parsed_data.get('summary', 'No updates today.')}</p>
        </div>
"""

        # Schedule Changes (most important - show first!)
        schedule_changes = parsed_data.get('schedule_changes', [])
        if schedule_changes:
            html += """
        <div class="section">
            <div class="section-header">
                <span class="icon">🚨</span>
                <h2>Schedule Changes</h2>
            </div>
"""
            for change in schedule_changes:
                child_class = self._get_child_class(change.get('child', ''))
                html += f"""
            <div class="item schedule-change">
                <div class="item-title">
                    <span class="child-tag" {child_class}>{change.get('child', 'Unknown')}</span>
                    {change.get('change', 'Schedule change')}
                </div>
                <div class="item-meta">
                    📅 {change.get('date', 'Date TBD')}
                    {f" | ⏰ New time: {change.get('new_time')}" if change.get('new_time') else ""}
                </div>
                <div class="item-meta">From: {change.get('source_subject', 'Email')}</div>
            </div>
"""
            html += "        </div>\n"

        # Action Items
        action_items = parsed_data.get('action_items', [])
        if action_items:
            # Sort by urgency
            urgency_order = {'high': 0, 'medium': 1, 'low': 2}
            action_items = sorted(action_items, key=lambda x: urgency_order.get(x.get('urgency', 'low'), 2))

            html += """
        <div class="section">
            <div class="section-header">
                <span class="icon">✅</span>
                <h2>Action Items</h2>
            </div>
"""
            for item in action_items:
                child_class = self._get_child_class(item.get('child', ''))
                urgent_class = 'urgent' if item.get('urgency') == 'high' else ''
                urgency_emoji = {'high': '🔴', 'medium': '🟡', 'low': '🟢'}.get(item.get('urgency', 'low'), '⚪')

                html += f"""
            <div class="item {urgent_class}">
                <div class="item-title">
                    {urgency_emoji}
                    <span class="child-tag" {child_class}>{item.get('child', 'Unknown')}</span>
                    {item.get('task', 'Action needed')}
                </div>
                <div class="item-meta">
                    {f'<span class="deadline">⏰ Deadline: {item.get("deadline")}</span>' if item.get('deadline') else 'No deadline specified'}
                </div>
                <div class="item-meta">From: {item.get('source_subject', 'Email')}</div>
            </div>
"""
            html += "        </div>\n"

        # Upcoming Events
        events = parsed_data.get('events', [])
        if events:
            html += """
        <div class="section">
            <div class="section-header">
                <span class="icon">📅</span>
                <h2>Upcoming Events</h2>
            </div>
"""
            for event in events:
                child_class = self._get_child_class(event.get('child', ''))

                # Create a pending event in the database and get confirmation link
                event_id = str(uuid.uuid4())
                self.db.add_pending_event(
                    event_id=event_id,
                    title=event.get('title', 'Event'),
                    start_time=event.get('date', ''),
                    end_time=event.get('end_date'),
                    description=event.get('description', ''),
                    all_day=event.get('all_day', True),
                    child_name=event.get('child'),
                    source_email_id=event.get('source_subject', ''),
                    user_id=self.user_id
                )
                confirm_url = f"{self.base_url}/confirm/{event_id}"

                html += f"""
            <div class="item">
                <div class="item-title">
                    <span class="child-tag" {child_class}>{event.get('child', 'Unknown')}</span>
                    {event.get('title', 'Event')}
                </div>
                <div class="item-meta">
                    📅 {event.get('date', 'Date TBD')}
                    {f" | 📍 {event.get('location')}" if event.get('location') else ""}
                </div>
                {f'<div class="item-meta">{event.get("description")}</div>' if event.get('description') else ''}
                <a href="{confirm_url}" class="calendar-btn">➕ Add to Calendar</a>
            </div>
"""
            html += "        </div>\n"

        # Items to Bring
        items_to_bring = parsed_data.get('items_to_bring', [])
        if items_to_bring:
            html += """
        <div class="section">
            <div class="section-header">
                <span class="icon">🎒</span>
                <h2>Things to Bring/Buy</h2>
            </div>
"""
            for item in items_to_bring:
                child_class = self._get_child_class(item.get('child', ''))
                html += f"""
            <div class="item">
                <div class="item-title">
                    <span class="child-tag" {child_class}>{item.get('child', 'Unknown')}</span>
                    {item.get('item', 'Item needed')}
                </div>
                <div class="item-meta">
                    {f"📅 Needed by: {item.get('date_needed')}" if item.get('date_needed') else ""}
                    {f" | 📝 {item.get('notes')}" if item.get('notes') else ""}
                </div>
            </div>
"""
            html += "        </div>\n"

        # Empty state if nothing found
        total_items = len(schedule_changes) + len(action_items) + len(events) + len(items_to_bring)
        if total_items == 0:
            html += """
        <div class="empty-state">
            <p>🎉 No action items or events found today!</p>
            <p>Enjoy the quiet moment.</p>
        </div>
"""

        # Footer
        html += """
        <div class="footer">
            <p>ParentOS - Your Family Command Center</p>
            <p>Click "Add to Calendar" buttons to add events (you'll confirm before they're added)</p>
        </div>
    </div>
</body>
</html>
"""
        return html

    def _generate_text(self, parsed_data: Dict, email_count: int) -> str:
        """Generate plain text version of the digest."""
        today = datetime.now().strftime('%A, %B %d, %Y')
        lines = [
            "=" * 50,
            "PARENTOS DAILY DIGEST",
            today,
            f"{email_count} school email(s) processed",
            "=" * 50,
            "",
            "QUICK SUMMARY:",
            parsed_data.get('summary', 'No updates today.'),
            "",
        ]

        # Schedule Changes
        if parsed_data.get('schedule_changes'):
            lines.append("🚨 SCHEDULE CHANGES:")
            lines.append("-" * 30)
            for change in parsed_data['schedule_changes']:
                lines.append(f"  [{change.get('child', '?')}] {change.get('change')}")
                lines.append(f"    Date: {change.get('date', 'TBD')}")
                if change.get('new_time'):
                    lines.append(f"    New Time: {change.get('new_time')}")
            lines.append("")

        # Action Items
        if parsed_data.get('action_items'):
            lines.append("✅ ACTION ITEMS:")
            lines.append("-" * 30)
            for item in parsed_data['action_items']:
                urgency = {'high': '🔴', 'medium': '🟡', 'low': '🟢'}.get(item.get('urgency'), '⚪')
                lines.append(f"  {urgency} [{item.get('child', '?')}] {item.get('task')}")
                if item.get('deadline'):
                    lines.append(f"    Deadline: {item.get('deadline')}")
            lines.append("")

        # Events
        if parsed_data.get('events'):
            lines.append("📅 UPCOMING EVENTS:")
            lines.append("-" * 30)
            for event in parsed_data['events']:
                lines.append(f"  [{event.get('child', '?')}] {event.get('title')}")
                lines.append(f"    Date: {event.get('date', 'TBD')}")
                if event.get('location'):
                    lines.append(f"    Location: {event.get('location')}")
            lines.append("")

        # Items to Bring
        if parsed_data.get('items_to_bring'):
            lines.append("🎒 THINGS TO BRING/BUY:")
            lines.append("-" * 30)
            for item in parsed_data['items_to_bring']:
                lines.append(f"  [{item.get('child', '?')}] {item.get('item')}")
                if item.get('date_needed'):
                    lines.append(f"    Needed by: {item.get('date_needed')}")
            lines.append("")

        lines.append("=" * 50)
        lines.append("ParentOS - Your Family Command Center")

        return '\n'.join(lines)

    def _get_child_class(self, child_name: str) -> str:
        """Get inline style for child tag coloring based on name hash."""
        if not child_name:
            return ''
        # Generate a consistent color from the child name
        name_hash = hashlib.md5(child_name.lower().encode()).hexdigest()
        hue = int(name_hash[:3], 16) % 360
        return f'style="background-color: hsl({hue}, 60%, 45%); color: white;"'
