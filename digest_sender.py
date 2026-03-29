"""
Digest email generator and sender.
Clean, card-based HTML digest email with DailyNest branding.
"""

import hashlib
import uuid
from datetime import datetime
from typing import Dict, List, Any

from database import Database


# Category colors — each distinct, muted enough for pill backgrounds
CATEGORY_COLORS = {
    'MEDICAL':  {'text': '#C0392B', 'bg': '#FDECEA'},
    'SOCIAL':   {'text': '#8E44AD', 'bg': '#F4ECF7'},
    'SCHOOL':   {'text': '#2471A3', 'bg': '#EBF5FB'},
    'ACTIVITY': {'text': '#1E8449', 'bg': '#EAFAF1'},
    'ADMIN':    {'text': '#B7950B', 'bg': '#FEF9E7'},
    'OTHER':    {'text': '#717171', 'bg': '#F2F2F2'},
}

# Brand
CORAL = '#E8726A'
CORAL_LIGHT = '#FFF0EF'

# Rotating motivational closers — keyed by time of day
CLOSERS_MORNING = [
    "Nothing missed. You're doing great.",
    "All caught up. You make it look easy.",
    "That's everything. Go crush the day.",
    "All clear. You're already ahead.",
    "Done before coffee cools. You're a great parent.",
    "Everything's covered. Now go be present.",
    "All sorted. The day is yours.",
    "Zero loose ends. Not on your watch.",
    "Everything handled. Kids are lucky to have you.",
    "Briefing complete. Gold star for you.",
    "You showed up today. That's the whole game.",
    "Checked, sorted, done. You're that parent.",
    "Your family is in good hands. Yours.",
    "Nothing falling through the cracks. As usual.",
    "All set. Go make today count.",
    "Covered on all fronts. Way to go.",
    "Nothing slipped. Nothing will.",
    "Handled with care, like everything you do.",
    "All wrapped up. You're doing better than you think.",
    "You're on top of it. Have a great day.",
]

CLOSERS_EVENING = [
    "Nothing missed. You're doing great.",
    "You're on top of it. Go enjoy your evening.",
    "All caught up. You make it look easy.",
    "Inbox handled. The rest of the night is yours.",
    "That's everything. You're crushing it.",
    "All clear. Go be present.",
    "Done for today. You're a great parent.",
    "Everything's covered. Breathe easy tonight.",
    "Nailed it. Tomorrow can wait.",
    "All sorted. The couch is calling.",
    "Zero loose ends. You've earned the downtime.",
    "Everything handled. Kids are lucky to have you.",
    "That's a wrap. Nicely done.",
    "All good here. Go make some memories.",
    "Nothing falling through the cracks. Not on your watch.",
    "Briefing complete. Gold star for you.",
    "You showed up today. That's the whole game.",
    "All squared away. Pour yourself something nice.",
    "Nothing left to do but relax.",
    "Checked, sorted, done. You're that parent.",
    "Your family is in good hands. Yours.",
    "Everything accounted for. Enjoy the quiet.",
    "No loose threads. Sleep well tonight.",
    "All set. Tomorrow's a fresh start.",
    "You didn't miss a thing. As usual.",
    "The hard part's done. The rest is just living.",
    "Covered on all fronts. Way to go.",
    "Nothing slipped. Nothing will.",
    "Handled with care, like everything you do.",
    "All wrapped up. You're doing better than you think.",
    "End of briefing. Beginning of downtime.",
]


