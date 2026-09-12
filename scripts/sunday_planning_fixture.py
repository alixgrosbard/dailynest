"""Render a generic, illustrative Sunday-planning email without sending.

Usage: python3 scripts/sunday_planning_fixture.py /tmp/sunday-planning.html
The fixed fixture contains no customer data and calls no Gmail or model API.
"""
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from digest_sender import DigestSender
from sunday_planning import validate_parsed_notes, validate_parsed_receipts


def _fixture():
    facts = [
        ('School closed', '2026-09-14', 'different',
         'School is closed Monday.', 'School will be closed on Monday'),
        ('Picture day', '2026-09-15', 'ready',
         'Set out the blue uniform.', 'Students should wear the blue uniform'),
        ('Curriculum night', '2026-09-16', 'coordinate',
         'A parent needs to attend.', 'A parent is required to attend'),
        ('Field trip', '2026-09-18', 'easier',
         'Return the form by Thursday.', 'Return the form by Thursday'),
    ]
    events, emails = [], []
    for index, (title, day, category, text, quote) in enumerate(facts, 1):
        subject = f'Illustrative source {index}'
        events.append({
            'title': title, 'date': day, 'child': 'Alex',
            'source_subject': subject, 'source_email_num': index,
            'sunday_planning': {
                'category': category, 'text': text,
                'needed_by': day, 'as_of': '2026-09-13',
                'confidence': 'high',
                'evidence_quote': quote,
            },
        })
        emails.append({
            'gmail_id': f'fixture-{index}', 'subject': subject,
            'received_at': '2026-09-12T16:00:00+00:00',
            'body': f'Illustrative email. {quote}.',
        })
    receipt_subject = 'Illustrative soccer RSVP confirmation'
    emails.append({
        'gmail_id': 'fixture-receipt', 'subject': receipt_subject,
        'received_at': '2026-09-12T16:00:00+00:00',
        'body': "Alex: Riverside soccer RSVP was confirmed.",
    })
    return ({
        '_one_brain_two_layer': True, 'summary': '', 'events': events,
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'already_handled': [{
            'status': 'confirmed',
            'confidence': 'high',
            'identity_quote': 'Alex: Riverside soccer RSVP',
            'evidence_quote': 'Alex: Riverside soccer RSVP was confirmed.',
            'source_subject': receipt_subject,
            'source_email_num': len(emails),
        }],
        '_already_handled_coverage': {
            'status': 'complete', 'reason': 'synthetic_fixture', 'cap': 30},
    }, emails)


def render_fixture(output_path):
    old_week = os.environ.get('SUNDAY_WEEK_VIEW')
    old_planning = os.environ.get('SUNDAY_PLANNING')
    try:
        os.environ['SUNDAY_WEEK_VIEW'] = '1'
        os.environ['SUNDAY_PLANNING'] = '1'
        parsed, emails = _fixture()
        validate_parsed_notes(parsed, emails, '2026-09-13')
        validate_parsed_receipts(
            parsed, emails, '2026-09-13', children=[{'name': 'Alex'}],
            timezone_name='America/New_York')
        sender = DigestSender(
            gmail_client=None, base_url='https://dailynest.io',
            database=None, user_id=None)
        sender._use_v2_layout = True
        sender._oneshot_read_only = True
        sender._render_variant = 'new'
        sender._force_layout_refresh = True
        sender._cached_user_email = 'alixgrosbard@gmail.com'
        sender._v2_local_now_cache = datetime(2026, 9, 13, 7, 0)
        rendered = sender._generate_html_v2(parsed, len(emails))
        body_end = rendered.find('>', rendered.find('<body'))
        banner = (
            '<div style="padding:10px;text-align:center;background:#F8F0E6;'
            'font:700 13px Arial,sans-serif;color:#4A4A52;">'
            'Illustrative local preview. No email was sent.</div>')
        if body_end >= 0:
            rendered = rendered[:body_end + 1] + banner + rendered[body_end + 1:]
        Path(output_path).write_text(rendered)
        return Path(output_path)
    finally:
        if old_week is None:
            os.environ.pop('SUNDAY_WEEK_VIEW', None)
        else:
            os.environ['SUNDAY_WEEK_VIEW'] = old_week
        if old_planning is None:
            os.environ.pop('SUNDAY_PLANNING', None)
        else:
            os.environ['SUNDAY_PLANNING'] = old_planning


if __name__ == '__main__':
    target = Path(sys.argv[1] if len(sys.argv) > 1
                  else '/tmp/sunday-planning.html')
    print(render_fixture(target))
