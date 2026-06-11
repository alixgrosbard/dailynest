"""Defect 4 (2026-06-10 QA spot-check): event rows missing the '+ Calendar' button.

Two June 21 events rendered without the + Calendar affordance while sibling
rows had it. Root cause: _gcal_url raises on a malformed optional field (e.g. a
non-string end_date — AttributeError, which the inner except (ValueError,
IndexError) does not catch), the row renderer's outer try swallows it, cal_url
stays '', and the button silently disappears.

Rule: the gcal URL mostly needs title+date — a bad optional field must degrade
to a minimal title+date link, never drop the affordance. When it genuinely
can't be built, a greppable log line records the drop.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender, _gcal_url


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def test_event_row_with_bad_end_date_still_has_calendar_button():
    """The June 21 sighting shape: optional field garbage, no stored id."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        row = s._v2_render_event_row({
            'title': 'Summer Solstice Festival', 'date': '2026-06-21',
            'child': 'Jack', 'end_date': 123,  # non-string garbage
        })
        assert '+ Calendar' in row, 'a bad optional field must not drop the button'
        assert 'calendar.google.com' in row
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_event_row_with_non_string_description_still_has_calendar_button():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        row = s._v2_render_event_row({
            'title': 'Beach Day', 'date': '2026-06-21', 'child': 'Lucie',
            'description': {'unexpected': 'shape'},
        })
        assert '+ Calendar' in row
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_gcal_url_builder_never_raises_on_garbage_optionals():
    url = _gcal_url(title='Beach Day', start='2026-06-21', end=123,
                    description=['x'], all_day=False)
    assert url.startswith('https://calendar.google.com/calendar/render?')
    assert 'Beach+Day' in url or 'Beach%20Day' in url


def test_event_row_without_id_keeps_inline_calendar_link():
    """No id anywhere + no DB row to look up: the inline cal_url must carry."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        row = s._v2_render_event_row({
            'title': 'Pool Party', 'date': '2026-06-21 15:00', 'child': 'Jack',
        })
        assert '+ Calendar' in row
        assert 'calendar.google.com' in row
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
