"""CHECK_UNCERTAIN_CLASS: pin the pickers, not just the predicate.

The flag's promise to a customer is one sentence: a row the second
reader could not place stays in the letter but never LEADS it. The
existing suite only asserted `_subject_demoted` in isolation — deleting
all six of its call sites in `digest_sender.py` left the full suite
byte-identical (verified 2026-08-27). These tests fail if any call site
goes away.

Four surfaces, because the letter has four ways to lead with a row:
the voice subject and the mechanical subject lead, each on the
rendered-tracker path AND the bucket-fallback path, plus the one-thing
opener — which is the single most prominent line in the body.
"""
import datetime as _dt
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'
NOW = _dt.datetime(2026, 8, 26, 7, 0)
TODAY = '2026-08-26'

# The demoted row is the one a picker would otherwise prefer: it is a
# high-urgency to-do due today, and it sorts ahead of the certain row.
DEMOTED_ACTION = {
    'task': 'Volunteer at Field Day', 'deadline': TODAY, 'child': '',
    'urgency': 'high', 'item_type': 'form',
    '_check_uncertain': 'no clear kid connection',
}
CERTAIN_ACTION = {
    'task': 'Sign permission slip', 'deadline': TODAY, 'child': 'Cody',
    'urgency': 'high', 'item_type': 'form',
}
DEMOTED_EVENT = {
    'title': 'Parents Wine Auction', 'date': TODAY, 'child': '',
    'event_type': 'social', '_check_uncertain': 'no clear kid connection',
}
CERTAIN_EVENT = {
    'title': 'Picture day', 'date': TODAY, 'child': 'Cody',
    'event_type': 'school',
}


def _sender(email=FOUNDER):
    s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._v2_local_now_cache = NOW
    s._v2_now_local = lambda: NOW
    s._v2_digest_state = None
    return s


def _texts(candidates):
    return [(c.get('text') or '') for c in candidates]


# ---------------------------------------------------------------------
# The voice subject
# ---------------------------------------------------------------------

def test_voice_candidates_skip_a_demoted_row_on_the_rendered_path():
    s = _sender()
    s._v2_rendered_op_items = [
        ('event', DEMOTED_EVENT), ('event', CERTAIN_EVENT),
        ('action', DEMOTED_ACTION), ('action', CERTAIN_ACTION),
    ]
    s._v2_last_buckets = ([], [], [], [])
    texts = _texts(s._v2_subject_voice_candidates({}))
    assert 'Picture day' in texts
    assert 'Sign permission slip' in texts
    assert 'Parents Wine Auction' not in texts
    assert 'Volunteer at Field Day' not in texts


def test_voice_candidates_skip_a_demoted_row_on_the_bucket_path():
    s = _sender()
    # No prior render: the picker recomputes from the cached buckets.
    s._v2_rendered_op_items = None
    s._v2_last_buckets = (
        [],                                        # schedule changes
        [DEMOTED_ACTION, CERTAIN_ACTION],          # actions
        [DEMOTED_EVENT, CERTAIN_EVENT],            # this week
        [],                                        # coming up
    )
    texts = _texts(s._v2_subject_voice_candidates({}))
    assert 'Picture day' in texts
    assert 'Sign permission slip' in texts
    assert 'Parents Wine Auction' not in texts
    assert 'Volunteer at Field Day' not in texts


# ---------------------------------------------------------------------
# The mechanical subject lead
# ---------------------------------------------------------------------

def test_subject_lead_does_not_lead_with_a_demoted_row_rendered_path():
    s = _sender()
    s._v2_rendered_op_items = [
        ('event', DEMOTED_EVENT), ('event', CERTAIN_EVENT)]
    s._v2_last_buckets = ([], [], [], [])
    subject = s._v2_subject_lead({})
    assert 'Picture day' in subject
    assert 'Wine Auction' not in subject


def test_subject_lead_does_not_lead_with_a_demoted_row_bucket_path():
    s = _sender()
    s._v2_rendered_op_items = None
    s._v2_last_buckets = (
        [], [], [DEMOTED_EVENT, CERTAIN_EVENT], [])
    subject = s._v2_subject_lead({})
    assert 'Picture day' in subject
    assert 'Wine Auction' not in subject


