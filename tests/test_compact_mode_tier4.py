"""Tier 4 of the never-clip ladder: emergency COMPACT re-render (2026-06-12).

Three customer digests were HELD (gmail_clip) because their TODAY+TOMORROW
content ALONE exceeded the 95KB budget — tiers 1-3 correctly refuse to trim
near-term rows, so the ladder ran out of moves and the safety gate held the
sends. Founder order: FIXED AND SENT.

Tier 4 re-renders the whole digest ONCE in compact mode instead of shipping
oversized: every row keeps its date eyebrow + title + kid pill + the standard
affordance row; the why-subtitle/description lines are dropped and fold
sub-lines are capped at the FIRST one with a "+N more details · See email"
suffix. NOTHING is removed — every item that rendered as a row still renders
as a row. If even compact mode exceeds the budget, the digest ships oversized
with a loud log (unchanged last resort).
"""
import os
import random
import shutil
import sys
import tempfile
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_sender import DigestSender


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    return s


def _pin_monday_morning(s):
    """Pin the render clock to a Monday 7am so today/tomorrow rows are all
    forward-looking (no evening past-time filtering)."""
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0)
    return s._v2_local_now_cache


def _fat_word(rng, n=9):
    return ''.join(rng.choice('bcdfghjklmnpqrstvwz') for _ in range(n))


