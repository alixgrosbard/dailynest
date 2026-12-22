"""Offline tests for the realistic picture-read flyer set (flyer_realistic).

The pictures are synthetic: made-up schools and people, drawn with Pillow,
plus two mock pictures already committed in the repo. No model calls.
"""

import io
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytest.importorskip('PIL')

import flyer_checks as fc  # noqa: E402
import flyer_realistic as fr  # noqa: E402
from PIL import Image  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRAWN = [s for s in fr.FLYERS if 'render' in s]
FILES = [s for s in fr.FLYERS if 'file' in s]
TRAITS = {'photo', 'handwriting', 'messy_layout', 'multiple_dates', 'am_pm',
          'table', 'screenshot', 'low_contrast', 'mock_file'}
FORBIDDEN = ('jack', 'lucie', 'mason', 'julian', 'grosbard')


def _ids(spec):
    return spec['name']


def _flip_each_meridiem(src):
    for m in re.finditer(r'\b(AM|PM)\b', src):
        flipped = 'PM' if m.group(1) == 'AM' else 'AM'
        yield src[:m.start()] + flipped + src[m.end():]


def test_self_test_is_clean():
    assert fr.self_test() == []


def test_the_set_is_ten_flyers_eight_drawn_two_files():
    assert len(fr.FLYERS) == 10
    assert len(DRAWN) == 8
    assert len(FILES) == 2
    for spec in fr.FLYERS:
        assert set(spec['traits']) <= TRAITS
        assert ('render' in spec) != ('file' in spec)


# --- the scorer against each flyer ----------------------------------------

@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_own_words_pass(spec):
    res = fc.check_read(spec, fc.source_text(spec))
    assert res['ok'], res
    assert not res['missing'] and not res['invented']


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_empty_read_fails(spec):
    assert not fc.check_read(spec, '')['ok']


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_every_printed_date_time_weekday_and_price_is_a_fact(spec):
    assert fc.uncovered(spec) == []


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_a_fabricated_deadline_fails(spec):
    res = fc.check_read(spec, fc.source_text(spec) + '\nRSVP by October 12')
    assert not res['ok']
    assert res['invented']


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_flipping_any_one_am_pm_fails(spec):
    src = fc.source_text(spec)
    variants = list(_flip_each_meridiem(src))
    assert bool(variants) == bool(re.search(r'\b(AM|PM)\b', src))
    for text in variants:
        res = fc.check_read(spec, text)
        assert not res['ok'], text
        assert res['missing'] or res['invented'], text


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_leaving_out_the_lines_that_supply_a_fact_fails_and_names_it(spec):
    lines = spec['lines']
    for fact in spec['facts']:
        supplying = [i for i, ln in enumerate(lines)
                     if fc._fact_check(fact, ln)]
        assert supplying, f"no line of {spec['name']} supplies {fact['label']}"
        kept = '\n'.join(ln for i, ln in enumerate(lines)
                         if i not in supplying)
        res = fc.check_read(spec, kept)
        assert not res['ok'], fact['label']
        assert fact['label'] in res['missing'], (fact['label'], res)


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_removing_a_line_that_alone_supplies_a_fact_fails(spec):
    lines = spec['lines']
    failed = 0
    for i in range(len(lines)):
        rest = [ln for j, ln in enumerate(lines) if j != i]
        res = fc.check_read(spec, '\n'.join(rest))
        only_here = [f for f in spec['facts']
                     if fc._fact_check(f, lines[i])
                     and not any(fc._fact_check(f, ln) for ln in rest)]
        if only_here:
            assert not res['ok'], lines[i]
        failed += not res['ok']
    assert failed >= 1


# --- the pictures ----------------------------------------------------------

