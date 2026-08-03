"""M2 (mistakes ledger 2026-07-28): a digest row rendering its OWN TITLE twice.

Becky's Aug 2 row shipped

    Stevie's 4th Birthday Party at Mohawk Day Camp        <- the row title
    Stevie's 4th Birthday Party at Mohawk Day Camp        <- muted 12px line

A July guard (0b9de31) put a restatement check in `_v2_why_subtitle` and the
duplicate was still on screen days later. `test_why_subtitle_guard_could_not_see_this`
below documents exactly why, so this cannot be misdiagnosed a third time: the
second line is NOT the description/why slot. It is `_folded_lines` — the merged
twin's own text, produced only by `event_consolidation.select_survivor` via
`_facet_text`, which falls back to the folded row's TITLE when that row has no
longer description. Becky's stored description was empty, which is precisely
why a description-path guard could never fire on it.

The fix suppresses a detail line that restates the row's own title AT THE POINT
THE BYTES ARE CHOSEN (the renderer), so it covers every producer of
`_folded_lines`, not just the consolidation pass. A folded line carrying any new
fact still renders — that is the entire point of the feature.

Flag: ROW_TITLE_ECHO_SUPPRESS (default OFF, read at call time).
"""
import os
import re
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from description_hygiene import restates_title, title_restatement_norm
from digest_sender import DigestSender
from event_consolidation import select_survivor

FLAG = 'ROW_TITLE_ECHO_SUPPRESS'
STEVIE = "Stevie's 4th Birthday Party at Mohawk Day Camp"


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


def _sender():
    return DigestSender(None, 'https://dailynest.io', None, user_id=None)


def _visible_lines(html):
    """The rendered bytes as the visible text lines a parent actually sees."""
    txt = re.sub(r'<br\s*/?>', '\n', html)
    txt = re.sub(r'<[^>]+>', '\n', txt)
    for a, b in (('&#x27;', "'"), ('&amp;', '&'), ('&middot;', '|'),
                 ('&nbsp;', ' '), ('&quot;', '"')):
        txt = txt.replace(a, b)
    return [ln.strip() for ln in txt.split('\n') if ln.strip()]


def _echo_count(html, text):
    """How many rendered lines are (normalized) the given text."""
    key = title_restatement_norm(text)
    return sum(1 for ln in _visible_lines(html)
               if title_restatement_norm(ln) == key)


def _stevie_date():
    """A date safely in the future, computed relative to now: the fixture
    originally hardcoded the incident's real 2026-08-02, which on 2026-08-02
    itself rendered a 'Today' eyebrow (and a past date after that), breaking
    the date-eyebrow assertion below. 7+ days out always renders the
    weekday form ('Sun, Aug 2' style) from _v2_format_date."""
    return datetime.now() + timedelta(days=7)


def _stevie_twins():
    """The real shape: two same-titled twins, EMPTY descriptions, one tagged to
    a kid and one to Family — exactly what the merge pass sees."""
    iso = _stevie_date().strftime('%Y-%m-%d')
    return [
        {'title': STEVIE, 'date': f'{iso} 10:00', 'child': 'Family',
         'description': ''},
        {'title': STEVIE, 'date': iso, 'child': 'Jack',
         'description': ''},
    ]


# --------------------------------------------------------------------------
# 1. The reproduction, at the render layer, through the real producer.
# --------------------------------------------------------------------------

def test_repro_merged_twin_restates_the_title_in_the_rendered_bytes(flag_off):
    surv = select_survivor(_stevie_twins())
    # the producer: the twin's TITLE became a folded line, and the stored
    # description is empty (matching the SQL check in the ledger).
    assert surv['_folded_lines'] == [STEVIE]
    assert not (surv.get('description') or '').strip()

    html = _sender()._v2_render_event_row(surv)
    assert _echo_count(html, STEVIE) == 2, (
        'flag OFF documents current production: the title renders twice — '
        'once as the row title, once as the muted folded line'
    )


def test_folded_lines_only_producer_is_select_survivor():
    """Pins the trace. If a NEW producer of `_folded_lines` ever appears, this
    test says so, and whoever added it has to confirm the render-layer
    suppression still covers them (it does by construction — the suppression
    sits at the renderer, not at any one producer)."""
    import glob
    import subprocess
    root = os.path.join(os.path.dirname(__file__), '..')
    py = [p for p in glob.glob(os.path.join(root, '*.py'))]
    out = subprocess.run(
        ['grep', '-n', "_folded_lines'\\] *=\\|'_folded_lines': "] + py,
        capture_output=True, text=True).stdout
    files = {os.path.basename(ln.split(':', 1)[0])
             for ln in out.strip().splitlines() if ln.strip()}
    # event_consolidation is the producer of the echo class. healthforms_unstick
    # also builds folded lines, but as literal form names ("<Form> form"), never
    # a bare title echo. digest_sender only CLEARS the key (honoree promotion
    # moves them into sub-lines).
    assert 'event_consolidation.py' in files
    assert files <= {'event_consolidation.py', 'healthforms_unstick.py',
                     'digest_sender.py'}, files


