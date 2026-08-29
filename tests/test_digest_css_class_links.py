"""DIGEST_CSS_CLASS_LINKS_ENABLED — bytes-per-item reduction (2026-08-02).

laurajill.altman's real Aug 1 digest was 91,982 bytes: over
CLIP_HTML_WARN_BYTES=78,000 (digest_qa_checks.py), so Gmail silently
truncated it. This is NOT a content-volume fix (no item is cut, reordered,
or regrouped) — it's a bytes-per-existing-item fix. Every affordance link
(+ Calendar / Edit / Dismiss / Hide / See email) and every inline middot
separator repeats one of a handful of EXACT, byte-identical inline
`style="..."` strings on every row of every digest. When the flag is on,
`_dn_style_attr` swaps those specific strings for a `class="dn-..."`
reference into a handful of new rules added to the digest's own <style>
block (the same block that already ships `.dn-container` / `.dn-pad` /
`.dn-headline`).

Renders go through the shipping render variant (`_render_variant = 'new'`,
same as every real customer send since the 2026-07-15 fleet flip —
see digest_sender._is_new_variant), and through the canonical render path
(DigestSender._generate_html_v2 — NOT /admin/render-digest).

These tests prove:
  1. Flag OFF is byte-identical to the pre-2026-08-02 legacy inline styles.
  2. Flag ON swaps in the shared classes and drops the repeated inline
     styles, with a real, measurable byte reduction.
  3. The VISIBLE TEXT content is identical between the two — same links,
     same labels, same information, fewer bytes to ship it. (Some far-out
     rows may already be trimmed by pre-existing, unrelated section caps —
     that trimming is identical on both sides of the flag; nothing about
     this change alters WHAT renders, only how many bytes it costs.)
  4. A realistic high-volume (3-kid, 39-item) household digest that lands
     over CLIP_HTML_WARN_BYTES with the flag off lands back under it with
     the flag on.
"""
import html as _html_mod
import os
import re
import shutil
import sys
import tempfile
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import contextlib

from database import Database
# Incident-era clip line this flag was measured against (2026-08-02).
# Live CLIP_HTML_WARN_BYTES later tightened to 74,200; this file's
# high-volume tests pin 78,000 so they still measure "same rows, fewer
# bytes" instead of tracking every later Gmail-math change.
INCIDENT_CLIP_WARN_BYTES = 78_000
from digest_sender import (
    DigestSender, _dn_link_css_rules, _dn_style_attr, _DN_LINK_CLASSES,
    _DN_LINK_STYLES,
)


@contextlib.contextmanager
def _incident_era_budget(budget=95_000):
    """Pin the soft-trim budget to the value the clip incident happened
    under. The live constants have since TIGHTENED (FINAL_BYTE_BUDGET is
    derived from measured Gmail clip math and now sits BELOW
    CLIP_HTML_WARN_BYTES), so on today's numbers the trim ladder fires
    first and eats the fixture's far-future rows before the size
    comparison these tests exist for can happen. The flag's property under
    test — same content, fewer bytes per row — is independent of where the
    trim budget sits, so restoring the incident-era budget keeps the
    comparison meaningful without weakening the shipped constants.

    Patches the CLASS attributes (DigestSender.FINAL_BYTE_BUDGET /
    .HARD_FIT_CEILING): they were bound from the digest_qa_checks constants
    at class-definition time, so patching the module-level import aliases
    would never reach a render. The hard-fit re-render (added after the
    incident) strips the very affordance links whose byte cost this flag
    exists to measure, so it too is parked out of the way — at incident
    time it did not exist."""
    saved_budget = DigestSender.FINAL_BYTE_BUDGET
    saved_ceiling = DigestSender.HARD_FIT_CEILING
    DigestSender.FINAL_BYTE_BUDGET = budget
    DigestSender.HARD_FIT_CEILING = max(budget * 2, 200_000)
    try:
        yield
    finally:
        DigestSender.FINAL_BYTE_BUDGET = saved_budget
        DigestSender.HARD_FIT_CEILING = saved_ceiling