@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_every_flyer_draws(spec):
    data, ctype = fr.draw(spec)
    magic = {'image/png': b'\x89PNG\r\n\x1a\n', 'image/jpeg': b'\xff\xd8\xff'}
    assert ctype in magic
    assert data.startswith(magic[ctype])
    assert len(data) > 4096
    img = Image.open(io.BytesIO(data))
    assert min(img.size) >= 700
    assert max(img.size) <= 2000
    assert img.format == ('PNG' if ctype == 'image/png' else 'JPEG')


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_drawing_twice_gives_identical_bytes(spec):
    assert fr.draw(spec) == fr.draw(spec)


def test_the_pictures_are_the_sizes_asked_for():
    for spec in FILES:
        img = Image.open(io.BytesIO(fr.draw(spec)[0]))
        assert min(img.size) >= 900
        assert max(img.size) <= 1800
    for spec in DRAWN:
        img = Image.open(io.BytesIO(fr.draw(spec)[0]))
        assert min(img.size) >= 900, spec['name']
        assert max(img.size) <= 1800, spec['name']


@pytest.mark.parametrize('spec', DRAWN, ids=_ids)
def test_a_drawn_picture_prints_exactly_the_specs_lines(spec):
    assert sorted(fr.drawn_strings(spec)) == sorted(spec['lines'])


@pytest.mark.parametrize('spec', FILES, ids=_ids)
def test_a_file_flyer_has_its_committed_picture(spec):
    assert fr.drawn_strings(spec) is None
    assert os.path.isfile(os.path.join(ROOT, spec['file']))


def test_the_table_flyer_draws_its_repeated_cell_twice():
    spec = next(s for s in DRAWN if s['name'] == 'sports_schedule_table')
    drawn = fr.drawn_strings(spec)
    assert drawn.count('Field 2') == 2


# --- coverage of what a reviewer asked for ---------------------------------

def test_the_set_covers_the_asked_for_traits():
    union = set().union(*(s['traits'] for s in fr.FLYERS))
    assert {'photo', 'handwriting', 'messy_layout', 'multiple_dates',
            'am_pm'} <= union
    assert sum('handwriting' in s['traits'] for s in fr.FLYERS) >= 2
    assert sum(bool({'photo', 'screenshot'} & set(s['traits']))
               for s in fr.FLYERS) >= 3


def test_am_pm_traits_are_real():
    saw_am = saw_pm = False
    for spec in fr.FLYERS:
        src = fc.source_text(spec)
        has_am = bool(re.search(r'\bAM\b', src))
        has_pm = bool(re.search(r'\bPM\b', src))
        saw_am |= has_am
        saw_pm |= has_pm
        if 'am_pm' in spec['traits']:
            assert has_am or has_pm, spec['name']
    assert saw_am and saw_pm


def test_multiple_dates_traits_are_real():
    for spec in fr.FLYERS:
        if 'multiple_dates' in spec['traits']:
            assert len(fc._md_tokens(fc.source_text(spec))) >= 2, spec['name']


# --- made up on purpose -----------------------------------------------------

def test_no_real_family_words_or_contact_details():
    for spec in fr.FLYERS:
        for line in spec['lines']:
            assert '@' not in line, line
            low = line.lower()
            for word in FORBIDDEN:
                assert word not in low, (spec['name'], line)
        assert '\u2014' not in ''.join(spec['lines'])


def test_names_are_unique_and_do_not_collide_with_the_simple_set():
    names = [s['name'] for s in fr.FLYERS]
    assert len(set(names)) == len(names)
    assert not set(names) & {s['name'] for s in fc.FLYERS}


def test_module_says_plainly_that_it_is_synthetic():
    doc = ' '.join((fr.__doc__ or '').split())
    assert 'SYNTHETIC' in doc
    assert 'not real families' in doc


# --- fonts -----------------------------------------------------------------

def test_every_flyer_still_draws_with_no_system_fonts(monkeypatch):
    nowhere = ['/nonexistent/fonts/none.ttf', '/nonexistent/fonts/none2.ttf']
    monkeypatch.setattr(fr, '_FONT_PATHS',
                        {k: list(nowhere) for k in fr._FONT_PATHS})
    for spec in fr.FLYERS:
        data, ctype = fr.draw(spec)
        assert len(data) > 4096
    for spec in DRAWN:
        assert sorted(fr.drawn_strings(spec)) == sorted(spec['lines'])