class DigestSender:
    def __init__(self, gmail_client, base_url: str, database: Database, user_id: str = None):
        self.gmail = gmail_client
        self.base_url = base_url.rstrip('/')
        self.db = database
        self.user_id = user_id

    def generate_and_send(self, to_emails, parsed_data: Dict[str, Any],
                          email_count: int) -> bool:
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

        items_count = (
            len(parsed_data.get('events', [])) +
            len(parsed_data.get('action_items', [])) +
            len(parsed_data.get('schedule_changes', [])) +
            len(parsed_data.get('items_to_bring', []))
        )
        self.db.log_digest(email_count, items_count, html_content, user_id=self.user_id)
        return True

    def _generate_subject(self, parsed_data: Dict) -> str:
        today = datetime.now().strftime('%b %-d')
        schedule_changes = len(parsed_data.get('schedule_changes', []))
        high_urgency = sum(
            1 for item in parsed_data.get('action_items', [])
            if item.get('urgency') == 'high'
        )

        if schedule_changes > 0:
            return f"DailyNest | {today} — {schedule_changes} Schedule Change(s)"
        elif high_urgency > 0:
            return f"DailyNest | {today} — {high_urgency} Urgent Action(s)"
        else:
            events = len(parsed_data.get('events', []))
            actions = len(parsed_data.get('action_items', []))
            if events or actions:
                parts = []
                if events:
                    parts.append(f"{events} event{'s' if events != 1 else ''}")
                if actions:
                    parts.append(f"{actions} action{'s' if actions != 1 else ''}")
                return f"DailyNest | {today} — {', '.join(parts)}"
            else:
                return f"DailyNest | {today} — All quiet"

    def _cat(self, category: str) -> Dict[str, str]:
        return CATEGORY_COLORS.get((category or '').upper(), CATEGORY_COLORS['OTHER'])

    def _generate_html(self, parsed_data: Dict, email_count: int) -> str:
        day = datetime.now().day
        if 4 <= day <= 20 or 24 <= day <= 30:
            suffix = "th"
        else:
            suffix = ["st", "nd", "rd"][day % 10 - 1]
        today_pretty = datetime.now().strftime('%A, %B %-d') + suffix

        summary_text = parsed_data.get('summary', 'No updates today.')

        html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {CORAL}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>

<!-- Spacer -->
<tr><td style="height: 24px; font-size: 0; line-height: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 20px 20px;">
    <h1 style="margin: 0; font-size: 26px; font-weight: 700; color: {CORAL}; letter-spacing: -0.5px;">DailyNest</h1>
</td></tr>

<!-- Summary Card -->
<tr><td style="padding: 0 16px 28px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {CORAL}; border-radius: 14px; padding: 22px 24px;">
        <div style="font-size: 16px; font-weight: 600; color: {CORAL}; margin-bottom: 10px;">{today_pretty}</div>
        <div style="font-size: 15px; line-height: 1.6; color: #3A3A3C;">{summary_text}</div>
    </td></tr>
    </table>
</td></tr>
"""

        # Schedule Changes
        schedule_changes = parsed_data.get('schedule_changes', [])
        if schedule_changes:
            html += self._section_header("Schedule Changes")
            html += '<tr><td style="padding: 0 16px 24px 16px;">'
            for i, change in enumerate(schedule_changes):
                child = change.get('child', 'Family')
                date_display = self._format_date(change.get('date', ''))
                detail = f"New time: {change.get('new_time')}" if change.get('new_time') else None
                border_top = '' if i == 0 else f'border-top: 1px solid #F0F0F0;'

                html += f"""
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: {CORAL_LIGHT}; border-radius: {'14px 14px' if i == 0 else '0'} {'0 0' if i < len(schedule_changes) - 1 else '14px 14px' if i > 0 else '14px 14px'}; {'border-radius: 14px;' if len(schedule_changes) == 1 else ''}">
<tr><td style="padding: 16px 20px; {border_top}">
    <div style="font-size: 10px; font-weight: 700; letter-spacing: 0.8px; color: {CORAL}; margin-bottom: 5px;">SCHEDULE CHANGE</div>
    <div style="font-size: 15px; font-weight: 600; color: #1C1C1E; line-height: 1.4;">{change.get('change', 'Schedule change')}</div>
    <div style="font-size: 12px; color: #8E8E93; margin-top: 5px;">{date_display}{f' &middot; {child}' if child else ''}</div>
    {f'<div style="font-size: 12px; color: {CORAL}; font-weight: 500; margin-top: 3px;">{detail}</div>' if detail else ''}