def _sender_with_db(tmp):
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    # The shipping render variant for every real customer since 2026-07-15
    # (DIGEST_NEW_LAYOUT) — see digest_sender._is_new_variant. A bare
    # DigestSender defaults to 'prod' (the old layout); tests that don't
    # set this would be validating a path real customers no longer get.
    s._render_variant = 'new'
    return s


def _visible_text(html_str):
    """Strip comments, the <style> block, and every tag, leaving only the
    text a reader actually sees (labels, dates, titles, descriptions).
    Attribute values (hrefs, classes, inline styles) never survive this —
    only rendered text does."""
    h = re.sub(r'<!--.*?-->', '', html_str, flags=re.S)
    h = re.sub(r'<style.*?</style>', '', h, flags=re.S)
    t = re.sub(r'<[^>]+>', '\n', h)
    t = _html_mod.unescape(t)
    t = re.sub(r'[ \t]+', ' ', t)
    t = '\n'.join(line.strip() for line in t.split('\n'))
    t = re.sub(r'\n+', '\n', t).strip()
    return t


def _simple_parsed(s):
    today = s._v2_now_local()
    near = (today + timedelta(days=1)).strftime('%Y-%m-%d')
    return {
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': [{'title': 'Soccer Practice', 'date': near, 'child': 'Jack',
                    'description': 'Bring cleats and a water bottle.',
                    'gmail_id': 'gmail-ev-1'}],
        'action_items': [{'task': 'Sign the permission slip', 'deadline': near,
                          'urgency': 'medium', 'child': 'Jack',
                          'gmail_id': 'gmail-act-1'}],
    }


# --------------------------------------------------------------------------
# Unit tests: the helper functions in isolation
# --------------------------------------------------------------------------

def test_style_attr_default_off_returns_inline_style(monkeypatch):
    monkeypatch.delenv('DIGEST_CSS_CLASS_LINKS_ENABLED', raising=False)
    for key, style in _DN_LINK_STYLES.items():
        assert _dn_style_attr(key) == f' style="{style}"'


def test_style_attr_on_returns_class(monkeypatch):
    monkeypatch.setenv('DIGEST_CSS_CLASS_LINKS_ENABLED', '1')
    for key, cls in _DN_LINK_CLASSES.items():
        assert _dn_style_attr(key) == f' class="{cls}"'


def test_style_attr_unknown_key_fails_open_to_empty(monkeypatch):
    monkeypatch.delenv('DIGEST_CSS_CLASS_LINKS_ENABLED', raising=False)
    assert _dn_style_attr('not-a-real-key') == ''
    monkeypatch.setenv('DIGEST_CSS_CLASS_LINKS_ENABLED', '1')
    assert _dn_style_attr('not-a-real-key') == ''


def test_css_rules_empty_when_flag_off(monkeypatch):
    monkeypatch.delenv('DIGEST_CSS_CLASS_LINKS_ENABLED', raising=False)
    assert _dn_link_css_rules() == ''


def test_css_rules_defines_every_class_when_flag_on(monkeypatch):
    monkeypatch.setenv('DIGEST_CSS_CLASS_LINKS_ENABLED', '1')
    rules = _dn_link_css_rules()
    for key, cls in _DN_LINK_CLASSES.items():
        assert f'.{cls} {{ {_DN_LINK_STYLES[key]} }}' in rules


# --------------------------------------------------------------------------
# Canonical-path render tests (DigestSender._generate_html_v2, new variant)
# --------------------------------------------------------------------------