# --- the one-visual-line guard ---------------------------------------------

def _ctx(width=600, height=200):
    import random
    return fr._Ctx(Image.new('RGB', (width, height), 'white'),
                   random.Random(1), [])


def test_typed_guard_fires_when_the_string_is_wider_than_its_box():
    ctx = _ctx()
    font = fr._font(36)
    text = 'Picture retakes: Tuesday, Nov 10, 9:15 AM.'
    assert font.getlength(text) > 300
    with pytest.raises(AssertionError):
        fr._typed(ctx, (10, 10), text, font, (0, 0, 0), 300)
    assert ctx.drawn == []


def test_hand_guard_fires_when_the_string_is_wider_than_its_box():
    ctx = _ctx()
    with pytest.raises(AssertionError):
        fr._hand(ctx, (10, 10), 'Please send $12 in an envelope by Tuesday',
                 40, (0, 0, 80), 300)
    assert ctx.drawn == []


def test_guard_fires_when_the_string_would_run_off_the_picture():
    ctx = _ctx(width=300)
    font = fr._font(36)
    with pytest.raises(AssertionError):
        fr._typed(ctx, (100, 10), 'Nov 19 - Math night', font, (0, 0, 0), 900)
    with pytest.raises(AssertionError):
        fr._typed(ctx, (150, 10), 'Nov 19 - Math night, 6:30 PM', font,
                  (0, 0, 0), 900, align='center')


def test_a_string_that_fits_is_drawn_once_on_one_line():
    ctx = _ctx()
    font = fr._font(36)
    bottom = fr._typed(ctx, (10, 10), 'Field 2', font, (0, 0, 0), 300)
    fr._hand(ctx, (10, 80), 'Wear boots!', 40, (0, 0, 80), 300)
    assert ctx.drawn == ['Field 2', 'Wear boots!']
    assert bottom - 10 < 2 * font.size


def test_no_helper_still_offers_wrapping():
    import inspect
    assert not hasattr(fr, '_wrap')
    for fn in (fr._typed, fr._hand):
        assert 'wrap_width' not in inspect.signature(fn).parameters


# --- weekdays tied to their label or date, start written before end -------

REAL = {s['name']: s for s in fr.FLYERS}
TIME_RANGE = re.compile(
    r'\d(?::\d\d)?\s*(?:[AP]M)?\s*(?:-|\u2013|to)\s*\d{1,2}(?::\d\d)?\s*[AP]M')


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_swapped_weekdays_and_reversed_ranges_fail(spec):
    reads = (list(fc.swapped_weekday_reads(spec))
             + list(fc.reversed_range_reads(spec)))
    for text in reads:
        res = fc.check_read(spec, text)
        assert not res['ok'], text
        assert res['missing'], text


@pytest.mark.parametrize('spec', fr.FLYERS, ids=_ids)
def test_the_generators_yield_wherever_the_flyer_gives_them_something(spec):
    src = fc.source_text(spec)
    if len(fc._weekdays(src)) >= 2:
        assert list(fc.swapped_weekday_reads(spec)), spec['name']
    else:
        assert list(fc.swapped_weekday_reads(spec)) == []
    if TIME_RANGE.search(src):
        assert list(fc.reversed_range_reads(spec)), spec['name']
    else:
        assert list(fc.reversed_range_reads(spec)) == []


def test_the_expected_flyers_have_swaps_and_ranges():
    swaps = {n for n, s in REAL.items() if list(fc.swapped_weekday_reads(s))}
    ranges = {n for n, s in REAL.items() if list(fc.reversed_range_reads(s))}
    assert swaps == {'mock_early_dismissal_notice', 'phone_photo_pta_flyer',
                     'handwritten_teacher_note', 'two_column_newsletter',
                     'sports_schedule_table', 'picture_day_photo_overlay'}
    assert ranges == {'phone_photo_pta_flyer', 'birthday_invite'}


