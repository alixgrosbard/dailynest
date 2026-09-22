"""Every one-brain letter fits in Gmail and reads as what matters now.

Founder 2026-09-20, off Meg Vlasto's delivered Sunday letter (60 rows,
107 KB, Gmail clipped it): "trim it and make sure only important items
are in, and set up a way to make sure it stays that way and is true for
all users." See letter_fit.py for the three rules these tests pin.
"""

import os
import re
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_fit  # noqa: E402
import digest_qa_checks  # noqa: E402
import digest_safety_gate  # noqa: E402
from digest_lint import lint_digest_html  # noqa: E402
from digest_qa_checks import (FINAL_BYTE_BUDGET, GMAIL_CLIP_HTML_BYTES,  # noqa: E402
                              HARD_FIT_CEILING)
from digest_sender import DigestSender  # noqa: E402

TODAY = date(2026, 9, 20)
KIDS = ['Eddie', 'Louie', 'Charlie']


def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = 'parent@example.com'
    sender._v2_local_now_cache = datetime(2026, 9, 20, 7, 0)
    return sender


def _event(i, day, layer='worth_knowing', **extra):
    row = {
        'title': f'Westside MMA: Little Champs BBT try-out session {i + 1:03d}',
        'date': day.isoformat(), 'time': '4:30 PM', 'child': KIDS[i % 3],
        'location': 'Westside MMA, 135 W 106th St',
        'description': ('Try-out with Ms. Sherise for the invitation-only '
                        'advanced Little Champs program, bring water.'),
        '_editorial_layer': layer, 'gmail_id': f'1a0a{i:012x}',
        'source_subject': f'Subject {i}', 'event_id': f'e{i}',
    }
    row.update(extra)
    return row


def _action(i, day, **extra):
    row = {
        'task': f'RSVP for Fieldston Middle Open School Night bus option {i + 1:03d}',
        'deadline': day.isoformat() if day else None, 'child': KIDS[i % 3],
        'description': 'Reply to the form in the email so the seat is held.',
        '_editorial_layer': 'worth_knowing', 'gmail_id': f'2b0b{i:012x}',
        'source_subject': f'Task {i}', 'item_id': f'a{i}',
        '_done_url': f'https://dailynest.io/done/a{i}',
    }
    row.update(extra)
    return row


