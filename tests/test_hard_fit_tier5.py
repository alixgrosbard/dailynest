"""Tier 5 of the never-clip ladder: HARD-FIT mode (2026-06-13).

jessanfang@gmail.com's digest rendered 110,919 bytes — past Gmail's ~102KB
clip even after the byte-budget pass (tiers 1-3) AND the tier-4 compact
re-render. The held shape: ~30 NEAR-TERM (today/tomorrow) rows. Tiers 1-3
refuse to trim near-term rows; tier-4 compact drops descriptions + caps
sub-lines but KEEPS the full per-row affordance cluster
(+ Calendar / Edit / Dismiss / Who's got it / See email), whose 5 signed
tracked links dominate at ~3KB/row. With ~30 near-term rows that floor alone
can't get under 102KB, so the digest was HELD catastrophic every morning.

Tier 5 guarantees EVERY digest fits Gmail, content-preserving:

  Step A — drop the inline per-row affordance CLUSTER, keep ONLY the single
    signed "See email" link per row (the row already has it). Removes the
    byte hog (~3KB/row). Every item still renders as a full row
    (date + title + kid pill + See email). Nothing hidden.

  Step B (extreme, last resort) — if STILL over after dropping affordances,
    far-future / lowest-priority rows beyond a generous near-term keep-set
    collapse under a single signposted "+N more ... see all in your
    dashboard" link (the existing tiers 1-3 trim machinery, which runs
    inside the hard-fit re-render). Today/tomorrow ALWAYS kept as full rows.

The whole digest must end <= 100,000 bytes (margin under Gmail's 102KB clip).
"""
import os
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_sender import DigestSender

HARD_FIT_CEIL = 100_000


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def _pin_monday_morning(s):
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0)
    return s._v2_local_now_cache


def _fat_word(rng, n=9):
    return ''.join(rng.choice('bcdfghjklmnpqrstvwz') for _ in range(n))