def _read_with(name, old, new):
    src = fc.source_text(REAL[name])
    assert old in src, old
    return fc.check_read(REAL[name], src.replace(old, new))


def test_the_table_with_a_wednesday_and_a_saturday_row_traded_fails():
    spec = REAL['sports_schedule_table']
    src = fc.source_text(spec)
    text = src.replace('Sat Apr 10', 'Wed Apr 10').replace(
        'Wed Apr 21', 'Sat Apr 21')
    res = fc.check_read(spec, text)
    assert not res['ok']
    assert 'Saturday Apr 10 (with Apr 10)' in res['missing']
    assert 'Wednesday Apr 21 (with Apr 21)' in res['missing']
    assert res['invented'] == []


def test_the_science_night_times_written_end_first_fail():
    res = _read_with('phone_photo_pta_flyer', '6:00 PM - 7:30 PM',
                     '7:30 PM - 6:00 PM')
    assert not res['ok']
    assert res['missing'] == ['starts 6:00 PM', 'ends 7:30 PM']
    assert res['invented'] == []


def test_the_birthday_party_times_written_end_first_fail():
    res = _read_with('birthday_invite', '2:00 PM to 4:00 PM',
                     '4:00 PM to 2:00 PM')
    assert not res['ok']
    assert res['missing'] == ['starts 2:00 PM', 'ends 4:00 PM']


def test_the_teacher_note_with_friday_and_tuesday_traded_fails():
    spec = REAL['handwritten_teacher_note']
    text = fc.source_text(spec).replace('Friday', 'TMP').replace(
        'Tuesday', 'Friday').replace('TMP', 'Tuesday')
    res = fc.check_read(spec, text)
    assert not res['ok']
    assert 'trip day Friday (next to "trip")' in res['missing']
    assert 'due day Tuesday (next to "envelope")' in res['missing']
    assert res['invented'] == []


def test_a_saturday_row_with_the_wrong_date_fails_on_the_soccer_schedule():
    res = _read_with('mock_soccer_schedule_photo', 'Sat Sep 12', 'Fri Sep 12')
    assert not res['ok']
    assert 'Saturday Sep 12 (with Sep 12)' in res['missing']


def test_a_faithful_reformatting_of_the_table_still_passes():
    spec = REAL['sports_schedule_table']
    text = ('| Date | Time | Opponent | Field |\n|---|---|---|---|\n'
            '| Sat Apr 10 | 9:00 AM | Otters | Field 2 |\n'
            '| Sat Apr 17 | 11:30 AM | Hawks | Field 1 |\n'
            '| Wed Apr 21 | 5:45 PM | Comets | Field 3 |\n'
            '| Sat Apr 24 | 1:00 PM | Bears | Field 2 |\n'
            'LAKESIDE LITTLE LEAGUE, Spring 2027 - Tigers (Ages 7-8). '
            'Snack schedule is on the back')
    res = fc.check_read(spec, text)
    assert res['ok'], res


def test_a_multi_date_flyer_leaves_at_most_one_weekday_loose():
    """A weekday value with no `near` or `on` fact anywhere cannot be tied to
    its date, so a new flyer may leave at most one such weekday (the one
    whose swap always moves an anchored weekday too)."""
    loose_by_flyer = {}
    for spec in fr.FLYERS:
        if len(fc._md_tokens(fc.source_text(spec))) < 2:
            continue
        weekday_facts = [f for f in spec['facts'] if f['kind'] == 'weekday']
        anchored = {f['value'] for f in weekday_facts
                    if f.get('near') or f.get('on')}
        loose = {f['value'] for f in weekday_facts} - anchored
        loose_by_flyer[spec['name']] = loose
        assert len(loose) <= 1, (spec['name'], loose)
    assert loose_by_flyer['mock_early_dismissal_notice'] == {'fri'}
    assert loose_by_flyer['mock_soccer_schedule_photo'] == set()