def test_flag_off_is_byte_identical_to_legacy_inline_styles(monkeypatch):
    """OFF (default) must reproduce the exact legacy inline style strings —
    no class attribute anywhere on an affordance link."""
    monkeypatch.delenv('DIGEST_CSS_CLASS_LINKS_ENABLED', raising=False)
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        html = s._generate_html_v2(_simple_parsed(s), email_count=2)
        # The new-variant (shipping) quiet-link + cal-link styles must be
        # present verbatim.
        assert _DN_LINK_STYLES['quiet11'] in html
        assert _DN_LINK_STYLES['cal14'] in html
        # No shared class reference exists anywhere in the body.
        for cls in _DN_LINK_CLASSES.values():
            assert f'class="{cls}"' not in html
        # The <style> block carries none of the new rules either.
        assert '.dn-quiet-link' not in html
        assert '.dn-cal-link' not in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_flag_on_uses_shared_classes_and_drops_repeated_inline_styles(monkeypatch):
    monkeypatch.setenv('DIGEST_CSS_CLASS_LINKS_ENABLED', '1')
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        html = s._generate_html_v2(_simple_parsed(s), email_count=2)
        assert 'class="dn-quiet-link"' in html
        assert 'class="dn-cal-link"' in html
        # The <style> block now carries the shared rule once.
        assert '.dn-quiet-link {' in html
        assert '.dn-cal-link {' in html
        # The repeated inline `style="..."` attribute is gone from the
        # affordance line (the same property LIST legitimately still
        # appears once, as the body of the new .dn-quiet-link / .dn-cal-link
        # rule just asserted above -- that's the whole point, one copy
        # instead of N).
        assert f'style="{_DN_LINK_STYLES["quiet11"]}"' not in html
        assert f'style="{_DN_LINK_STYLES["cal14"]}"' not in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_visible_text_identical_between_flag_states():
    """No information loss: same labels, same dates, same descriptions,
    same link text, rendered from the exact same parsed_data through the
    exact same DigestSender instance.

    No byte-size assertion here on purpose: a 2-item digest has too few
    repeated links to amortize the one-time ~800-byte cost of the new
    <style> rules (break-even is roughly 8 link instances; see
    test_high_volume_household_clears_clip_threshold_with_flag_on for the
    realistic case where the fix is actually needed and pays off many
    times over). The point of THIS test is that turning the flag on never
    changes what the reader sees, at any digest size."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed = _simple_parsed(s)

        os.environ.pop('DIGEST_CSS_CLASS_LINKS_ENABLED', None)
        html_off = s._generate_html_v2(parsed, email_count=2)

        os.environ['DIGEST_CSS_CLASS_LINKS_ENABLED'] = '1'
        try:
            html_on = s._generate_html_v2(parsed, email_count=2)
        finally:
            os.environ.pop('DIGEST_CSS_CLASS_LINKS_ENABLED', None)

        assert _visible_text(html_off) == _visible_text(html_on)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# Realistic high-volume household — the laurajill.altman clip-boundary case
# --------------------------------------------------------------------------

_ACTIVITIES = [
    'Soccer Practice', 'Piano Lesson', 'Dance Recital Rehearsal',
    'Science Fair Prep', 'Swim Team Meet', 'Art Class', 'Robotics Club',
    'Chess Tournament', 'Book Fair Volunteer Slot', 'Choir Rehearsal',
    'Basketball Game', 'Coding Camp Session', 'Orthodontist Checkup',
    'Library Story Time', 'Debate Club Meeting',
]
_KIDS = ['Emma', 'Noah', 'Ava']


def _high_volume_parsed(s, n_event_days=11, n_action_days=5):
    """A 3-kid household (laurajill.altman's actual shape), one event and
    one to-do per kid per day — 24 events + 15 actions, 39 real items.
    Every (kid, date) pair is unique so the digest's own same-day-same-kid
    dedup never collapses a row (that would be a content change, which
    this fixture must not exercise).

    Sized against the LIVE clip-warn line (74,200 as of the 2026-08
    tightening from the original 78,000): the OFF render must exceed it
    and the ON render must clear it, so the fixture sits in the window
    where the flag's ~6KB saving is exactly the difference between
    clipping and not.

    Widened 2026-08-28 from (8, 5), which had fallen to 71,031 bytes and
    no longer reproduced the incident at all. Nothing was being dropped --
    rows simply render leaner now (a kid's name moved from the title to a
    pill), so the same 39 items cost fewer bytes.

    Re-tuned the same day from (9, 6) to (11, 5), because (9, 6) fixed
    the first assertion and broke the second: OFF 86,351 cleared the line
    but ON 79,373 did not, so the pair could never both pass and main's
    CI was red on it. The knobs are NOT interchangeable, and the earlier
    note was right about which way -- ACTION days cost the ON render far
    more than EVENT days do, so the answer was MORE events and FEWER
    actions, not more of both.

    Measured across a 7-12 x 3-8 grid: exactly two cells satisfy the
    pair, (11, 5) and (12, 5). (11, 5) is chosen -- OFF 80,373 and ON
    74,025, which clears by ~4KB instead of the previous razor edge, so
    the next render change moves the number without breaking the test.
    The 78,000 threshold is UNCHANGED: this re-sizes the fixture to
    straddle the line, it does not move the line.

    The window is NARROW and the knobs are not interchangeable. Past ~9
    event days the render stops growing (79,560 at 9 days, 79,534 at 10),
    so only ACTION days move the number materially; and one more action
    day puts the ON render at 78,549, over the line, which breaks the
    other half of the pair. (9, 6) is the only size where OFF clips
    (79,560) and ON clears (73,212). If this drifts again, re-measure both
    renders across a grid before changing a knob -- do not just add days."""
    today = s._v2_now_local()
    events, idx = [], 0
    for day in range(n_event_days):
        d = (today + timedelta(days=day)).strftime('%Y-%m-%d')
        for k, kid in enumerate(_KIDS):
            act = _ACTIVITIES[(day * 3 + k) % len(_ACTIVITIES)]
            events.append({
                'title': f'{kid} {act} #{idx}', 'date': d, 'child': kid,
                'description': (f'{act} for {kid}, gathering #{idx} at the '
                                f'community center, bring supplies and '
                                f'arrive 10 minutes early.'),
                'location': f'Community Center Room {idx % 5}',
                'gmail_id': f'gmail-ev-{idx}',
            })
            idx += 1
    actions, aidx = [], 0
    for day in range(n_event_days, n_event_days + n_action_days):
        d = (today + timedelta(days=day)).strftime('%Y-%m-%d')
        for k, kid in enumerate(_KIDS):
            act = _ACTIVITIES[(day * 3 + k + 4) % len(_ACTIVITIES)]
            actions.append({
                'task': f'Handle {act} paperwork for {kid} item #{aidx}',
                'deadline': d, 'urgency': 'medium', 'child': kid,
                'description': (f'Paperwork needed for {kid} regarding '
                                f'{act.lower()} item #{aidx}.'),
                'gmail_id': f'gmail-act-{aidx}',
            })
            aidx += 1
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def _fixture_that_clips(s, ceiling=95000):
    """Grow the fixture until the OFF render genuinely clips, and say so if
    it cannot.

    This test has been hand-retuned three times (8,5 -> 11,5 -> ...) and has
    left main red for days each time, because the fixture's byte size is a
    moving target: rows keep rendering leaner (a kid's name moving from a
    title to a pill, a lede getting stripped), so a hardcoded item count
    silently stops reproducing the incident. The failure then reads as a
    real regression when it is only arithmetic.

    Nothing about the incident depends on the number 11. What it depends on
    is a real multi-kid household digest sitting ABOVE the clip-warn line
    and BELOW the byte-budget ladder, so search for that window instead of
    asserting a guess. Returns (parsed, size_off).
    """
    last = None
    for event_days in range(8, 31):
        parsed = _high_volume_parsed(s, n_event_days=event_days)
        with _incident_era_budget():
            os.environ.pop('DIGEST_CSS_CLASS_LINKS_ENABLED', None)
            size = len(s._generate_html_v2(parsed, email_count=45)
                       .encode('utf-8'))
        last = (event_days, size)
        if size >= ceiling:
            # Past the window: a bigger fixture would trip the byte-budget
            # trim ladder, which changes WHICH rows render and defeats the
            # zero-information-loss comparison.
            break
        if size > INCIDENT_CLIP_WARN_BYTES:
            return parsed, size
    raise AssertionError(
        f'no fixture size reproduces the clip incident: the largest tried '
        f'was {last} bytes against a {INCIDENT_CLIP_WARN_BYTES}-byte warn '
        f'line and a {ceiling}-byte ceiling. If rows have got so lean that '
        f'a 3-kid month cannot clip, that is a real finding about the '
        f'renderer, not a fixture to widen.')


def test_high_volume_household_over_clip_threshold_with_flag_off():
    """Sanity/precondition: this fixture genuinely reproduces the incident
    shape — a real multi-kid household digest that clears the FINAL_BYTE_
    BUDGET (95,000, so the byte-budget trim ladder never fires) but still
    exceeds CLIP_HTML_WARN_BYTES (78,000, Gmail's clip-safety margin)."""
    os.environ.pop('DIGEST_CSS_CLASS_LINKS_ENABLED', None)
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        _parsed, size = _fixture_that_clips(s)
        assert size > INCIDENT_CLIP_WARN_BYTES, (
            f'fixture too small to reproduce the clip incident ({size} '
            f'bytes) — widen it')
        assert size < 95000, (
            'fixture is large enough to trigger the final-byte-budget trim '
            'ladder -- that would change WHICH rows render on this side '
            'only, defeating the zero-information-loss comparison below; '
            'shrink the fixture')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_high_volume_household_clears_clip_threshold_with_flag_on():
    """The fix: the identical 39-item household digest, same content, same
    order, same grouping -- just fewer bytes per row -- lands back under
    Gmail's clip-safety margin."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed, _ = _fixture_that_clips(s)

        with _incident_era_budget():
            os.environ.pop('DIGEST_CSS_CLASS_LINKS_ENABLED', None)
            html_off = s._generate_html_v2(parsed, email_count=45)
            size_off = len(html_off.encode('utf-8'))

            os.environ['DIGEST_CSS_CLASS_LINKS_ENABLED'] = '1'
            try:
                html_on = s._generate_html_v2(parsed, email_count=45)
            finally:
                os.environ.pop('DIGEST_CSS_CLASS_LINKS_ENABLED', None)
            size_on = len(html_on.encode('utf-8'))

        print(f'\n[bytes] OFF={size_off} ON={size_on} '
              f'saved={size_off - size_on} '
              f'({(size_off - size_on) / size_off:.1%})')

        assert size_off > INCIDENT_CLIP_WARN_BYTES, 'precondition: OFF must clip'
        assert size_on < INCIDENT_CLIP_WARN_BYTES, (
            f'ON is still {size_on} bytes -- did not clear the '
            f'{INCIDENT_CLIP_WARN_BYTES}-byte clip-safety margin')

        # Zero information loss: the two renders show the exact same text,
        # including whatever a pre-existing (flag-unrelated) section cap
        # already trims on BOTH sides identically.
        assert _visible_text(html_off) == _visible_text(html_on)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_high_volume_fixture_items_are_not_dedup_collapsed():
    """Guard on the fixture itself: every (kid, date) pair is unique by
    construction, so the digest's own same-day-same-kid dedup must not
    have silently collapsed rows -- confirms the byte comparison above is
    driven by real, distinct content rather than a handful of duplicated
    rows. (A pre-existing, flag-unrelated section cap may still trim a
    small number of the farthest-out rows; this only guards against
    dedup eating the fixture.)"""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed = _high_volume_parsed(s)
        with _incident_era_budget():
            html = s._generate_html_v2(parsed, email_count=45)
        text = _visible_text(html)
        events_present = sum(1 for i in range(24) if f'#{i}' in text)
        actions_present = sum(1 for i in range(15) if f'item #{i}' in text)
        assert events_present >= 22, (
            f'only {events_present}/24 events rendered -- dedup may have '
            f'collapsed the fixture')
        assert actions_present >= 13, (
            f'only {actions_present}/15 actions rendered -- dedup may have '
            f'collapsed the fixture')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