# --------------------------------------------------------------------------
# 2. Why the 0b9de31 guard could not cover this. Read this before writing
#    another guard for this bug.
# --------------------------------------------------------------------------

def test_why_subtitle_guard_could_not_see_this(flag_off):
    """The July fix guarded the description/why slot. On Becky's row that slot
    is EMPTY, so the guard had nothing to act on while the duplicate came from
    a different slot entirely."""
    surv = select_survivor(_stevie_twins())

    # (a) the guarded slot produces nothing at all on this row.
    assert DigestSender._v2_why_subtitle(surv) == '', (
        'no description and no _why: the guarded slot is empty, so no guard '
        'placed in _v2_why_subtitle can ever fire on this row'
    )

    # (b) the duplicate is still in the rendered bytes.
    html = _sender()._v2_render_event_row(surv)
    assert _echo_count(html, STEVIE) == 2

    # (c) removing the folded line — and nothing else — removes the duplicate.
    #     That localises the bytes to the `_folded_lines` slot.
    without = dict(surv, _folded_lines=[])
    assert _echo_count(_sender()._v2_render_event_row(without), STEVIE) == 1


def test_why_subtitle_exact_guard_stays_unconditional(flag_off):
    """The 0b9de31 behaviour is preserved byte-for-byte with the flag OFF: an
    EXACT restatement in the description/why slot is still dropped, unflagged.
    Its inline normalizer just moved into description_hygiene so there is one
    comparator for this class instead of two."""
    item = {'title': STEVIE, 'date': '2026-08-02', 'child': 'Jack',
            '_why': STEVIE}
    assert DigestSender._v2_why_subtitle(item) == ''
    # ... and a merely-similar subtitle still renders with the flag OFF.
    item2 = dict(item, _why='Birthday party at Mohawk Day Camp for Stevie')
    assert 'Birthday party at Mohawk' in DigestSender._v2_why_subtitle(item2)


def test_why_subtitle_subset_restatement_dropped_when_flag_on(flag_on):
    item = {'title': STEVIE, 'date': '2026-08-02', 'child': 'Jack',
            '_why': 'Birthday party at Mohawk Day Camp for Stevie'}
    assert DigestSender._v2_why_subtitle(item) == ''


def test_why_subtitle_informative_line_survives_flag_on(flag_on):
    item = {'title': STEVIE, 'date': '2026-08-02', 'child': 'Jack',
            '_why': 'Drop off at the blue gym doors, pizza after.'}
    assert 'blue gym doors' in DigestSender._v2_why_subtitle(item)


# --------------------------------------------------------------------------
# 3. The fix, on the rendered bytes.
# --------------------------------------------------------------------------

def test_exact_restatement_folded_line_suppressed(flag_on):
    surv = select_survivor(_stevie_twins())
    html = _sender()._v2_render_event_row(surv)
    assert _echo_count(html, STEVIE) == 1, _visible_lines(html)


def test_case_and_punctuation_variant_suppressed(flag_on):
    group = [
        {'title': 'Playdate', 'date': '2026-08-05 15:00', 'child': 'Jack',
         'description': ''},
        {'title': 'playdate!', 'date': '2026-08-05', 'child': 'Family',
         'description': ''},
    ]
    surv = select_survivor(group)
    assert surv['_folded_lines'] == ['Playdate']
    html = _sender()._v2_render_event_row(surv)
    assert _echo_count(html, 'playdate') == 1, _visible_lines(html)


def test_whitespace_and_trailing_punctuation_variant_suppressed(flag_on):
    row = {'title': STEVIE, 'date': '2026-08-02 10:00', 'child': 'Jack',
           '_folded_lines': ["  Stevie's   4th Birthday Party at Mohawk Day "
                             "Camp.  "]}
    assert _echo_count(_sender()._v2_render_event_row(row), STEVIE) == 1


def test_token_subset_of_title_suppressed(flag_on):
    row = {'title': STEVIE, 'date': '2026-08-02 10:00', 'child': 'Jack',
           '_folded_lines': ['Birthday Party at Mohawk']}
    html = _sender()._v2_render_event_row(row)
    assert 'Birthday Party at Mohawk<' not in html
    assert _echo_count(html, 'Birthday Party at Mohawk') == 0