</td></tr>
</table>
"""
            html += '</td></tr>'

        # Upcoming Events — single card, rows with dividers
        events = parsed_data.get('events', [])
        if events:
            html += self._section_header("Upcoming Events")
            html += f'<tr><td style="padding: 0 16px 24px 16px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">'

            for i, event in enumerate(events):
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
                category = event.get('category', 'OTHER')
                cat = self._cat(category)
                date_display = self._format_date(event.get('date', ''))
                location = event.get('location', '')
                divider = f'border-top: 1px solid #F0F0F0;' if i > 0 else ''

                html += f"""
<tr><td style="padding: 16px 20px; {divider}">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
    <tr>
        <td style="vertical-align: top;">
            <div style="margin-bottom: 6px;">
                <span style="display: inline-block; background-color: {cat['bg']}; color: {cat['text']}; font-size: 10px; font-weight: 700; letter-spacing: 0.6px; padding: 3px 8px; border-radius: 4px; text-transform: uppercase;">{category}</span>
            </div>
            <div style="font-size: 15px; font-weight: 600; color: #1C1C1E; line-height: 1.4;">{event.get('title', 'Event')}</div>
            <div style="font-size: 12px; color: #8E8E93; margin-top: 4px;">{date_display}{f' &middot; {location}' if location else ''}</div>
        </td>
        <td width="100" style="vertical-align: middle; text-align: right; padding-left: 12px;">
            <a href="{confirm_url}" style="display: inline-block; background-color: {CORAL_LIGHT}; color: {CORAL}; font-size: 12px; font-weight: 600; padding: 8px 12px; border-radius: 8px; text-decoration: none; white-space: nowrap;">+ Calendar</a>
        </td>
    </tr>
    </table>
</td></tr>
"""

            html += '</table></td></tr>'

        # Key Announcements — single card, rows with dividers
        action_items = parsed_data.get('action_items', [])
        items_to_bring = parsed_data.get('items_to_bring', [])
        announcements = action_items + [
            {
                'task': it.get('item', ''),
                'urgency': 'low',
                'child': it.get('child', ''),
                'deadline': it.get('date_needed'),
                'source_subject': it.get('source_subject', ''),
                '_type': 'bring'
            } for it in items_to_bring
        ]

        if announcements:
            urgency_order = {'high': 0, 'medium': 1, 'low': 2}
            announcements = sorted(announcements, key=lambda x: urgency_order.get(x.get('urgency', 'low'), 2))

            html += self._section_header("Key Announcements")
            html += '<tr><td style="padding: 0 16px 24px 16px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">'

            for i, item in enumerate(announcements):
                urgency = item.get('urgency', 'low')
                is_bring = item.get('_type') == 'bring'
                task = item.get('task', item.get('item', ''))
                child = item.get('child', '')
                deadline_raw = item.get('deadline', '')
                deadline = self._format_date(deadline_raw) if deadline_raw else ''

                if urgency == 'high':
                    accent = CORAL
                    badge = 'URGENT'
                elif urgency == 'medium':
                    accent = '#F5A623'
                    badge = 'ACTION NEEDED'
                else:
                    accent = '#AAAAAA'
                    badge = 'BRING' if is_bring else 'FYI'

                divider = f'border-top: 1px solid #F0F0F0;' if i > 0 else ''

                # Build meta line, avoiding empty middots
                meta_parts = []
                if deadline:
                    meta_parts.append(f"Due {deadline}")
                if child:
                    meta_parts.append(child)
                meta_line = ' &middot; '.join(meta_parts)

                html += f"""
<tr><td style="padding: 16px 20px; border-left: 4px solid {accent}; {divider}">
    <div style="font-size: 10px; font-weight: 700; letter-spacing: 0.6px; color: {accent}; margin-bottom: 3px;">{badge}</div>
    <div style="font-size: 15px; color: #1C1C1E; line-height: 1.4;">{task}</div>
    {f'<div style="font-size: 12px; color: #8E8E93; margin-top: 4px;">{meta_line}</div>' if meta_line else ''}
