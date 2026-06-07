"""S5 — the 'Date to confirm' section.

When the date-provenance guard strips a guessed date (_date_stripped), the digest
must SHOW the item in a visible undated section, not drop it. This is the
prerequisite that makes re-enabling the guard safe.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender


def _sender():
    s = DigestSender.__new__(DigestSender)
    s.base_url = 'https://dailynest.io'
    s.user_id = 'u-1'
    return s


def test_empty_when_no_stripped_events():
    s = _sender()
    assert s._v2_render_undated_block({'events': []}) == ''
    # a normal dated event is NOT shown here (it goes in the dated sections)
    assert s._v2_render_undated_block(
        {'events': [{'title': 'Field Day', 'date': '2026-06-08'}]}) == ''


def test_renders_stripped_event_with_see_email():
    s = _sender()
    html = s._v2_render_undated_block({'events': [
        {'title': 'Ramapo Country Day Camp', 'date': '', '_date_stripped': True,
         'child': 'Jack', 'source_email_id': 'g1'},
    ]})
    assert 'Date to confirm' in html
    assert 'Ramapo Country Day Camp' in html
    assert 'Jack' in html
    assert 'See email' in html


def test_hidden_or_dismissed_stripped_events_excluded():
    s = _sender()
    data = {'events': [
        {'title': 'Dismissed thing', 'date': '', '_date_stripped': True,
         'dismissed_at': '2026-06-07'},
        {'title': 'Hidden thing', 'date': '', '_date_stripped': True,
         'hidden_at': '2026-06-07'},
    ]}
    assert s._v2_render_undated_block(data) == ''


def test_stripped_event_survives_full_v2_render_no_silent_drop():
    """Integration: a _date_stripped event must reach the 'Date to confirm'
    section through the REAL _generate_html_v2 pipeline (not be filtered out by
    bucketing). This is the no-silent-drop guarantee S5 exists to provide."""
    import tempfile, shutil
    from database import Database
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=d + '/t.db')
        uid = db.create_user('alixgrosbard@gmail.com', 'g-a', 'Alix')
        s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                         database=db, user_id=uid)
        parsed = {
            'events': [
                {'title': 'Ramapo Country Day Camp', 'date': '',
                 '_date_stripped': True, 'child': 'Jack', 'source_email_id': 'g1'},
                {'title': 'Field Day', 'date': '2026-12-30',
                 'child': 'Jack', 'source_email_id': 'g2'},
            ],
            'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
            'coming_up': [], 'class_life': [],
        }
        html = s._generate_html_v2(parsed, email_count=2)
        assert 'Date to confirm' in html              # the section rendered
        assert 'Ramapo Country Day Camp' in html      # the stripped item is VISIBLE
    finally:
        shutil.rmtree(d, ignore_errors=True)