def test_kid_prefixed_twin_matches_the_raw_stored_title(flag_on):
    """The renderer strips a kid prefix from the display title, so the twin's
    text ("Lucie -- Ramapo Camp starts") no longer equals it. Comparing against
    the RAW stored title too is what makes this case land."""
    row = {'title': 'Lucie -- Ramapo Camp starts', 'date': '2026-08-02',
           'child': 'Lucie',
           '_folded_lines': ['Lucie -- Ramapo Camp starts']}
    html = _sender()._v2_render_event_row(row)
    assert _echo_count(html, 'Ramapo Camp starts') == 1, _visible_lines(html)


# --------------------------------------------------------------------------
# 4. The regression that matters: informative folded lines still render.
# --------------------------------------------------------------------------

def test_folded_line_with_new_detail_still_renders(flag_on):
    row = {'title': 'Camp Mohawk first day', 'date': '2026-08-02 09:00',
           'child': 'Jack',
           '_folded_lines': ['Bus 13 leaves the JCC lot at 8:05 AM sharp.']}
    html = _sender()._v2_render_event_row(row)
    assert 'Bus 13 leaves the JCC lot at 8:05 AM sharp.' in html


def test_mixed_echo_and_detail_keeps_only_the_detail(flag_on):
    """Three-row camp merge: one twin contributes a bare title echo, one
    contributes the bus fact. The echo goes, the fact stays."""
    group = [
        {'title': 'Camp Mohawk first day', 'date': '2026-08-02 09:00',
         'child': 'Jack',
         'description': 'Opening day. Campers report to the main field at 9 AM.'},
        {'title': 'Camp Mohawk first day', 'date': '2026-08-02',
         'child': 'Family', 'description': ''},
        {'title': 'Bus assignment', 'date': '2026-08-02', 'child': 'Jack',
         'description': 'Bus 13 leaves the JCC lot at 8:05 AM sharp.'},
    ]
    surv = select_survivor(group)
    assert surv['_folded_lines'] == [
        'Camp Mohawk first day', 'Bus 13 leaves the JCC lot at 8:05 AM sharp.']
    html = _sender()._v2_render_event_row(surv)
    assert 'Bus 13 leaves the JCC lot at 8:05 AM sharp.' in html
    assert _echo_count(html, 'Camp Mohawk first day') == 1, _visible_lines(html)


def test_folded_line_that_extends_the_title_survives(flag_on):
    """A SUPERSTRING of the title carries new information and must render — the
    suppression is one-directional on purpose."""
    row = {'title': 'Playdate', 'date': '2026-08-05 15:00', 'child': 'Jack',
           '_folded_lines': ["Playdate at the Kaplans, 14 Elm St, 3-5 pm"]}
    html = _sender()._v2_render_event_row(row)
    assert '14 Elm St' in html


# --------------------------------------------------------------------------
# 5. Suppression never empties a row.
# --------------------------------------------------------------------------

def test_row_never_renders_empty_when_every_folded_line_is_suppressed(flag_on):
    surv = select_survivor(_stevie_twins())
    html = _sender()._v2_render_event_row(surv)
    d = _stevie_date()
    expected_date = f"{d.strftime('%b')} {d.day}"  # '%a, %b %-d' tail
    assert html.strip(), 'the row must still render'
    assert 'Birthday Party at Mohawk Day Camp' in html, 'title survives'
    assert expected_date in html, 'date eyebrow survives'
    assert '+ Calendar' in html, 'affordances survive'


def test_suppression_does_not_leave_a_dangling_more_suffix(flag_on):
    """Compact mode signposts "+N more" from the folded-line count. Suppression
    runs BEFORE that count, so a row whose only folded line was an echo can't
    advertise a hidden line that does not exist."""
    s = _sender()
    s._v2_compact_mode = True
    html = s._v2_render_event_row(select_survivor(_stevie_twins()))
    assert 'more' not in html.lower().replace('mohawk', '')


# --------------------------------------------------------------------------
# 6. Flag OFF is byte-identical.
# --------------------------------------------------------------------------

@pytest.mark.parametrize('folded', [
    [STEVIE],
    ['Birthday Party at Mohawk'],
    ['Bus 13 leaves the JCC lot at 8:05 AM sharp.'],
    [STEVIE, 'Bus 13 leaves the JCC lot at 8:05 AM sharp.'],
])
def test_flag_off_and_flag_absent_are_byte_identical(monkeypatch, folded):
    row = {'title': STEVIE, 'date': '2026-08-02 10:00', 'child': 'Jack',
           '_folded_lines': list(folded)}
    monkeypatch.delenv(FLAG, raising=False)
    absent = _sender()._v2_render_event_row(dict(row))
    monkeypatch.setenv(FLAG, '0')
    off = _sender()._v2_render_event_row(dict(row))
    assert absent == off
    # and OFF still renders every folded line, echo included.
    for ln in folded:
        assert _echo_count(absent, ln) >= 1, (ln, _visible_lines(absent))


