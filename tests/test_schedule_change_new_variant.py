"""CHANGE 3 (renderer consolidation): the schedule-change row must join the
action + event rows in the new-variant decluttered treatment. Under
_render_variant == 'new' the "Who's got it?" assignment block and Edit are CUT
from the schedule-change row, leaving only the functional affordances
(+ Calendar / Hide / See email) — mirroring the event row exactly. Under
'old'/'prod' the row is BYTE-IDENTICAL to before (the rollback path).

The prod byte-identity assertions here are the load-bearing ones: they prove the
new-variant branch never leaks into the shipping render.
"""
import datetime

import pytz

from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')


class _StubDB:
    """Minimal DB stand-in that satisfies the schedule-change affordance gates:
    the row needs user_id + db truthy for Dismiss/Edit/assignment to render, an
    (unassigned) get_item_assignment for the 'Who's got it?' link, and a user
    row for _compute_fix_it_enabled."""

    def get_user(self, *a, **k):
        return {'email': 'someone@example.com'}

    def get_pending_event(self, item_id):
        if item_id == 'ev-sc-1':
            return {'id': item_id, 'user_id': 'u-test',
                    'source_email_id': 'g-sc-1'}
        return None

    def get_item_assignment(self, *a, **k):
        return None  # unassigned -> prod emits the "Who's got it?" link

    def find_pending_event_id(self, *a, **k):
        return None  # event_id is supplied on the sc dict directly

    def get_digest_parents(self, *a, **k):
        return []

    def get_user_children(self, *a, **k):
        return []


def _sender(variant, now=datetime.datetime(2026, 6, 28, 9, 0)):
    s = DigestSender(None, 'https://dailynest.io', _StubDB(), user_id='u-test')
    s._render_variant = variant
    s._v2_local_now_cache = NY.localize(now)
    return s


def _sc(event_id='ev-sc-1'):
    # A near-term dated change (within 2 days of the 2026-06-28 harness clock) so
    # it survives the box's near-term gate, carrying an event_id so the prod path
    # emits the full affordance cluster (Who's got it? / Edit / Dismiss).
    return [{'change': 'Dismissal moved to 1pm', 'date': '2026-06-29',
             'child': 'Lucie', 'event_id': event_id,
             'gmail_id': 'g-sc-1', 'new_time': '1pm'}]


# ===========================================================================
# PROD / OLD — the assignment block + Edit STILL render (rollback path intact)
# ===========================================================================

def test_prod_schedule_change_row_keeps_whos_got_it_and_edit():
    html = _sender('prod')._v2_render_schedule_changes_block(_sc())
    assert "Who's got it?" in html
    assert '>Edit</a>' in html
    assert 'Dismiss' in html


def test_old_schedule_change_row_byte_identical_to_prod():
    # 'old' and 'prod' both stay out of the new-variant branch, so the two
    # render identically — the rollback path.
    old = _sender('old')._v2_render_schedule_changes_block(_sc())
    prod = _sender('prod')._v2_render_schedule_changes_block(_sc())
    assert old == prod


def test_old_schedule_change_row_stable_across_repeat_render():
    a = _sender('old')._v2_render_schedule_changes_block(_sc())
    b = _sender('old')._v2_render_schedule_changes_block(_sc())
    assert a == b


# ===========================================================================
# NEW VARIANT — assignment block + Edit are CUT; functional affordances kept
# ===========================================================================

def test_new_schedule_change_row_drops_whos_got_it_and_edit():
    html = _sender('new')._v2_render_schedule_changes_block(_sc())
    assert "Who's got it?" not in html
    assert '>Edit</a>' not in html


def test_new_schedule_change_row_relabels_dismiss_as_hide():
    html = _sender('new')._v2_render_schedule_changes_block(_sc())
    # Mirrors the event/action rows: Dismiss becomes "Hide" via the mute link.
    assert '>Hide</a>' in html
    assert '>Dismiss</a>' not in html


def test_new_schedule_change_row_keeps_calendar_and_see_email():
    html = _sender('new')._v2_render_schedule_changes_block(_sc())
    assert '+ Calendar' in html
    assert '>See email</a>' in html


def test_new_schedule_change_row_uses_event_row_affordance_table():
    # The new-variant affordance set is rendered in the same two-cell table the
    # event row uses (Calendar left / mute links right), not the prod
    # margin-top:8px;line-height:1.6 div.
    html = _sender('new')._v2_render_schedule_changes_block(_sc())
    assert 'width:100%;border-collapse:collapse;' in html
    assert 'text-align:right;white-space:nowrap;' in html
    # The + Calendar link carries the new-variant 14px/700 blue treatment the
    # event + action rows use (not the prod 11px/700).
    assert 'font-size:14px;font-weight:700;color:#4A7AE5;' in html
    # The mute links carry the shared new-variant quiet-link treatment.
    assert 'font-size:11px;font-weight:600;color:#8a8a94;' in html


def test_new_schedule_change_still_renders_the_change_text():
    html = _sender('new')._v2_render_schedule_changes_block(_sc())
    assert 'Dismissal moved to 1pm' in html


def test_schedule_change_does_not_sign_an_unsaved_source_identity():
    html = _sender('new')._v2_render_schedule_changes_block(_sc('not-saved'))
    assert '>See email</a>' not in html
    assert '/email/' not in html


def test_schedule_change_does_not_sign_a_conflicting_saved_source():
    rows = _sc()
    rows[0]['gmail_id'] = 'unrelated-email'
    rows[0]['source_subject'] = 'Dismissal moved to 1pm'
    html = _sender('new')._v2_render_schedule_changes_block(rows)
    assert '>See email</a>' not in html
    assert '/email/' not in html
    assert 'mail.google.com' not in html
