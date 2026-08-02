"""An items_to_bring entry with no date_needed must still render.

THE SHAPE. digest_sender._v2_bucket_items maps items_to_bring into the action
list ("Bring: a water bottle") and sets `deadline = date_needed or ''`.
items_to_bring carries no parent_actionable — the column is an action_items
concept and the parser never tags a bring-item. A DATED bring-item rendered fine
(dated actions never consult the column). An UNDATED one became an undated action
with no tag, and todo_promotion.on_your_list_member requires
parent_actionable == '1', so it rendered NOWHERE: not hidden, not in the
recoverable Hidden footer, not in any count.

RELATION TO tests/test_deadline_strip_invariant.py. Same asymmetry, opposite
producer. That file guards rows that BECOME undated by a STRIP; this one is a row
MINTED undated. The repo scan there cannot see this — it looks for deadline
nulls, and nothing is nulled here. That gap is the reason this file exists as a
targeted regression test rather than another scan rule.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender
from todo_promotion import on_your_list_member


def _sender(tmp_path, email='alixgrosbard@gmail.com'):
    from database import Database
    db = Database(db_path=str(tmp_path / 't.db'))
    uid = db.create_user(email, 'g-' + email, 'Test')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._cached_user_email = email
    return s


def _parsed(bring):
    return {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': list(bring), 'coming_up': [], 'class_life': []}


WATER = {'item': 'a water bottle', 'child': 'Jack'}


def test_undated_bring_item_renders_in_the_digest(tmp_path, monkeypatch):
    """The anchor. Before the fix this string was absent from the whole email."""
    monkeypatch.delenv('TODO_SURFACE', raising=False)
    monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
    html = _sender(tmp_path)._generate_html_v2(_parsed([WATER]), email_count=1)
    assert 'water bottle' in html


def test_the_mapping_tags_the_row_parent_actionable(tmp_path):
    """Asserted at the producer, so a render-layer change can't mask a
    regression here."""
    s = _sender(tmp_path)
    buckets = s._v2_bucket_items(_parsed([WATER]))
    rows = [r for r in _all_actions(buckets) if 'water bottle' in (r.get('task') or '')]
    assert rows, 'the bring-item did not survive bucketing at all'
    assert str(rows[0].get('parent_actionable')) == '1'
    assert on_your_list_member(rows[0]) is True


def _all_actions(buckets):
    """_v2_bucket_items returns a tuple of lists; collect every action-shaped
    row out of it without depending on which slot it landed in."""
    out = []
    for v in (buckets or ()):
        if isinstance(v, list):
            out.extend(x for x in v if isinstance(x, dict) and 'task' in x)
    return out


def test_dated_bring_item_is_unchanged(tmp_path, monkeypatch):
    """The fix must not move the dated path, which already worked."""
    import datetime
    monkeypatch.delenv('TODO_SURFACE', raising=False)
    soon = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
    html = _sender(tmp_path)._generate_html_v2(
        _parsed([dict(WATER, date_needed=soon)]), email_count=1)
    assert 'water bottle' in html


def test_a_bring_item_is_never_a_silent_delete_for_either_date_state(
        tmp_path, monkeypatch):
    """Both states render. That is the whole contract — a parent asked to bring
    something is never dropped for lacking a date."""
    import datetime
    monkeypatch.delenv('TODO_SURFACE', raising=False)
    soon = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
    s = _sender(tmp_path)
    for bring in ([WATER], [dict(WATER, date_needed=soon)],
                  [dict(WATER, date_needed='')],
                  [dict(WATER, date_needed=None)]):
        html = s._generate_html_v2(_parsed(bring), email_count=1)
        assert 'water bottle' in html, f'lost for {bring!r}'