def test_subject_lead_does_not_lead_with_a_demoted_coming_up_row():
    """Coming Up feeds the lead candidates too, and the lead is soonest-
    first, so the bucket path needs its own filter there. Here the
    demoted row is the SOONER of the two."""
    s = _sender()
    s._v2_rendered_op_items = None
    s._v2_last_buckets = (
        [], [], [],
        [dict(DEMOTED_EVENT, date='2026-09-05'),
         dict(CERTAIN_EVENT, date='2026-09-20')])
    subject = s._v2_subject_lead({})
    assert 'Picture day' in subject
    assert 'Wine Auction' not in subject


def test_subject_lead_still_names_a_demoted_rows_certain_sibling_only():
    """A demoted row is the ONLY event: the subject must fall back to the
    empty-day voice rather than name it."""
    s = _sender()
    s._v2_rendered_op_items = None
    s._v2_last_buckets = ([], [], [DEMOTED_EVENT], [])
    assert 'Wine Auction' not in s._v2_subject_lead({})


@pytest.mark.parametrize('rendered', [True, False])
def test_a_demoted_todo_does_not_make_the_subject_claim_a_clear_day(rendered):
    """Demote means "never LEAD", not "pretend it isn't there". The
    to-do still renders under Today, so a subject that says the day is
    clear over it is the Allison 2026-08-25 lie. This picker never names
    a to-do, so the honesty check reads the unfiltered list."""
    s = _sender()
    if rendered:
        s._v2_rendered_op_items = [('action', DEMOTED_ACTION)]
        s._v2_last_buckets = ([], [], [], [])
    else:
        s._v2_rendered_op_items = None
        s._v2_last_buckets = ([], [DEMOTED_ACTION], [], [])
    subject = s._v2_subject_lead({})
    assert "Your day's clear" not in subject
    # And it still does not NAME the demoted row.
    assert 'Field Day' not in subject


# ---------------------------------------------------------------------
# The one-thing opener — the biggest line in the body
# ---------------------------------------------------------------------

@pytest.fixture
def _one_thing_on(monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    monkeypatch.delenv('ONE_THING_ACCOUNTS', raising=False)


def test_one_thing_never_opens_with_a_demoted_row(_one_thing_on):
    """The demoted row is due TODAY and the certain one is not, so an
    unfiltered picker prefers the demoted row outright — no tie-break to
    hide behind."""
    s = _sender()
    s._oneshot_path = True
    later = dict(CERTAIN_ACTION, deadline='2026-08-27')
    html = s._one_thing_narrative_html(
        [DEMOTED_ACTION, later], [], [], [])
    assert 'permission slip' in html
    assert 'Field Day' not in html
    assert 'One thing tomorrow' in html


def test_one_thing_is_silent_when_only_a_demoted_row_is_left(_one_thing_on):
    """Better no opening line than an opening line about a row we could
    not place. The founder is in this flag's allowlist, so she is the
    person who would read it."""
    s = _sender()
    s._oneshot_path = True
    html = s._one_thing_narrative_html([DEMOTED_ACTION], [], [], [])
    assert html == ''


def test_one_thing_still_works_with_no_demote_marker(_one_thing_on):
    """The guard must cost nothing on an ordinary morning."""
    s = _sender()
    s._oneshot_path = True
    html = s._one_thing_narrative_html([dict(CERTAIN_ACTION)], [], [], [])
    assert 'One thing today' in html
    assert 'permission slip' in html


# ---------------------------------------------------------------------
# A demote marks the row the checker named, never a same-title sibling
# ---------------------------------------------------------------------

def test_demote_without_an_index_marks_nothing():
    """`apply_check_actions` falls back to title matching when idx/kind
    are missing. For a demote that means a same-title SIBLING loses its
    billing instead of the row the checker meant."""
    parsed = {'summary': '', 'action_items': [], 'events': [
        {'title': 'Picture day', 'date': '2026-09-09', 'child': 'Jack'},
        {'title': 'Picture day', 'date': '2026-09-10', 'child': 'Lucie'}]}
    applied = oneshot_digest.apply_check_actions(parsed, [{
        'cls': 'uncertain', 'action': 'demote', 'title': 'Picture day',
        'reason': 'cannot place', 'idx': None, 'kind': 'event'}])
    assert applied == {}
    assert not any('_check_uncertain' in e for e in parsed['events'])
    # With the index it marks exactly that row.
    applied = oneshot_digest.apply_check_actions(parsed, [{
        'cls': 'uncertain', 'action': 'demote', 'title': 'Picture day',
        'reason': 'cannot place', 'idx': 1, 'kind': 'event'}])
    assert applied.get('demote') == 1
    assert '_check_uncertain' not in parsed['events'][0]
    assert parsed['events'][1]['_check_uncertain'] == 'cannot place'
