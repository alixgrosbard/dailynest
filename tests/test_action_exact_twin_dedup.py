"""Defect 2 (2026-06-12 spot-check, karina.rousou): exact-duplicate same-day
to-dos x5 — five daily reminder emails each re-stored the same task verbatim
('Bring: Water shoes (if possible)' x5, 'Dress child in bathing suit for
school tomorrow' x5, 'Send a towel with Elias to school' x5).

Root causes found:
  * add_action_item Stage 2 fuzzy dedup requires a DEADLINE — dateless twins
    skipped dedup entirely and inserted x5.
  * Stage 2 also keys on exact item_type — an 'action' twin of a 'bring' row
    inserted as new.
  * the render-level _v2_dedup_actions keys per-kid — when the 5 rows' kid
    attribution drifted ('Elias' on some, 'Family' on others) every copy
    rendered.

Fixes:
  * durable: add_action_item Stage 2b — normalized-EXACT task text + same
    kid + same deadline date (both-empty counts as same) attaches to the
    existing row regardless of source email and item_type. First row wins;
    a prior Dismiss stays honored.
  * render belt: _v2_dedup_actions exact-text pre-pass collapses exact-text
    same-deadline twins when kids match OR one side is generic, keeping the
    specific kid on the survivor. Plus _v2_sublines_html renders exact-twin
    fold sub-lines once.
"""

import datetime
import uuid

import pytest
import pytz

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")


def _add(db, task, deadline=None, child=None, src=None, item_type='action',
         user='u1'):
    return db.add_action_item(str(uuid.uuid4()), task, user, deadline=deadline,
                              child_name=child, source_email_id=src,
                              item_type=item_type)


# ---- durable layer: add_action_item Stage 2b ----------------------------------

class TestDurableExactTwinDedup:
    def test_dateless_exact_twins_across_emails_collapse(self, temp_db):
        # The x5 shape: same text, same kid, NO deadline, 5 source emails.
        ids = [_add(temp_db, 'Bring: Water shoes (if possible)',
                    child='Elias', src=f'em-{i}') for i in range(5)]
        assert len(set(ids)) == 1

    def test_same_deadline_cross_item_type_twins_collapse(self, temp_db):
        a = _add(temp_db, 'Send a towel with Elias to school',
                 deadline='2026-06-12', child='Elias', src='em-1',
                 item_type='action')
        b = _add(temp_db, 'Send a towel with Elias to school',
                 deadline='2026-06-12', child='Elias', src='em-2',
                 item_type='bring')
        assert a == b

    def test_first_row_wins_and_dismiss_stays_honored(self, temp_db):
        a = _add(temp_db, 'Dress child in bathing suit for school tomorrow',
                 deadline='2026-06-12', child='Elias', src='em-1')
        temp_db.dismiss_action_item('u1', a)
        b = _add(temp_db, 'Dress child in bathing suit for school tomorrow',
                 deadline='2026-06-12', child='Elias', src='em-2')
        assert b == a
        assert temp_db.is_action_dismissed(a)

    def test_different_kids_stay_separate(self, temp_db):
        a = _add(temp_db, 'Bring: Water shoes (if possible)', child='Elias',
                 src='em-1')
        b = _add(temp_db, 'Bring: Water shoes (if possible)', child='Maya',
                 src='em-2')
        assert a != b

    def test_different_deadline_dates_stay_separate(self, temp_db):
        # Weekly recurring task ("library book Friday") is NOT reminder spam.
        a = _add(temp_db, 'Return the library book', deadline='2026-06-05',
                 child='Elias', src='em-1')
        b = _add(temp_db, 'Return the library book', deadline='2026-06-12',
                 child='Elias', src='em-2')
        assert a != b

    def test_dated_vs_dateless_stay_separate(self, temp_db):
        # Conservative: an empty deadline does not match a dated twin.
        a = _add(temp_db, 'Bring: Water shoes (if possible)',
                 deadline='2026-06-12', child='Elias', src='em-1')
        b = _add(temp_db, 'Bring: Water shoes (if possible)', child='Elias',
                 src='em-2')
        assert a != b

    def test_different_users_stay_separate(self, temp_db):
        a = _add(temp_db, 'Bring: Water shoes (if possible)', child='Elias',
                 src='em-1', user='u1')
        b = _add(temp_db, 'Bring: Water shoes (if possible)', child='Elias',
                 src='em-1', user='u2')
        assert a != b


# ---- render belt: _v2_dedup_actions exact-text pre-pass ------------------------

def _sender():
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 12, 7, 0))
    return s


class TestRenderExactTwinBelt:
    def test_x5_same_kid_collapse_to_one(self):
        s = _sender()
        rows = [{'task': 'Bring: Water shoes (if possible)', 'child': 'Elias',
                 'deadline': '', '_action_id': f'a{i}'} for i in range(5)]
        assert len(s._v2_dedup_actions(rows)) == 1

    def test_x5_kid_attribution_drift_collapses_to_one(self):
        # The karina shape: same text x5, kid drifted Elias/Family.
        s = _sender()
        kids = ['Family', 'Elias', 'Family', '', 'Elias']
        rows = [{'task': 'Send a towel with Elias to school', 'child': k,
                 'deadline': '2026-06-12', '_action_id': f'a{i}'}
                for i, k in enumerate(kids)]
        out = s._v2_dedup_actions(rows)
        assert len(out) == 1
        # the survivor carries the SPECIFIC kid, not Family
        assert (out[0].get('child') or '') == 'Elias'

    def test_two_specific_kids_same_text_both_kept(self):
        s = _sender()
        rows = [{'task': 'Bring: Water shoes (if possible)', 'child': 'Elias',
                 'deadline': '', '_action_id': 'a1'},
                {'task': 'Bring: Water shoes (if possible)', 'child': 'Maya',
                 'deadline': '', '_action_id': 'a2'}]
        assert len(s._v2_dedup_actions(rows)) == 2

    def test_different_tasks_untouched(self):
        s = _sender()
        rows = [{'task': 'Bring: Water shoes (if possible)', 'child': 'Elias',
                 'deadline': '', '_action_id': 'a1'},
                {'task': 'Send a towel with Elias to school', 'child': 'Elias',
                 'deadline': '', '_action_id': 'a2'}]
        assert len(s._v2_dedup_actions(rows)) == 2


# ---- render belt: fold sub-lines render exact twins once ------------------------

def test_fold_sublines_render_exact_twins_once():
    s = _sender()
    parent = {
        'task': 'Camp prep list', 'child': 'Elias', 'deadline': '2026-06-12',
        '_sublines': [
            {'text': 'Bring: Water shoes (if possible)', 'action': {}},
            {'text': 'Bring: Water shoes (if possible)', 'action': {}},
            {'text': 'Bring: Water shoes (if possible)', 'action': {}},
            {'text': 'Send a towel with Elias to school', 'action': {}},
        ],
    }
    html = s._v2_sublines_html(parent)
    assert html.count('Water shoes') == 1
    assert 'towel' in html