def test_flag_off_keeps_the_duplicate_line(flag_off):
    surv = select_survivor(_stevie_twins())
    assert _echo_count(_sender()._v2_render_event_row(surv), STEVIE) == 2


# --------------------------------------------------------------------------
# 7. The sibling slot: sub-lines, with affordances protected.
# --------------------------------------------------------------------------

def test_subline_echo_suppressed_when_it_has_no_affordance(flag_on):
    row = {'title': STEVIE, 'date': '2026-08-02 10:00', 'child': 'Jack',
           '_sublines': [
               {'text': STEVIE, 'action': None, 'kind': 'action'},
               {'text': 'Bus 13 leaves at 8:05 AM', 'action': None,
                'kind': 'action'},
           ]}
    html = _sender()._v2_render_event_row(row)
    assert _echo_count(html, STEVIE) == 1, _visible_lines(html)
    assert 'Bus 13 leaves at 8:05 AM' in html


def test_subline_echo_kept_when_it_carries_a_member_affordance(flag_on):
    """A sub-line with a member action owns its own Dismiss/Edit links. Dropping
    it would silently remove an affordance, which is worse than a repeated
    line, so those are never suppressed."""
    row = {'title': STEVIE, 'date': '2026-08-02 10:00', 'child': 'Jack',
           '_sublines': [
               {'text': STEVIE, 'action': {'id': 7, 'task': STEVIE},
                'kind': 'action'},
               {'text': 'Bus 13 leaves at 8:05 AM', 'action': None,
                'kind': 'action'},
           ]}
    assert _echo_count(_sender()._v2_render_event_row(row), STEVIE) == 2


def test_sublines_never_all_suppressed(flag_on):
    """If every sub-line is an echo the block renders unchanged: the last one
    carries the fold marker the safety gate reads as proof the pile folded."""
    row = {'title': STEVIE, 'date': '2026-08-02 10:00', 'child': 'Jack',
           '_sublines': [
               {'text': STEVIE, 'action': None, 'kind': 'action'},
               {'text': STEVIE + '.', 'action': None, 'kind': 'action'},
           ]}
    html = _sender()._v2_render_event_row(row)
    assert _echo_count(html, STEVIE) >= 2, _visible_lines(html)


def test_subline_flag_off_unchanged(flag_off):
    row = {'title': STEVIE, 'date': '2026-08-02 10:00', 'child': 'Jack',
           '_sublines': [
               {'text': STEVIE, 'action': None, 'kind': 'action'},
               {'text': 'Bus 13 leaves at 8:05 AM', 'action': None,
                'kind': 'action'},
           ]}
    assert _echo_count(_sender()._v2_render_event_row(row), STEVIE) == 2


# --------------------------------------------------------------------------
# 8. The comparator itself.
# --------------------------------------------------------------------------

def test_norm_matches_the_original_inline_normalizer():
    """`title_restatement_norm` is the 0b9de31 inline closure, lifted verbatim.
    If these ever diverge, that guard's behaviour has silently changed."""
    def original(s):
        return re.sub(r'\s+', ' ', re.sub(
            r'[^a-z0-9 ]', '', (s or '').lower())).strip()
    for s in [STEVIE, 'playdate!', '  Field   Day  ', '', None,
              "Camp Mohawk -- Week 3 (Bus 13)", 'RSVP by 8/2']:
        assert title_restatement_norm(s) == original(s)


@pytest.mark.parametrize('line', [
    STEVIE,
    STEVIE.lower(),
    STEVIE.upper() + '!!!',
    '  ' + STEVIE + '. ',
    "Stevie's 4th Birthday Party",
    'Birthday Party at Mohawk',
    'Mohawk Day Camp',
    'the birthday party at the mohawk day camp',
])
def test_restates_title_true_for_echoes(line):
    assert restates_title(line, STEVIE) is True


@pytest.mark.parametrize('line', [
    'Bus 13 leaves the JCC lot at 8:05 AM sharp.',
    'Bring a swimsuit and towel',
    STEVIE + ' - bring a swimsuit',
    'Drop off at the blue gym doors',
    'Party starts at 3 pm',
    'RSVP by July 20',
    "Ainsley's 6th Birthday Party at Mohawk Day Camp",
])
def test_restates_title_false_when_the_line_adds_a_fact(line):
    assert restates_title(line, STEVIE) is False


@pytest.mark.parametrize('line,title', [
    ('', STEVIE),
    (None, STEVIE),
    (STEVIE, ''),
    (STEVIE, None),
    ('...', STEVIE),
    (123, STEVIE),          # non-string: fail-open, keep the line
    (STEVIE, ['not', 'a', 'string']),
])
def test_restates_title_fails_open(line, title):
    assert restates_title(line, title) is False