</td></tr>
"""

            html += '</table></td></tr>'

        # Empty state
        total_items = len(schedule_changes) + len(events) + len(announcements)
        if total_items == 0:
            html += f"""
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="padding: 32px; text-align: center;">
        <div style="font-size: 15px; color: #8E8E93;">No action items or events found today. Enjoy the quiet.</div>
    </td></tr>
    </table>
</td></tr>
"""

        # Footer with rotating motivational closer, time-aware
        now = datetime.now()
        day_of_year = now.timetuple().tm_yday
        closers = CLOSERS_MORNING if now.hour < 17 else CLOSERS_EVENING
        closer = closers[day_of_year % len(closers)]

        html += f"""
<tr><td style="padding: 16px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 20px 20px 8px 20px;">
    <div style="font-size: 15px; color: #3A3A3C; line-height: 1.5;">{closer} &#x1F49B;</div>
</td></tr>

<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 32px 20px;">
    <span style="font-size: 13px; font-weight: 600; color: {CORAL};">DailyNest</span>
    <span style="font-size: 13px; color: #AEAEB2;"> &middot; Your Family Command Center</span>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""

        return html

    def _section_header(self, title: str) -> str:
        return f"""
<tr><td style="padding: 4px 20px 10px 20px;">
    <h2 style="margin: 0; font-size: 18px; font-weight: 700; color: #1C1C1E; letter-spacing: -0.2px;">{title}</h2>
</td></tr>
"""

    def _format_date(self, date_str: str) -> str:
        if not date_str:
            return 'Date TBD'
        try:
            if ' ' in date_str and ':' in date_str:
                dt = datetime.strptime(date_str.strip(), '%Y-%m-%d %H:%M')
                return dt.strftime('%A, %B %-d') + ' \u00b7 ' + dt.strftime('%-I:%M %p')
            dt = datetime.strptime(date_str.strip()[:10], '%Y-%m-%d')
            return dt.strftime('%A, %B %-d')
        except (ValueError, IndexError):
            return date_str

    def _generate_text(self, parsed_data: Dict, email_count: int) -> str:
        today = datetime.now().strftime('%A, %B %d, %Y')
        lines = [
            "DAILYNEST",
            today,
            "",
            parsed_data.get('summary', 'No updates today.'),
            "",
        ]

        if parsed_data.get('schedule_changes'):
            lines.append("SCHEDULE CHANGES:")
            for change in parsed_data['schedule_changes']:
                lines.append(f"  [{change.get('child', '?')}] {change.get('change')}")
                lines.append(f"    Date: {change.get('date', 'TBD')}")
                if change.get('new_time'):
                    lines.append(f"    New Time: {change.get('new_time')}")
            lines.append("")

        if parsed_data.get('events'):
            lines.append("UPCOMING EVENTS:")
            for event in parsed_data['events']:
                lines.append(f"  [{event.get('category', '')}] {event.get('title')}")
                lines.append(f"    Date: {event.get('date', 'TBD')}")
                if event.get('location'):
                    lines.append(f"    Location: {event.get('location')}")
            lines.append("")

        if parsed_data.get('action_items'):
            lines.append("KEY ANNOUNCEMENTS:")
            for item in parsed_data['action_items']:
                urgency = {'high': '[URGENT]', 'medium': '[ACTION]', 'low': ''}.get(item.get('urgency'), '')
                lines.append(f"  {urgency} {item.get('task')}")
                if item.get('deadline'):
                    lines.append(f"    Deadline: {item.get('deadline')}")
            lines.append("")

        if parsed_data.get('items_to_bring'):
            lines.append("THINGS TO BRING:")
            for item in parsed_data['items_to_bring']:
                lines.append(f"  [{item.get('child', '?')}] {item.get('item')}")
                if item.get('date_needed'):
                    lines.append(f"    Needed by: {item.get('date_needed')}")
            lines.append("")

        lines.append("--")
        lines.append("DailyNest")
        return '\n'.join(lines)