def _meg_shaped_letter():
    """34 events and 26 to-dos over the next 30 days, the shape that clipped."""
    events = [_event(i, TODAY + timedelta(days=(i * 29) // 34),
                     'must_know' if i % 7 == 0 else 'worth_knowing')
              for i in range(34)]
    actions = [_action(i, TODAY + timedelta(days=(i * 20) // 26) if i < 20 else None)
               for i in range(26)]
    return {'_one_brain_two_layer': True, 'events': events,
            'action_items': actions, 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': []}


SNAPSHOT = '<!--dn-briefing-snapshot:' + ('QUJD' * 7000) + '-->'
_PREHEADER = re.compile(
    r'<div style="display:none;max-height:0;overflow:hidden;opacity:0;">'
    r'.*?</div>', re.S)


def _body_only(html):
    """The letter without the hidden inbox-preview line, which quotes the
    first rendered row and would double a count."""
    return _PREHEADER.sub('', html or '')


# ------------------------------------------------------------ rule 1: bytes
def test_mailed_copy_drops_the_invisible_snapshot_and_the_stored_copy_keeps_it(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    stored = '<html><body><p>Hi</p>' + SNAPSHOT + '</body></html>'
    mailed = letter_fit.mailed_html(stored)
    assert 'dn-briefing-snapshot' not in mailed
    assert mailed == '<html><body><p>Hi</p></body></html>'
    assert 'dn-briefing-snapshot' in stored          # caller's copy untouched
    assert letter_fit.mailed_bytes(stored) == len(mailed.encode('utf-8'))


def test_kill_switch_keeps_the_snapshot_in_the_mailed_copy(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_FIT_LETTER', '0')
    stored = '<html><body>' + SNAPSHOT + '</body></html>'
    assert letter_fit.mailed_html(stored) == stored


def test_size_checks_measure_what_gmail_gets_not_what_history_stores(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    visible = '<html><body>' + ('x' * (FINAL_BYTE_BUDGET - 2_000)) + '</body></html>'
    stored = visible.replace('</body>', SNAPSHOT + '</body>')
    assert len(stored.encode('utf-8')) > GMAIL_CLIP_HTML_BYTES
    assert digest_qa_checks.check_clip_size(stored) == []
    assert digest_safety_gate.check_size(stored) == []
    monkeypatch.setenv('ONE_BRAIN_FIT_LETTER', '0')
    assert digest_qa_checks.check_clip_size(stored)
    assert digest_safety_gate.check_size(stored)


def test_live_send_path_strips_the_snapshot_before_the_provider():
    """The strip sits in the recipient envelope, before the body hash, and
    in the parked-letter release. A grep is the cheapest guarantee that
    neither seam quietly loses it."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sender_src = open(os.path.join(root, 'digest_sender.py')).read()
    web_src = open(os.path.join(root, 'web_server.py')).read()
    assert 'html_to_send = _letter_fit.mailed_html(html_to_send)' in sender_src
    assert sender_src.index('html_to_send = _letter_fit.mailed_html(html_to_send)') \
        < sender_src.index("idem_key = 'dn-' + _hashlib.sha256")
    assert 'html_body=_letter_fit.mailed_html(html_to_send)' in web_src


# -------------------------------------------------------- rule 2: the window
def test_near_rows_are_full_and_far_rows_compact_unless_they_need_the_parent():
    near = TODAY + timedelta(days=3)
    far = TODAY + timedelta(days=20)
    level = letter_fit.LEVEL_PRODUCT
    assert letter_fit.render_mode('event', _event(0, near), near, TODAY, level) == 'full'
    assert letter_fit.render_mode('event', _event(0, far), far, TODAY, level) == 'compact'
    # Still needs the parent however far out: must-know, a to-do with a
    # deadline, a school closure, a curated row, an event carrying to-dos.
    assert letter_fit.render_mode('event', _event(0, far, 'must_know'), far, TODAY, level) == 'full'
    assert letter_fit.render_mode('action', _action(0, far), far, TODAY, level) == 'full'
    closure = _event(0, far, title='ECFS: Indigenous Peoples\' Day (school closed)')
    assert letter_fit.render_mode('event', closure, far, TODAY, level) == 'full'
    curated = _event(0, far, source_sender='admin manual add')
    assert letter_fit.render_mode('event', curated, far, TODAY, level) == 'full'
    nested = _event(0, far, _context_actions=[{'task': 'Pay'}])
    assert letter_fit.render_mode('event', nested, far, TODAY, level) == 'full'
    grouped_game = _event(0, far, _context_event_titles=['Bring post-game treats'])
    assert letter_fit.render_mode('event', grouped_game, far, TODAY, level) == 'full'
    # Undated, today and tomorrow are always full.
    assert letter_fit.render_mode('event', _event(0, far), None, TODAY, 2) == 'full'
    assert letter_fit.render_mode('event', _event(0, TODAY), TODAY, TODAY, 2) == 'full'
    assert letter_fit.render_mode(
        'event', _event(0, TODAY + timedelta(days=1)),
        TODAY + timedelta(days=1), TODAY, 2) == 'full'


def test_meg_shaped_letter_fits_under_the_budget_with_every_row_present(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    parsed = _meg_shaped_letter()
    sender = _sender()
    html = sender._generate_html_v2(dict(parsed), 67)
    text = sender._generate_text(dict(parsed), 67)
    body = _body_only(html)
    assert body.count('data-dn-one-brain-row="1"') == 60
    for row in parsed['events']:
        assert body.count(row['title']) == 1
    for row in parsed['action_items']:
        assert body.count(row['task']) == 1
    assert 'Further out' in html
    assert html.count('data-dn-compact="1"') > 0
    assert len(html.encode('utf-8')) <= FINAL_BYTE_BUDGET
    assert lint_digest_html(html, {'oneshot': True}) == []
    assert sender._one_brain_fit_deferred == 0
    assert 'more thing' not in html
    # The text twin agrees on rows and on the far-out framing.
    assert sender._v2_text_item_count == 60
    assert 'FURTHER OUT' in text


def test_kill_switch_renders_the_pre_fit_letter(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_FIT_LETTER', '0')
    html = _sender()._generate_html_v2(_meg_shaped_letter(), 67)
    assert html.count('data-dn-one-brain-row="1"') == 60
    assert 'data-dn-compact' not in html
    assert 'Further out' not in html
    assert '<div class="dn-row-detail">' in html


def test_today_and_tomorrow_rows_keep_their_detail_even_on_a_fat_letter(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    parsed = _meg_shaped_letter()
    parsed['events'][0] = _event(0, TODAY, description='Bring the blue folder today.')
    parsed['events'][1] = _event(1, TODAY + timedelta(days=1),
                                 description='Tomorrow needs the red folder.')
    html = _sender()._generate_html_v2(parsed, 67)
    assert 'Bring the blue folder today.' in html
    assert 'Tomorrow needs the red folder.' in html


# ---------------------------------------------------------- rule 3: ladder
def test_a_whale_defers_the_farthest_obligation_free_rows_and_says_so(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    events = [_event(i, TODAY + timedelta(days=2 + (i * 27) // 200),
                     'must_know' if i < 5 else 'worth_knowing')
              for i in range(200)]
    actions = [_action(i, TODAY + timedelta(days=10 + i % 15)) for i in range(20)]
    parsed = {'_one_brain_two_layer': True, 'events': events,
              'action_items': actions, 'schedule_changes': [],
              'items_to_bring': [], 'coming_up': []}
    sender = _sender()
    html = sender._generate_html_v2(parsed, 200)
    assert len(html.encode('utf-8')) <= HARD_FIT_CEILING
    deferred = sender._one_brain_fit_deferred
    assert deferred > 0
    assert f'{deferred} more things further out.' in html
    assert html.count(f'{deferred} more things further out.') == 1
    rendered = html.count('data-dn-one-brain-row="1"')
    assert rendered + deferred == 220
    # Never deferred: must-know rows and every to-do.
    for i in range(5):
        assert events[i]['title'] in html
    for row in actions:
        assert row['task'] in html
    # Farthest first: the last-dated worth-knowing rows are the ones waiting.
    assert events[-1]['title'] not in html
    assert lint_digest_html(html, {'oneshot': True}) == []


def test_memory_context_keeps_the_further_out_section(monkeypatch):
    sender = _sender()
    far = _event(0, TODAY + timedelta(days=30))
    context = {
        'title': 'School policy',
        'fields': {'description': 'Bring ID'},
        '_fit_mode': 'compact',
    }
    monkeypatch.setattr(
        sender, '_memory_context_rows_for_render',
        lambda _parsed: [('Today', context)])
    parsed = {
        '_one_brain_two_layer': True,
        '_memory_context_rows': [context],
        'events': [far], 'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
    }
    html = sender._generate_html_v2(parsed, 1)
    body = _body_only(html)
    assert body.index('School policy') < body.index(far['title'])
    assert body.count('School policy') == 1
    assert body.count(far['title']) == 1
    assert 'data-dn-context-row="context-0"' in body
    context_start = body.index('data-dn-context-row="context-0"')
    context_end = body.index('</table>', context_start)
    assert 'data-dn-compact="1"' not in body[context_start:context_end]
    assert 'See email' in body and 'Unavailable' in body


def test_deferral_picks_farthest_rows_and_never_an_obligation():
    far_rows = [
        (TODAY + timedelta(days=10), 'event', _event(0, TODAY + timedelta(days=10))),
        (TODAY + timedelta(days=25), 'event', _event(1, TODAY + timedelta(days=25))),
        (TODAY + timedelta(days=30), 'event', _event(2, TODAY + timedelta(days=30), 'must_know')),
        (TODAY + timedelta(days=28), 'action', _action(3, TODAY + timedelta(days=28))),
        (TODAY + timedelta(days=20), 'event', _event(4, TODAY + timedelta(days=20))),
    ]
    assert letter_fit.plan_deferrals(far_rows, 2) == [1, 4]
    assert letter_fit.plan_deferrals(far_rows, 10) == [0, 1, 4]
    assert letter_fit.plan_deferrals(far_rows, 0) == []
    assert letter_fit.deferred_line(1) == (
        '1 more thing further out. They will show up here as they get closer.')
    assert letter_fit.deferred_line(0) == ''


def test_flag_is_registered_as_a_kill_switch():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, 'web_server.py')).read()
    assert "('ONE_BRAIN_FIT_LETTER', 'killsw', None)" in src


def test_a_row_that_changed_since_yesterday_keeps_its_full_row(monkeypatch):
    """A confirmed schedule change is "changed", which the must-know layer
    covers: the row stays full so the notice and the new values show."""
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    from briefing_changes import build_snapshot
    far = TODAY + timedelta(days=15)
    row = _event(0, far, event_id='night', end_time='8:30 PM',
                 description='Bring the folder.')
    old = dict(row, end_time='8:00 PM')
    sender = _sender()
    sender._briefing_changes_baseline = build_snapshot(
        [('event', old)], '2026-09-19T07:00:00-04:00')
    parsed = {'_one_brain_two_layer': True, 'events': [row],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    html = sender._generate_html_v2(parsed, 1)
    assert 'data-dn-compact' not in html
    assert 'Bring the folder.' in html


def test_a_compact_row_still_shows_its_time_range(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    far = TODAY + timedelta(days=15)
    parsed = {'_one_brain_two_layer': True,
              'events': [_event(0, far, time='6:00 PM', end_time='8:30 PM')],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    html = _sender()._generate_html_v2(parsed, 1)
    assert 'data-dn-compact="1"' in html
    assert '6:00 PM to 8:30 PM' in html
