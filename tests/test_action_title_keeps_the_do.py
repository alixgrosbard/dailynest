"""To-do titles keep the words that tell the parent what to do.

Graded from the Resend HTML Gmail showed on 2026-08-30 (not the
plain-text dump of the same send):

  Allison Grant 937e9143 — her only row stopped at "your child is"
    with no dots. The store had "scheduled to attend".
  Jonathan Morrow ba1f54c4 — cut before "gyms, tryouts, practices,
    or games". Plain text had the full sentence; HTML threw it away.
  Heather Carraway a0d415fb — cut before the payment method and
    "not an official member until all are done".

The 90-char 2.0 shorten and the 120-char renderer cap were over-firing.
The model had already written the rest.
"""
import datetime
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender, resolve_render_variant
import oneshot_digest


# Exact titles from the 2026-08-30 sends (store / plain-text full wording).
ALLISON_FULL = (
    'Complete and submit a signed permission slip before each field trip '
    'your child is scheduled to attend'
)
ALLISON_HTML_CUT = (
    'Complete and submit a signed permission slip before each field trip '
    'your child is'
)
JONATHAN_FULL = (
    'Submit KHSAA sports physical to Gray Middle School (front office or '
    'classroom 109) before participating in any open gyms, tryouts, '
    'practices, or games'
)
HEATHER_FULL = (
    'Complete C.A.T.S. registration Google Form, agree to Policies & '
    'Procedures, pay $175 dues (Zelle or check; email the board to pay '
    'by check), and order apparel, not an official member until all '
    'are done'
)


def _sender_for(email='probe@example.com'):
    from database import Database
    tmp = tempfile.mkdtemp()
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(email, 'g-todo-1', 'Probe Parent')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._render_variant = resolve_render_variant(email, None)
    s._tmp = tmp
    return s


def _render_action(title, email='probe@example.com'):
    s = _sender_for(email)
    try:
        day = (datetime.date.today() + datetime.timedelta(days=8)).isoformat()
        parsed = {
            'events': [], 'coming_up': [], 'action_items': [{
                'task': title, 'deadline': f'{day} 23:59',
                'urgency': 'medium', 'child': 'Lucie',
                'gmail_id': 'todo-src-1', 'source_email_id': 'todo-src-1',
                'source_subject': 'School forms',
                'source_sender': 'School <office@example.org>',
            }],
            'items_to_bring': [], 'schedule_changes': [],
        }
        out = s.generate_and_send([email], parsed, 1, dry_run=True) or {}
        return out.get('html') or ''
    finally:
        shutil.rmtree(s._tmp, ignore_errors=True)


def test_allison_full_title_is_under_the_old_90_and_over_the_old_cut():
    assert len(ALLISON_FULL) > oneshot_digest.ONESHOT_TITLE_CHARS
    assert len(ALLISON_HTML_CUT) <= oneshot_digest.ONESHOT_TITLE_CHARS
    # The old helper is what amputated her letter.
    assert oneshot_digest._shorten_oneshot_line(ALLISON_FULL) == ALLISON_HTML_CUT


def test_todo_title_for_letter_keeps_allison_scheduled_to_attend():
    assert oneshot_digest._todo_title_for_letter(ALLISON_FULL) == ALLISON_FULL


def test_normalize_parsed_keeps_allison_todo_whole():
    out = oneshot_digest._normalize_parsed({
        'events': [],
        'action_items': [{'task': ALLISON_FULL, 'child': 'Family'}],
    }, [{'name': 'Lucie'}])
    assert out['action_items'][0]['task'] == ALLISON_FULL


def test_conserve_keeps_allison_undated_todo_whole():
    parsed = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[{
            'task': ALLISON_FULL, 'deadline': None, 'child_name': 'Family',
        }],
        open_events=[], as_of='2026-08-30')
    tasks = [a.get('task') for a in parsed['action_items']]
    assert ALLISON_FULL in tasks
    assert ALLISON_HTML_CUT not in tasks


def test_renderer_keeps_jonathan_and_heather_whole():
    s = DigestSender.__new__(DigestSender)
    s._is_new_variant = lambda: True
    assert s._v2_new_title_cap(JONATHAN_FULL) == JONATHAN_FULL
    assert s._v2_new_title_cap(HEATHER_FULL) == HEATHER_FULL
    assert s._v2_new_title_cap(ALLISON_FULL) == ALLISON_FULL


def test_rendered_html_keeps_the_do_half():
    allison_html = _render_action(ALLISON_FULL)
    assert 'scheduled to attend' in allison_html
    assert 'your child is</div>' not in allison_html

    jonathan_html = _render_action(JONATHAN_FULL)
    assert 'gyms, tryouts, practices, or games' in jonathan_html
    assert 'any open...' not in jonathan_html

    heather_html = _render_action(HEATHER_FULL)
    assert 'Zelle or check' in heather_html
    assert 'not an official member until all are done' in heather_html
    assert 'pay dues...' not in heather_html


def test_action_runaway_matches_renderer_cap():
    assert (oneshot_digest.ONESHOT_ACTION_TITLE_RUNAWAY
            == DigestSender._NEW_TITLE_SOFT_CAP)


def test_true_runaway_still_shows_ellipsis():
    s = DigestSender.__new__(DigestSender)
    s._is_new_variant = lambda: True
    blob = 'Submit the form ' + ('and attach another required page ' * 20)
    assert len(blob) > DigestSender._NEW_TITLE_SOFT_CAP
    out = s._v2_new_title_cap(blob)
    assert out.endswith('...')
    assert out != blob
    letter = oneshot_digest._todo_title_for_letter(blob)
    assert letter.endswith('...')
    assert letter != blob