def _hold_shaped_parsed(s, n_today=11, n_tomorrow=11, sublines_per_row=10):
    """The 2026-06-12 held-digest shape: ~150KB of NEAR-TERM rows
    (today + tomorrow only — tiers 1-3 are not allowed to touch any of
    them) whose bulk is long descriptions + fold sub-line stacks (the
    camp-guide fold pattern). 22 rows renders ~148KB un-enforced, matching
    the held francesmfontaine digest (145,376B). Events carry ids so
    + Calendar is the short tracked link, matching real stored rows."""
    rng = random.Random(5)
    today = s._v2_now_local()

    def d(n):
        return (today + timedelta(days=n)).strftime('%Y-%m-%d')

    events, titles = [], []
    i = 0
    for day, count in ((0, n_today), (1, n_tomorrow)):
        for _ in range(count):
            i += 1
            title = (f'{_fat_word(rng, 7).capitalize()} '
                     f'{_fat_word(rng, 6).capitalize()} Workshop {i}')
            desc = ' '.join(_fat_word(rng) for _ in range(60)) + '.'
            sublines = [
                f'{_fat_word(rng, 6).capitalize()} '
                + ' '.join(_fat_word(rng) for _ in range(14))
                for _ in range(sublines_per_row)
            ]
            events.append({'title': title, 'date': d(day), 'child': 'Jack',
                           'id': f'ev-{i}', 'gmail_id': f'gm-{i}',
                           'description': desc, '_sublines': sublines})
            titles.append(title)
    parsed = {'summary': '', 'events': events, 'action_items': [],
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
    return parsed, titles


def _row_title_set(html):
    """Normalized row-title set, extracted the same way the safety gate
    reads the render (kid pills stripped, lowercase alphanumerics)."""
    out = set()
    for m in gate._ROW_TITLE_RE.finditer(gate._strip_invisible(html)):
        norm = gate._normalize_title(m.group(1))
        if norm:
            out.add(norm)
    return out


def test_hold_shaped_precondition_oversized_without_enforcement(tmp, monkeypatch):
    """Sanity: the fixture genuinely renders far past the budget when neither
    the final byte budget NOR tier 5 hard-fit can fire (budget raised out of
    reach + hard-fit stubbed to a no-op). Tier 5 fires on its own
    HARD_FIT_CEILING independent of FINAL_BYTE_BUDGET, so it must be disabled
    too for this precondition to measure the raw fixture size."""
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    monkeypatch.setattr(DigestSender, 'FINAL_BYTE_BUDGET', 10_000_000)
    monkeypatch.setattr(DigestSender, '_v2_hard_fit_rerender_if_needed',
                        lambda self, html, parsed, ec: html)
    parsed, _titles = _hold_shaped_parsed(s)
    html = s._generate_html_v2(parsed, email_count=22)
    assert len(html.encode('utf-8')) > 130000, (
        'fixture too small to reproduce the held-digest shape — fatten it')


def test_tier4_compact_rerender_rescues_hold_shape(tmp, capsys):
    """The held shape (today+tomorrow alone over budget) must now land under
    100KB via the compact re-render — with every row still present."""
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    parsed, titles = _hold_shaped_parsed(s)
    html = s._generate_html_v2(parsed, email_count=22)
    size = len(html.encode('utf-8'))
    assert size < 100000, (
        f'final rendered email is {size} bytes — tier 4 compact mode did '
        f'not rescue the today+tomorrow whale')
    # NOTHING removed: every fixture title still renders.
    for t in titles:
        assert t in html, f'row {t!r} vanished in compact mode'
    # The gate's gmail_clip check passes on the result.
    assert not [f for f in gate.check_size(html)
                if f.severity == 'catastrophic'], (
        'compact render must clear the gmail_clip catastrophic check')
    # Loud, greppable log with before/after bytes.
    out = capsys.readouterr().out
    assert '[v2 compact-mode]' in out
    assert 'before=' in out and 'after=' in out


def test_tier4_row_title_set_identical_before_and_after_compact(tmp, monkeypatch):
    """The compact re-render is densification, never removal: the set of
    rendered row titles before == after compact."""
    s_before = _sender_with_db(tmp)
    _pin_monday_morning(s_before)
    parsed_b, _ = _hold_shaped_parsed(s_before)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(DigestSender, 'FINAL_BYTE_BUDGET', 10_000_000)
        html_before = s_before._generate_html_v2(parsed_b, email_count=22)

    d2 = tempfile.mkdtemp()
    try:
        s_after = _sender_with_db(d2)
        _pin_monday_morning(s_after)
        parsed_a, _ = _hold_shaped_parsed(s_after)
        html_after = s_after._generate_html_v2(parsed_a, email_count=22)
        before, after = _row_title_set(html_before), _row_title_set(html_after)
        assert before, 'baseline render produced no rows — fixture broken'
        assert before == after, (
            f'compact re-render changed the row set: '
            f'missing={sorted(before - after)[:5]} '
            f'added={sorted(after - before)[:5]}')
    finally:
        shutil.rmtree(d2, ignore_errors=True)


def test_tier4_compact_rows_keep_affordances_and_cap_sublines(tmp):
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    # Recalibrated 2026-08-06 for the corrected (lower) FINAL_BYTE_BUDGET /
    # HARD_FIT_CEILING: the default 11+11-row fixture now overshoots even
    # the compact re-render past HARD_FIT_CEILING and falls through to tier
    # 5 (hard-fit), which strips the affordances this test is checking for.
    # Fewer near-term rows keeps this test isolated to tier 4 (compact-only,
    # affordances intact) — tier 5's own affordance-stripping is covered by
    # test_hard_fit_tier5.py.
    parsed, titles = _hold_shaped_parsed(s, n_today=7, n_tomorrow=7)
    html = s._generate_html_v2(parsed, email_count=22)
    n = len(titles)
    # The standard affordance row survives on every compact row.
    assert html.count('+ Calendar') >= n
    assert html.count('>Dismiss<') >= n
    assert html.count('See email') >= n
    # Fold sub-lines cap at the FIRST one with the "+N more details" suffix
    # (10 sub-lines per row -> 9 dropped).
    assert '+9 more details' in html
    assert 'more details &middot; See email' in html


def test_normal_digest_unaffected_compact_flag_never_set(tmp, capsys):
    """Pin: a normal-size digest never enters compact mode — full sub-line
    stacks and why/description lines render exactly as before."""
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    today = s._v2_now_local()
    near = (today + timedelta(days=1)).strftime('%Y-%m-%d')
    sublines = ['Bring a water bottle and sunscreen for the afternoon block',
                'Bus leaves from the 96th St entrance at 8:05 am sharp',
                'Pack a change of clothes for water play on the back field']
    parsed = {'summary': '', 'events': [
        {'title': 'Field Day Finale', 'date': near, 'child': 'Jack',
         'id': 'ev-1', 'gmail_id': 'gm-1',
         'description': 'The whole grade gathers on the great lawn for relay '
                        'races and the annual tug of war against the teachers.',
         '_sublines': sublines}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': []}
    html = s._generate_html_v2(parsed, email_count=1)
    assert getattr(s, '_v2_compact_mode', False) is False
    out = capsys.readouterr().out
    assert '[v2 compact-mode]' not in out
    for sl in sublines:
        assert sl in html, 'normal digests keep every fold sub-line'
    assert 'more details' not in html
    # why/description line still renders
    assert 'tug of war against the teachers' in html


def test_even_compact_over_budget_is_handed_to_tier5(tmp, capsys, monkeypatch):
    """Tier 4 in ISOLATION (tier 5 stubbed to a no-op): when even the compact
    render exceeds the budget (the bulk is untrimmable near-term titles +
    inline links), compact alone still ships oversized with a loud log — rows
    are never removed. In production tier 5 (hard-fit) takes over from here
    and lands it under Gmail's clip; that rescue is covered end-to-end in
    test_hard_fit_tier5.py. This test pins tier 4's own behavior so a tier-4
    regression is still caught independently."""
    rng = random.Random(3)
    s = _sender_with_db(tmp)
    today = _pin_monday_morning(s)
    # Disable tier 5 so we observe tier 4's output directly.
    monkeypatch.setattr(DigestSender, '_v2_hard_fit_rerender_if_needed',
                        lambda self, html, parsed, ec: html)

    def d(n):
        return (today + timedelta(days=n)).strftime('%Y-%m-%d')

    events = []
    for i in range(15):
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        events.append({'title': ' '.join(_fat_word(rng) for _ in range(40)),
                       'date': d(0), 'child': 'Jack', 'description': desc})
    for i in range(30):
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        events.append({'title': ' '.join(_fat_word(rng) for _ in range(40)),
                       'date': d(1), 'child': 'Jack', 'description': desc})
    parsed = {'summary': '', 'events': events, 'action_items': [],
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
    html = s._generate_html_v2(parsed, email_count=45)
    size = len(html.encode('utf-8'))
    assert size > 100000, (
        'today/tomorrow rows must never be trimmed by tiers 1-4')
    out = capsys.readouterr().out
    assert '[v2 compact-mode]' in out, 'tier 4 must at least attempt compact'
    assert ('[v2 final byte budget] still' in out
            or 'shipping oversized' in out), 'shipping oversized must log loudly'