def _near_term_whale(s, n_today=15, n_tomorrow=15, sublines_per_row=4,
                     desc_words=30):
    """The jessanfang shape: ~30 NEAR-TERM (today + tomorrow) rows with full
    affordances + descriptions + fold sub-lines. Tiers 1-3 can't touch any of
    these (all today/tomorrow); compact (tier 4) still lands ~115-120KB
    because the 5-link affordance cluster survives on every row. Each event
    carries an id + gmail_id so + Calendar / See email are the real tracked
    signed links (the byte hog). Returns (parsed, titles)."""
    rng = random.Random(7)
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
            desc = ' '.join(_fat_word(rng) for _ in range(desc_words)) + '.'
            sub = [f'{_fat_word(rng, 6).capitalize()} '
                   + ' '.join(_fat_word(rng) for _ in range(10))
                   for _ in range(sublines_per_row)]
            events.append({'title': title, 'date': d(day), 'child': 'Jack',
                           'id': f'ev-{i}', 'gmail_id': f'gm-{i}',
                           'description': desc, '_sublines': sub})
            titles.append(title)
    parsed = {'summary': '', 'events': events, 'action_items': [],
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
    return parsed, titles


def _row_title_set(html):
    out = set()
    for m in gate._ROW_TITLE_RE.finditer(gate._strip_invisible(html)):
        norm = gate._normalize_title(m.group(1))
        if norm:
            out.add(norm)
    return out


# ---------------------------------------------------------------------------
# Precondition: the whale genuinely defeats tiers 1-4 (compact still > 102KB).
# ---------------------------------------------------------------------------
def test_precondition_compact_alone_still_over_clip(tmp, monkeypatch):
    """Without tier 5, the near-term whale ships oversized past Gmail's clip
    even after compact — the exact jessanfang failure. (Tier 5 disabled by
    stubbing it to a no-op for this precondition.)"""
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    monkeypatch.setattr(DigestSender, '_v2_hard_fit_rerender_if_needed',
                        lambda self, html, parsed, ec: html)
    parsed, _ = _near_term_whale(s)
    html = s._generate_html_v2(parsed, email_count=30)
    assert len(html.encode('utf-8')) > gate.CATASTROPHIC_BYTES, (
        'fixture no longer reproduces the held jessanfang shape — fatten it')


# ---------------------------------------------------------------------------
# Core: tier 5 lands the whale <= 100KB, EVERY row title present, See email
# on every row, gate.gmail_clip passes.
# ---------------------------------------------------------------------------
def test_tier5_hard_fit_lands_near_term_whale_under_ceiling(tmp, capsys):
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    parsed, titles = _near_term_whale(s)
    html = s._generate_html_v2(parsed, email_count=30)
    size = len(html.encode('utf-8'))
    assert size <= HARD_FIT_CEIL, (
        f'final email is {size} bytes — tier 5 hard-fit did not get the '
        f'near-term whale under {HARD_FIT_CEIL}')
    # Nothing hidden: every fixture title still renders as a row.
    for t in titles:
        assert t in html, f'row {t!r} vanished in hard-fit mode'
    # Gate's catastrophic gmail_clip check passes.
    assert not [f for f in gate.check_size(html)
                if f.severity == 'catastrophic'], (
        'hard-fit render must clear the gmail_clip catastrophic check')
    # Loud, greppable log with before/after + what was dropped.
    out = capsys.readouterr().out
    assert '[v2 hard-fit]' in out
    assert 'before=' in out and 'after=' in out
    assert 'affordances' in out


def test_tier5_every_row_keeps_see_email_link(tmp):
    """Each row keeps its single signed 'See email' link (the row already
    carries it); the inline +Calendar/Edit/Dismiss/Who's-got-it cluster is
    dropped."""
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    parsed, titles = _near_term_whale(s)
    html = s._generate_html_v2(parsed, email_count=30)
    n = len(titles)
    assert html.count('See email') >= n, (
        'every hard-fit row must keep its See email link')
    # The byte-hog per-row cluster links are gone. ">Edit</a>" / ">Dismiss</a>"
    # also appear in instructional callouts + the digest-wide footer, so match
    # the distinctive per-row affordance link signature (blue 700, 11px, the
    # 0.3px letter-spacing the row Edit/Dismiss links carry).
    row_aff_sig = ('font-size:11px;font-weight:700;color:#4A7AE5;'
                   'text-decoration:none;letter-spacing:0.3px;')
    assert '+ Calendar' not in html
    assert f'{row_aff_sig}">Edit</a>' not in html
    assert f'{row_aff_sig}">Dismiss</a>' not in html


def test_tier5_row_title_set_preserved(tmp, monkeypatch):
    """Hard-fit is content-preserving at the affordance-strip step: the set
    of rendered row titles is identical before (uncapped) and after hard-fit,
    as long as step B (far-future collapse) didn't have to fire. The whale
    here fits on affordance-strip alone, so set before == after."""
    s_before = _sender_with_db(tmp)
    _pin_monday_morning(s_before)
    parsed_b, _ = _near_term_whale(s_before)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(DigestSender, 'FINAL_BYTE_BUDGET', 10_000_000)
        html_before = s_before._generate_html_v2(parsed_b, email_count=30)

    d2 = tempfile.mkdtemp()
    try:
        s_after = _sender_with_db(d2)
        _pin_monday_morning(s_after)
        parsed_a, _ = _near_term_whale(s_after)
        html_after = s_after._generate_html_v2(parsed_a, email_count=30)
        before, after = _row_title_set(html_before), _row_title_set(html_after)
        assert before, 'baseline render produced no rows — fixture broken'
        assert before == after, (
            f'hard-fit affordance-strip changed the row set: '
            f'missing={sorted(before - after)[:5]} '
            f'added={sorted(after - before)[:5]}')
    finally:
        shutil.rmtree(d2, ignore_errors=True)


# ---------------------------------------------------------------------------
# Normal digest: tier 5 NEVER triggers — byte-identical to no-tier-5.
# ---------------------------------------------------------------------------
def test_normal_digest_never_enters_hard_fit(tmp, capsys):
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    today = s._v2_now_local()
    near = (today + timedelta(days=1)).strftime('%Y-%m-%d')
    parsed = {'summary': '', 'events': [
        {'title': 'Field Day Finale', 'date': near, 'child': 'Jack',
         'id': 'ev-1', 'gmail_id': 'gm-1',
         'description': 'Relay races and the annual tug of war.',
         '_sublines': ['Bring a water bottle', 'Bus leaves at 8:05 am']}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': []}
    html = s._generate_html_v2(parsed, email_count=1)
    assert getattr(s, '_v2_hard_fit_mode', False) is False
    out = capsys.readouterr().out
    assert '[v2 hard-fit]' not in out
    # Full affordance cluster intact on a normal digest.
    assert '+ Calendar' in html
    assert 'See email' in html


def test_normal_digest_byte_identical_with_and_without_tier5(tmp):
    """A normal-size digest renders byte-for-byte the same whether or not
    tier 5 exists (it short-circuits on size before doing anything). Uses the
    SAME sender for both renders so signed-URL user ids match — the only
    thing being compared is whether tier 5 perturbs the output."""
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    today = s._v2_now_local()
    near = (today + timedelta(days=1)).strftime('%Y-%m-%d')
    parsed = {'summary': '', 'events': [
        {'title': 'Field Day Finale', 'date': near, 'child': 'Jack',
         'id': 'ev-1', 'gmail_id': 'gm-1',
         'description': 'Relay races.', '_sublines': ['Bring water']}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': []}
    html_with = s._generate_html_v2(parsed, email_count=1)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(DigestSender, '_v2_hard_fit_rerender_if_needed',
                   lambda self, html, parsed, ec: html)
        html_without = s._generate_html_v2(parsed, email_count=1)
    assert html_with == html_without, (
        'tier 5 changed a normal digest — it must short-circuit on size')


# ---------------------------------------------------------------------------
# Extreme: even affordance-strip isn't enough -> far-future collapse with a
# signpost, near-term (today/tomorrow) kept intact, <= 100KB.
# ---------------------------------------------------------------------------
def test_tier5_extreme_far_future_collapse_keeps_near_term(tmp, capsys):
    """When the volume is so high that dropping affordances STILL leaves the
    digest over 102KB, the far-future rows collapse under a signpost while
    today/tomorrow rows stay as full rows, and the result fits."""
    rng = random.Random(11)
    s = _sender_with_db(tmp)
    _pin_monday_morning(s)
    today = s._v2_now_local()

    def d(n):
        return (today + timedelta(days=n)).strftime('%Y-%m-%d')

    events = []
    near_titles, far_titles = [], []
    i = 0
    # A FAT near-term set (today/tomorrow), capped at 15/day so none overflow
    # the per-day display cap, each heavy (long title + many sub-lines) so
    # that affordance-strip alone can't get under the ceiling — forcing
    # step B (far-future collapse) inside the hard-fit render. These rows
    # must survive intact.
    for day in (0, 1):
        for _ in range(15):
            i += 1
            t = (f'{_fat_word(rng, 7).capitalize()} '
                 f'{_fat_word(rng, 6).capitalize()} '
                 f'{_fat_word(rng, 8).capitalize()} Near {i}')
            sub = [f'{_fat_word(rng, 6).capitalize()} '
                   + ' '.join(_fat_word(rng) for _ in range(12))
                   for _ in range(8)]
            events.append({'title': t, 'date': d(day), 'child': 'Jack',
                           'id': f'ev-{i}', 'gmail_id': f'gm-{i}',
                           'description': ' '.join(_fat_word(rng)
                                                   for _ in range(40)) + '.',
                           '_sublines': sub})
            near_titles.append(t)
    # A huge far-future flood (this week + beyond) so even affordance-free
    # rows blow the budget -> step B must collapse them.
    for k in range(120):
        i += 1
        t = (f'{_fat_word(rng, 7).capitalize()} '
             f'{_fat_word(rng, 6).capitalize()} Far {i}')
        events.append({'title': t, 'date': d(3 + (k % 20)), 'child': 'Jack',
                       'id': f'ev-{i}', 'gmail_id': f'gm-{i}',
                       'description': ' '.join(_fat_word(rng)
                                               for _ in range(20)) + '.'})
        far_titles.append(t)
    parsed = {'summary': '', 'events': events, 'action_items': [],
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
    html = s._generate_html_v2(parsed, email_count=len(events))
    size = len(html.encode('utf-8'))
    assert size <= HARD_FIT_CEIL, (
        f'extreme case ships {size} bytes — step B far-future collapse failed')
    assert not [f for f in gate.check_size(html)
                if f.severity == 'catastrophic']
    # Near-term rows are NEVER collapsed.
    for t in near_titles:
        assert t in html, f'near-term row {t!r} was wrongly collapsed'
    # Some far-future rows were collapsed under a signpost (the "see all"
    # link). They live in the durable store / dashboard.
    collapsed = [t for t in far_titles if t not in html]
    assert collapsed, 'step B should have collapsed at least some far rows'
    out = capsys.readouterr().out
    assert '[v2 hard-fit]' in out
    # The far-future collapse is loud-logged as a last resort.
    assert 'rows' in out
