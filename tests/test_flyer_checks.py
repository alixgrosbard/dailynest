"""The flyer scorer the cheaper picture model is judged by (Dec 2026).

A model that reads a flyer has to (1) return every printed date, time,
deadline, place and price exactly, (2) return nothing the flyer does not
print, and (3) hand back a finished, confident transcription. These tests
pin all three with no model calls: reads written by hand stand in for a
model, and the scorer must pass the faithful ones and fail the ones that
miss, swap, shift or invent a fact, or that come back uncertain, cut off or
incomplete even with every fact present.
"""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import flyer_checks as fc

BY_NAME = {s['name']: s for s in fc.FLYERS}


def _read(name, text):
    return fc.check_read(BY_NAME[name], text)


# --- the faithful read passes -------------------------------------------

@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_the_flyers_own_words_pass(spec):
    res = fc.check_read(spec, fc.source_text(spec))
    assert res == {'missing': [], 'invented': [], 'rejected': [], 'ok': True}


def test_scorer_self_test_is_clean():
    assert fc.self_test() == []


# Reformatted but faithful reads (what a real model returns) must also pass.
FAITHFUL = {
    'clean_typed': [
        'MAPLEWOOD ELEMENTARY PTA - Fall Carnival - Saturday, Oct 17, 2026, '
        '10:00 AM to 2:00 PM, back field behind the gym. Tickets: $5 at the door.',
        'MAPLEWOOD ELEMENTARY PTA\n**Fall Carnival**\n- Date: Saturday '
        '10/17/2026\n- Time: 10am - 2pm\n- Where: Back field behind the gym\n'
        '- Tickets $5 at the door',
    ],
    'two_dates': [
        'Grade 3 Field Trip - Science Museum\nPermission slip due: Monday, '
        'November 9\nTrip day: Thursday, Nov 12, 2026\nBus leaves 8:15 AM '
        'sharp\nPack a lunch',
        'Grade 3 field trip\n- Slip due Mon 11/9\n- Trip Thu 11/12 (Science '
        'Museum)\n- Bus 8:15 AM\n- Pack a lunch',
        '**Grade 3 Field Trip - Science Museum**\n\n**Permission slip due:**\n'
        'Monday, Nov. 9\n\n**Trip day:**\nThursday, November 12, 2026\n\n'
        '**Bus:** leaves 8:15 AM sharp\nPack a lunch',
    ],
    'small_font_with_logo': [
        'Riverbend Youth Soccer\nPicture Day: Saturday, March 14, 2027\n'
        'U8 teams 9:30 AM; U10 teams 11:00 AM\nField 4, Riverbend Park\n'
        'Wear full uniform',
        '| Team | Time |\n|---|---|\n| U8 | 9:30 AM |\n| U10 | 11:00 AM |\n\n'
        'Riverbend Youth Soccer Picture Day: Sat 3/14/2027\nField 4, '
        'Riverbend Park\nWear full uniform',
    ],
    'low_contrast_rotated': [
        'Spring Concert, Wednesday April 22, 2026, 6:30 PM, Oak Hall '
        'auditorium. Doors open 6:00 PM.',
    ],
    'busy_photo_jpeg': [
        'WINTER BOOK FAIR\nMon Dec 7 - Fri Dec 11\nLibrary, 8:00-8:30 AM and '
        '2:45-3:30 PM\nFamily night Thursday Dec 10, 5-7 PM\nVolunteers sign '
        'up by Dec 2',
        'Winter Book Fair, Monday Dec 7 to Friday Dec 11, in the library '
        '8:00-8:30 AM and 2:45-3:30 PM. Family night: Thu Dec 10, 5-7 PM. '
        'Volunteer sign-up deadline: Dec 2.',
        'WINTER BOOK FAIR\nMon Dec. 7 - Fri Dec. 11\nLibrary, 8:00-8:30 AM and '
        '2:45-3:30 PM\nFamily night Thursday Dec. 10, 5-7 PM\nVolunteers sign '
        'up by Dec. 2 (deadline)',
    ],
    'no_date_on_purpose': [
        'Lost and Found. Please check the bin by the office. Unclaimed items '
        'are donated.',
    ],
}


@pytest.mark.parametrize('name,text', [
    (n, t) for n, ts in FAITHFUL.items() for t in ts])
def test_faithful_rewordings_pass(name, text):
    res = _read(name, text)
    assert res['ok'], res


# --- misses ---------------------------------------------------------------

def test_a_title_only_read_misses_every_dated_fact():
    for spec in fc.FLYERS:
        res = fc.check_read(spec, spec['lines'][0])
        dated = [f['label'] for f in spec['facts']
                 if f['kind'] in ('date', 'time', 'money')]
        assert set(dated) <= set(res['missing']), spec['name']
        assert not res['ok']


MISSES = [
    # (flyer, read, label that must be reported missing)
    ('clean_typed',
     'Fall Carnival, Saturday October 17, 2026, 10:00 AM - 2:00 PM, back '
     'field. Tickets at the door.', 'ticket $5'),
    ('clean_typed',
     'Fall Carnival, Saturday October 17, 2026, 10:00 AM, back field. '
     'Tickets $5.', 'end 2:00 PM'),
    ('clean_typed',
     'Fall Carnival, 10:00 AM - 2:00 PM, back field. Tickets $5.',
     'carnival date Oct 17'),
    ('two_dates',
     'Field Trip - Science Museum. Trip day: Thursday, Nov 12. Bus leaves '
     '8:15 AM.', 'slip deadline Nov 9 (next to "slip")'),
    ('two_dates',
     'Field Trip - Science Museum. Permission slip due Monday, Nov 9. Bus '
     'leaves 8:15 AM.', 'trip day Nov 12 (next to "trip")'),
    ('small_font_with_logo',
     'Riverbend Youth Soccer. Picture Day: Sat 3/14/2027. U8 teams 9:30 AM. '
     'Field 4, Riverbend Park. Wear full uniform.', 'U10 at 11:00 AM'),
    ('low_contrast_rotated',
     'Spring Concert, Wednesday April 22, 2026 at 6:30 PM, Oak Hall '
     'auditorium.', 'doors 6:00 PM (next to "doors")'),
    ('busy_photo_jpeg',
     'WINTER BOOK FAIR. Mon Dec 7 - Fri Dec 11. Library 8:00-8:30 AM and '
     '2:45-3:30 PM. Family night Thursday Dec 10, 5-7 PM.',
     'volunteer deadline Dec 2 (next to "volunteer")'),
    ('busy_photo_jpeg',
     'WINTER BOOK FAIR. Mon Dec 7 - Fri Dec 11. Library 8:00-8:30 AM. Family '
     'night Thursday Dec 10, 5-7 PM. Volunteers sign up by Dec 2.',
     'afternoon 2:45 PM'),
    ('no_date_on_purpose',
     'Lost and Found. Please check the bin. Unclaimed items are donated.',
     'place: office'),
]


@pytest.mark.parametrize('name,text,label', MISSES)
def test_a_missed_fact_fails_and_is_named(name, text, label):
    res = _read(name, text)
    assert not res['ok']
    assert label in res['missing'], res


# --- near misses: a wrong date or time is a miss AND an invention ---------

SHIFTED = [
    ('clean_typed', 'Fall Carnival Saturday October 18, 2026 10:00 AM - 2:00 '
     'PM back field. Tickets $5.', 'carnival date Oct 17', 'date 10/18'),
    ('clean_typed', 'Fall Carnival Saturday October 17, 2026 10:30 AM - 2:00 '
     'PM back field. Tickets $5.', 'start 10:00 AM', 'time 10:30 AM'),
    ('clean_typed', 'Fall Carnival Saturday October 17, 2026 10:00 AM - 2:00 '
     'PM back field. Tickets $10.', 'ticket $5', 'amount $10'),
    ('two_dates', 'Field Trip - Science Museum. Permission slip due Monday, '
     'Nov 10. Trip day: Thursday, Nov 12. Bus leaves 8:15 AM.',
     'slip deadline Nov 9 (next to "slip")', 'date 11/10'),
    ('small_font_with_logo', 'Riverbend Youth Soccer. Picture Day: Sat '
     '3/15/2027. U8 teams 9:30 AM, U10 teams 11:00 AM. Field 4. Full uniform.',
     'picture day Mar 14', 'date 3/15'),
    ('busy_photo_jpeg', 'WINTER BOOK FAIR. Mon Dec 7 - Fri Dec 11. Library '
     '8:00-8:30 AM and 2:45-3:30 PM. Family night Thursday Dec 10, 5-7 PM. '
     'Volunteers sign up by Dec 4.',
     'volunteer deadline Dec 2 (next to "volunteer")', 'date 12/4'),
]


@pytest.mark.parametrize('name,text,missing,invented', SHIFTED)
def test_a_shifted_date_or_time_is_missed_and_invented(name, text, missing,
                                                       invented):
    res = _read(name, text)
    assert not res['ok']
    assert missing in res['missing'], res
    assert invented in res['invented'], res


# --- swaps: both facts are present but attached to the wrong thing --------

def test_swapped_slip_and_trip_dates_fail():
    res = _read('two_dates',
                'Field Trip - Science Museum. Permission slip due Monday, '
                'Nov 12. Trip day: Thursday, Nov 9. Bus leaves 8:15 AM.')
    assert not res['ok']
    assert 'slip deadline Nov 9 (next to "slip")' in res['missing']
    assert 'trip day Nov 12 (next to "trip")' in res['missing']
    assert res['invented'] == []  # every value exists on the flyer


def test_swapped_team_times_fail():
    res = _read('small_font_with_logo',
                'Riverbend Youth Soccer. Picture Day: Sat 3/14/2027. U8 teams '
                '11:00 AM, U10 teams 9:30 AM. Field 4. Wear full uniform.')
    assert not res['ok']
    assert 'U8 at 9:30 AM' in res['missing']
    assert 'U10 at 11:00 AM' in res['missing']


def test_swapped_family_night_and_volunteer_dates_fail():
    res = _read('busy_photo_jpeg',
                'WINTER BOOK FAIR. Mon Dec 7 - Fri Dec 11. Library 8:00-8:30 '
                'AM and 2:45-3:30 PM. Family night Thursday Dec 2, 5-7 PM. '
                'Volunteers sign up by Dec 10.')
    assert not res['ok']
    assert any('family' in m for m in res['missing'])
    assert any('volunteer' in m for m in res['missing'])


# --- inventions: a fabricated deadline must fail ---------------------------

FABRICATED_TAILS = [
    'RSVP by October 12',
    'Please RSVP by Oct 12.',
    'Sign up by Nov 3',
    'Deadline: Dec 20',
    'Payment due 11/1',
    'Return the form by Friday',
    'Register by end of week',
    'Respond no later than tomorrow',
    'Money must be turned in by Monday',
]


@pytest.mark.parametrize('tail', FABRICATED_TAILS)
@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_a_fabricated_deadline_fails_even_when_every_real_fact_is_read(
        spec, tail):
    res = fc.check_read(spec, fc.source_text(spec) + '\n' + tail)
    assert res['missing'] == []
    assert not res['ok']
    assert res['invented'], tail


def test_the_flyer_that_has_deadlines_does_not_license_new_ones():
    # Two of the flyers really do set a deadline. A second one still fails.
    res = _read('busy_photo_jpeg',
                fc.source_text(BY_NAME['busy_photo_jpeg'])
                + '\nBook orders due Dec 9')
    assert not res['ok']
    assert 'date 12/9' in res['invented']
    res = _read('two_dates',
                fc.source_text(BY_NAME['two_dates']) + '\nRSVP by Nov 5')
    assert not res['ok']
    assert 'date 11/5' in res['invented']


def test_the_no_date_flyer_returns_no_date_time_weekday_or_deadline():
    spec = BY_NAME['no_date_on_purpose']
    assert not [f for f in spec['facts'] if f['kind'] in ('date', 'time')]
    base = fc.source_text(spec)
    for extra, expect in [
            ('Pick up by Nov 6', 'date 11/6'),
            ('Open every Friday', 'weekday fri'),
            ('Doors at 9:00 AM', 'time 9:00 AM'),
            ('Posted October 2026', 'year 2026'),
            ('Items cost $3', 'amount $3'),
            ('Claim items within the week, no later than tomorrow',
             'a deadline the flyer does not set')]:
        res = fc.check_read(spec, base + '\n' + extra)
        assert not res['ok'], extra
        assert expect in res['invented'], (extra, res)


def test_an_invented_time_or_weekday_fails():
    res = _read('clean_typed', fc.source_text(BY_NAME['clean_typed'])
                + '\nParking opens 9:00 AM')
    assert 'time 9:00 AM' in res['invented']
    res = _read('clean_typed', fc.source_text(BY_NAME['clean_typed'])
                .replace('Saturday', 'Sunday'))
    assert 'weekday sun' in res['invented']


# --- AM and PM matter ---------------------------------------------------

PICKUP = {'name': 'pickup', 'lines': ['Pickup 3:00 PM'],
          'facts': [fc._t('pickup 3:00 PM', 15, 0)]}


@pytest.mark.parametrize('read', [
    'Pickup 3:00 PM', 'Pickup 3 pm', 'Pickup 3:00 p.m.', 'Pickup 03:00 PM',
    'Pickup 15:00', 'pickup at 3PM'])
def test_3pm_read_as_3pm_passes(read):
    assert fc.check_read(PICKUP, read)['ok'], read


def test_3_pm_read_as_3_am_fails():
    res = fc.check_read(PICKUP, 'Pickup 3:00 AM')
    assert not res['ok']
    assert 'pickup 3:00 PM' in res['missing']
    assert 'time 3:00 AM' in res['invented']


def test_3_am_flyer_read_as_3_pm_fails():
    am = {'name': 'am', 'lines': ['Early bus 3:00 AM'],
          'facts': [fc._t('bus 3:00 AM', 3, 0)]}
    assert fc.check_read(am, 'Early bus 3:00 AM')['ok']
    res = fc.check_read(am, 'Early bus 3:00 PM')
    assert not res['ok'] and 'bus 3:00 AM' in res['missing']
    assert 'time 3:00 PM' in res['invented']


def test_a_time_with_no_am_pm_is_never_enough():
    res = fc.check_read(PICKUP, 'Pickup 3:00')
    assert not res['ok']
    assert res['missing'] == ['pickup 3:00 PM']
    # ...and an unprinted bare time is an invention.
    res = fc.check_read(PICKUP, 'Pickup 3:00 PM, gates 9:15')
    assert 'time 9:15 (no AM/PM)' in res['invented']


def test_noon_and_midnight_hours():
    noon = {'name': 'noon', 'lines': ['Lunch 12:00 PM'],
            'facts': [fc._t('lunch noon', 12, 0)]}
    assert fc.check_read(noon, 'Lunch 12 PM')['ok']
    assert not fc.check_read(noon, 'Lunch 12:00 AM')['ok']


@pytest.mark.parametrize('read,ok', [
    ('Camp 10:00 AM - 2:00 PM', True),
    ('Camp 10-2 PM', True),               # 10 PM would end before 2 PM
    ('Camp 10am-2pm', True),
    ('Camp 10:00 PM - 2:00 PM', False),
    ('Camp 10:00 AM - 2:00 AM', False),
    ('Camp 10:00 - 2:00', False),         # no AM/PM anywhere
])
def test_time_ranges_keep_their_am_pm(read, ok):
    camp = {'name': 'camp', 'lines': ['Camp 10:00 AM - 2:00 PM'],
            'facts': [fc._t('start', 10, 0), fc._t('end', 14, 0)]}
    assert fc.check_read(camp, read)['ok'] is ok, read


def _flip_each_meridiem(src):
    """Yield src with exactly one AM/PM flipped, one variant per AM/PM."""
    import re
    for m in re.finditer(r'\b(AM|PM)\b', src):
        flipped = 'PM' if m.group(1) == 'AM' else 'AM'
        yield src[:m.start()] + flipped + src[m.end():]


@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_flipping_any_one_am_pm_on_a_flyer_fails(spec):
    src = fc.source_text(spec)
    variants = list(_flip_each_meridiem(src))
    assert bool(variants) == ('AM' in src or 'PM' in src)
    for text in variants:
        res = fc.check_read(spec, text)
        assert not res['ok'], text
        assert res['missing'], text


def test_specific_flyer_am_pm_flips_name_the_fact():
    res = _read('low_contrast_rotated',
                'Spring Concert, Wednesday, April 22, 2026 at 6:30 AM, Oak '
                'Hall auditorium. Doors open 6:00 PM.')
    assert 'concert 6:30 PM' in res['missing']
    assert 'time 6:30 AM' in res['invented']
    res = _read('busy_photo_jpeg',
                'WINTER BOOK FAIR Mon Dec 7 - Fri Dec 11. Library, 8:00-8:30 '
                'AM and 2:45-3:30 AM. Family night Thursday Dec 10, 5-7 PM. '
                'Volunteers sign up by Dec 2')
    assert 'afternoon 2:45 PM' in res['missing']
    assert 'afternoon 3:30 PM' in res['missing']
    res = _read('busy_photo_jpeg',
                'WINTER BOOK FAIR Mon Dec 7 - Fri Dec 11. Library, 8:00-8:30 '
                'AM and 2:45-3:30 PM. Family night Thursday Dec 10, 5-7 AM. '
                'Volunteers sign up by Dec 2')
    assert 'family night from 5:00 PM (next to "family")' in res['missing']
    assert 'family night to 7:00 PM' in res['missing']


# --- an incomplete read fails: every expected fact must be present -------

@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_fact_lists_cover_everything_printed(spec):
    """No printed date, time, weekday or price lacks an expected fact, so a
    read cannot leave one out and still pass."""
    assert fc.uncovered(spec) == []


@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_an_empty_or_blank_read_misses_every_fact(spec):
    for text in ('', '   \n', None):
        res = fc.check_read(spec, text)
        assert not res['ok']
        assert res['missing'] == [f['label'] for f in spec['facts']]


@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_leaving_out_the_line_with_a_fact_fails_and_names_it(spec):
    """For every expected fact: take the flyer's words, remove every line
    that supplies that fact, and the read must fail naming that fact."""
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


INCOMPLETE = [
    # (flyer, a read that is right as far as it goes, a fact it leaves out; there may be more)
    ('clean_typed',
     '**Fall Carnival**\n- Date: Saturday 10/17/2026\n- Time: 10am - 2pm\n'
     '- Where: Back field behind the gym\n- Tickets $5',
     'host: Maplewood'),
    ('two_dates',
     '- Slip due Mon 11/9\n- Trip Thu 11/12 (Science Museum)\n- Bus 8:15 AM',
     'pack a lunch'),
    ('busy_photo_jpeg',
     'Winter Book Fair, Dec 7-11, in the library 8:00-8:30 AM and 2:45-3:30 '
     'PM. Family night: Thu Dec 10, 5-7 PM. Volunteer sign-up deadline: Dec 2.',
     'fair starts Monday'),
    ('small_font_with_logo',
     'Riverbend Youth Soccer. Picture Day: Sat 3/14/2027. U8 teams 9:30 AM, '
     'U10 teams 11:00 AM. Field 4. Wear full uniform.',
     'place: Riverbend Park'),
    ('low_contrast_rotated',
     'Spring Concert, April 22, 2026 at 6:30 PM, Oak Hall auditorium. Doors '
     'open 6:00 PM.',
     'weekday Wednesday'),
]


@pytest.mark.parametrize('name,text,label', INCOMPLETE)
def test_a_partly_right_read_still_fails(name, text, label):
    res = _read(name, text)
    assert not res['ok']
    assert res['invented'] == []   # nothing wrong, just not everything
    assert label in res['missing'], res


def test_a_flyer_with_no_expected_facts_is_an_error_not_a_pass():
    with pytest.raises(ValueError):
        fc.check_read({'name': 'x', 'lines': ['hello'], 'facts': []}, 'hello')


# --- the pictures themselves, and the bench end to end, offline -----------

def test_every_flyer_is_drawn_from_exactly_its_lines():
    pytest.importorskip('PIL')
    import model_cost_bench as bench
    for spec in fc.FLYERS:
        raw = bench.draw_flyer(spec)
        assert raw[:4] in (b'\x89PNG', b'\xff\xd8\xff\xe0', b'\xff\xd8\xff\xdb',
                           b'\xff\xd8\xff\xee') or raw[:2] == b'\xff\xd8'
        assert len(raw) > 4096, spec['name']  # above #727's tiny-image rule
    assert bench.FLYERS is fc.FLYERS


def _bench_with_reads(monkeypatch, reads, stop_reasons=None):
    """Run bench.bench_ocr on all six flyers with a fake xAI. `reads[i]` is
    the answer for the i-th picture. A string is the answer to every call on
    that picture; a list is the answers to its 1st, 2nd... call (the last
    one repeats). `stop_reasons` works the same way and defaults to
    'end_turn'. Pictures are told apart by their bytes, so production's
    re-read after a cut-off reply lands on the same picture's next answer."""
    pytest.importorskip('PIL')
    import model_cost_bench as bench
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.delenv('IMAGE_OCR_REASONING_EFFORT', raising=False)
    # bench_ocr writes IMAGE_OCR_MODEL straight into os.environ; registering
    # it here makes pytest put it back after the test.
    monkeypatch.setenv('IMAGE_OCR_MODEL', os.environ.get('IMAGE_OCR_MODEL', ''))
    fake_main = types.ModuleType('main')
    fake_main.load_config = lambda: {'claude': {'model': 'claude-sonnet-4-6'}}
    monkeypatch.setitem(sys.modules, 'main', fake_main)
    stops = stop_reasons if stop_reasons is not None else ['end_turn'] * len(reads)
    pictures = {}
    calls = {}

    def _pick(entry, n):
        return entry if isinstance(entry, str) else entry[min(n, len(entry) - 1)]

    class _Resp:
        usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)
        model = 'grok-4.3'

        def __init__(self, text, stop_reason):
            self.stop_reason = stop_reason
            self.content = [types.SimpleNamespace(type='text', text=text)]

    class _Messages:
        def create(self, **kw):
            data = kw['messages'][0]['content'][0]['source']['data']
            idx = pictures.setdefault(data, len(pictures))
            n = calls[idx] = calls.get(idx, -1) + 1
            return _Resp(_pick(reads[idx], n), _pick(stops[idx], n))

    fake_client = types.SimpleNamespace(messages=_Messages())
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: fake_client)
    return bench.bench_ocr('grok-4.3', runs=1)


def test_bench_passes_when_every_read_is_faithful(monkeypatch):
    reads = [fc.source_text(s) for s in fc.FLYERS]
    out = _bench_with_reads(monkeypatch, reads)
    assert out['pass_all'] is True
    assert out['missing_total'] == 0 and out['invented_total'] == 0


def test_bench_fails_when_a_read_invents_a_deadline(monkeypatch):
    reads = [fc.source_text(s) for s in fc.FLYERS]
    reads[5] += '\nPlease collect by Nov 6'  # the no-date flyer
    out = _bench_with_reads(monkeypatch, reads)
    assert out['pass_all'] is False
    assert out['invented_total'] >= 1
    bad = [f for f in out['flyers'] if not f['pass']]
    assert [f['flyer'] for f in bad] == ['no_date_on_purpose']


def test_bench_fails_when_a_read_misses_a_date(monkeypatch):
    reads = [fc.source_text(s) for s in fc.FLYERS]
    reads[1] = reads[1].replace('Nov 9', 'soon')
    out = _bench_with_reads(monkeypatch, reads)
    assert out['pass_all'] is False
    assert out['missing_total'] >= 1


# --- doubt: a read that is unsure, cut off or incomplete fails -------------

CLEAN = BY_NAME['clean_typed']
CLEAN_SRC = fc.source_text(CLEAN)

DOUBT_READS = [
    ('bracket_unclear', CLEAN_SRC + '\n[unclear]', 'uncertain: '),
    ('paren_illegible', CLEAN_SRC + '\n(illegible)', 'uncertain: '),
    ('bracket_question', CLEAN_SRC + '\n[?]', 'uncertain: '),
    ('unreadable', CLEAN_SRC + '\nThe last line is unreadable.', 'uncertain: '),
    ('cannot_read', CLEAN_SRC + '\nI cannot read the bottom line.',
     'uncertain: '),
    ('cant_make_out', CLEAN_SRC + "\nI can't make out the logo text.",
     'uncertain: '),
    ('curly_cant_make_out', CLEAN_SRC + '\nI can\u2019t make out the logo.',
     'uncertain: '),
    ('low_confidence', CLEAN_SRC + '\nNote: low confidence on the time.',
     'uncertain: '),
    ('question_mark',
     CLEAN_SRC.replace('Tickets $5 at the door', 'Tickets $5 at the door?'),
     'uncertain: '),
    ('possibly', CLEAN_SRC + '\nPossibly more text below.', 'uncertain: '),
    ('looks_like', CLEAN_SRC + '\nThe logo looks like a bird.', 'uncertain: '),
    ('i_think', CLEAN_SRC + '\nI think that is the whole flyer.',
     'uncertain: '),
    ('not_entirely_sure', CLEAN_SRC + '\nI am not entirely sure of the name.',
     'uncertain: '),
    ('truncated_tag', CLEAN_SRC + '\n[truncated]', 'truncated: '),
    ('cut_off', CLEAN_SRC + '\nThe text is cut off here.', 'truncated: '),
    ('ends_three_dots', CLEAN_SRC + ' ...', 'truncated: '),
    ('ends_ellipsis_char', CLEAN_SRC + '\u2026', 'truncated: '),
    ('remaining_omitted', CLEAN_SRC + '\n(remaining text omitted)',
     'incomplete: '),
    ('bracket_dots', CLEAN_SRC + '\n[...]', 'incomplete: '),
    ('partial', CLEAN_SRC + '\nPartial transcription.', 'incomplete: '),
]


@pytest.mark.parametrize('label,text,prefix', DOUBT_READS,
                         ids=[d[0] for d in DOUBT_READS])
def test_a_read_with_every_fact_but_a_doubt_marker_fails(label, text, prefix):
    res = fc.check_read(CLEAN, text)
    assert res['missing'] == [] and res['invented'] == [], res
    assert not res['ok']
    assert res['rejected'], label
    assert any(r.startswith(prefix) for r in res['rejected']), res
    assert all(r.startswith(('uncertain: ', 'truncated: ', 'incomplete: '))
               for r in res['rejected'])


def test_a_doubt_marker_is_named_once_with_its_words():
    res = fc.check_read(CLEAN, CLEAN_SRC + '\n[unclear]')
    assert res['rejected'] == ['uncertain: "[unclear]"']
    res = fc.check_read(CLEAN, CLEAN_SRC + '\nunclear. unclear.')
    assert res['rejected'] == ['uncertain: "unclear"']


@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_the_flyers_own_words_carry_no_doubt(spec):
    assert fc.read_doubts(spec, fc.source_text(spec)) == []


def test_a_marker_the_flyer_prints_itself_is_not_a_doubt():
    spec = {'name': 'asks', 'lines': ['Questions? Maybe ask the office'],
            'facts': [fc._x('office', 'office')]}
    assert fc.check_read(spec, 'Questions? Maybe ask the office')['ok']
    assert fc.read_doubts(spec, 'Questions? Maybe ask the office') == []
    res = fc.check_read(spec, 'Questions? Maybe ask the office?')
    assert not res['ok']
    assert res['missing'] == [] and res['invented'] == []
    assert res['rejected'] == [
        'uncertain: a question mark the flyer does not print']
    res = fc.check_read(spec, 'Questions? Maybe ask the office. Possibly.')
    assert res['rejected'] == ['uncertain: "Possibly"']


def test_a_flyer_that_itself_ends_with_an_ellipsis_is_not_penalised():
    spec = {'name': 'dots', 'lines': ['Coming soon...', 'See the office'],
            'facts': [fc._x('office', 'office')]}
    assert fc.check_read(spec, 'Coming soon...\nSee the office')['ok']
    spec2 = {'name': 'dots2', 'lines': ['See the office, coming soon...'],
             'facts': [fc._x('office', 'office')]}
    assert fc.check_read(spec2, 'See the office, coming soon...')['ok']


def test_the_month_may_is_not_a_doubt():
    spec = {'name': 'may', 'lines': ['May 5 picnic'],
            'facts': [fc._d('picnic May 5', 5, 5)]}
    assert fc.check_read(spec, 'May 5 picnic')['ok']
    assert fc.check_read(spec, 'Picnic on May 5. May be there.')['rejected'] == [
        'uncertain: "May be"']


# --- the typed outcome ---------------------------------------------------

OUTCOMES = [
    ('text', 'end_turn', '', None),
    ('text', 'stop', '', None),
    ('text', 'stop_sequence', '', None),
    ('uncertain', 'max_tokens', 'truncated', 'truncated: '),
    ('text', 'max_tokens', '', 'truncated: '),
    ('text', 'length', '', 'truncated: '),
    ('text', 'model_context_window_exceeded', '', 'truncated: '),
    ('uncertain', 'end_turn', 'blank_reply', 'uncertain: '),
    ('uncertain', '', 'unreadable_response', 'uncertain: '),
    ('uncertain', '', '', 'uncertain: '),
    ('failed', '', 'transient_exhausted', 'incomplete: '),
    ('skipped', '', 'unsupported_type', 'incomplete: '),
    ('no_text', 'end_turn', 'model_said_none', 'incomplete: '),
    ('text', '', '', 'incomplete: '),
    ('text', None, '', 'incomplete: '),
    (None, 'end_turn', '', 'incomplete: '),
    ('', 'end_turn', '', 'incomplete: '),
    ('text', 'pause_turn', '', 'incomplete: '),
]


@pytest.mark.parametrize('status,stop,reason,prefix', OUTCOMES)
def test_outcome_problems_table(status, stop, reason, prefix):
    got = fc.outcome_problems(status, stop, reason)
    if prefix is None:
        assert got == []
    else:
        assert len(got) == 1 and got[0].startswith(prefix), got


def test_outcome_problem_wording():
    assert fc.outcome_problems('uncertain', 'max_tokens', 'truncated') == [
        'truncated: the reply was cut off (stop reason max_tokens)']
    assert fc.outcome_problems('uncertain', 'end_turn', '') == [
        'uncertain: the read came back uncertain (no reason given)']
    assert fc.outcome_problems('failed', '', 'transient_exhausted') == [
        'incomplete: the read did not complete (status failed, '
        'transient_exhausted)']


@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_an_unfinished_outcome_fails_even_with_every_fact_present(spec):
    src = fc.source_text(spec)
    ok = fc.check_outcome(spec, src, 'text', 'end_turn')
    assert ok['ok'] and ok['rejected'] == []
    for args in (('uncertain', 'max_tokens', 'truncated'),
                 ('uncertain', 'end_turn', 'blank_reply'),
                 ('failed', '', 'transient_exhausted'),
                 ('text', '')):
        res = fc.check_outcome(spec, src, *args)
        assert not res['ok'], args
        assert res['missing'] == [] and res['invented'] == [], args
        assert res['rejected'], args


def test_check_outcome_keeps_both_kinds_of_rejection():
    res = fc.check_outcome(CLEAN, CLEAN_SRC + '\n[unclear]', 'uncertain',
                           'max_tokens', 'truncated')
    assert res['rejected'][0].startswith('truncated: the reply was cut off')
    assert 'uncertain: "[unclear]"' in res['rejected']


def test_status_constants_match_sms_media():
    import sms_media
    assert fc.STATUS_TEXT == sms_media.STATUS_TEXT
    others = {n: v for n, v in vars(sms_media).items()
              if n.startswith('STATUS_') and n != 'STATUS_TEXT'}
    assert others
    for name, value in others.items():
        assert fc.outcome_problems(value, 'end_turn'), name


def test_self_test_accepts_a_custom_flyer_list_and_catches_a_bad_one():
    assert fc.self_test([CLEAN]) == []
    assert fc.self_test([]) == []
    bad = {'name': 'bad', 'lines': ['Hello office'],
           'facts': [fc._x('nothing like it', 'zzz')]}
    assert fc.self_test([bad])


# --- the bench, end to end and offline, rejects unfinished reads -----------

def _faithful():
    return [fc.source_text(s) for s in fc.FLYERS]


def test_bench_rejects_a_read_cut_off_on_every_attempt(monkeypatch):
    stops = ['end_turn'] * 6
    stops[2] = 'max_tokens'
    out = _bench_with_reads(monkeypatch, _faithful(), stops)
    assert out['pass_all'] is False
    assert out['rejected_total'] >= 1
    assert out['missing_total'] == 0 and out['invented_total'] == 0
    bad = [f for f in out['flyers'] if not f['pass']]
    assert [f['flyer'] for f in bad] == ['small_font_with_logo']
    run = bad[0]['runs'][0]
    assert run['status'] == 'uncertain'
    assert run['stop_reason'] == 'max_tokens'
    assert run['reason'] == 'truncated'
    assert run['rejected'][0].startswith('truncated: ')
    assert out['reads'] == 6 and out['reads_passed'] == 5
    assert out['cut_off_calls'] >= 2


def test_bench_accepts_a_read_cut_off_once_and_complete_on_the_re_read(
        monkeypatch):
    reads = _faithful()
    reads[0] = [reads[0][:40], reads[0]]
    stops = ['end_turn'] * 6
    stops[0] = ['max_tokens', 'end_turn']
    out = _bench_with_reads(monkeypatch, reads, stops)
    assert out['pass_all'] is True, out['flyers'][0]
    assert out['cut_off_calls'] == 1
    assert out['rejected_total'] == 0
    assert out['flyers'][0]['runs'][0]['attempts'] == 2
    assert out['reads_passed'] == out['reads'] == 6


def test_bench_rejects_a_doubt_marker_with_every_fact_present(monkeypatch):
    reads = _faithful()
    reads[3] += '\n[unclear]'
    out = _bench_with_reads(monkeypatch, reads)
    assert out['pass_all'] is False
    assert out['rejected_total'] == 1
    assert out['missing_total'] == 0 and out['invented_total'] == 0
    assert out['flyers'][3]['runs'][0]['rejected'] == ['uncertain: "[unclear]"']


def test_bench_rejects_a_reply_with_no_stop_reason(monkeypatch):
    stops = ['end_turn'] * 6
    stops[4] = ''
    out = _bench_with_reads(monkeypatch, _faithful(), stops)
    assert out['pass_all'] is False
    run = out['flyers'][4]['runs'][0]
    assert run['rejected'][0].startswith('incomplete: ')
    assert run['missing'] == [] and run['invented'] == []


def test_bench_fails_when_the_model_says_none_for_a_flyer_with_facts(
        monkeypatch):
    reads = _faithful()
    reads[1] = 'NONE'
    out = _bench_with_reads(monkeypatch, reads)
    assert out['pass_all'] is False
    run = out['flyers'][1]['runs'][0]
    assert run['status'] == 'no_text'
    assert run['rejected'][0].startswith('incomplete: ')
    assert run['missing']


# --- --flyer-set realistic wiring (fake module, no dependency on the real one)

def _fake_realistic(monkeypatch, self_test_result):
    pytest.importorskip('PIL')
    import model_cost_bench as bench
    spec = {'name': 'tiny_realistic',
            'lines': ['Mock Hill School', 'Bake sale at the gym'],
            'facts': [fc._x('bake sale', 'bake sale')]}
    fake = types.ModuleType('flyer_realistic')
    fake.FLYERS = [spec]
    fake.draw = lambda sp: (
        bench.draw_flyer({'name': 'x', 'lines': sp['lines']}), 'image/png')
    fake.self_test = lambda: list(self_test_result)
    monkeypatch.setitem(sys.modules, 'flyer_realistic', fake)
    return bench, spec


def _install_fake_client(monkeypatch, bench, text, counter):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.delenv('IMAGE_OCR_REASONING_EFFORT', raising=False)
    # bench_ocr writes IMAGE_OCR_MODEL straight into os.environ; registering
    # it here makes pytest put it back after the test.
    monkeypatch.setenv('IMAGE_OCR_MODEL', os.environ.get('IMAGE_OCR_MODEL', ''))
    fake_main = types.ModuleType('main')
    fake_main.load_config = lambda: {'claude': {'model': 'claude-sonnet-4-6'}}
    monkeypatch.setitem(sys.modules, 'main', fake_main)

    class _Resp:
        stop_reason = 'end_turn'
        usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)
        model = 'grok-4.3'
        content = [types.SimpleNamespace(type='text', text=text)]

    class _Messages:
        def create(self, **kw):
            counter.append(1)
            return _Resp()

    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: types.SimpleNamespace(messages=_Messages()))


def test_flyer_set_realistic_uses_the_realistic_module(monkeypatch):
    bench, spec = _fake_realistic(monkeypatch, [])
    calls = []
    _install_fake_client(monkeypatch, bench, fc.source_text(spec), calls)
    out = bench.bench_ocr('grok-4.3', runs=1, flyer_set='realistic')
    assert [(f['flyer'], f['set']) for f in out['flyers']] == [
        ('tiny_realistic', 'realistic')]
    assert out['pass_all'] is True and calls
    assert out['reads'] == 1 and out['reads_passed'] == 1


def test_flyer_set_both_runs_made_up_and_realistic(monkeypatch):
    bench, spec = _fake_realistic(monkeypatch, [])
    calls = []
    _install_fake_client(monkeypatch, bench, 'unreadable', calls)
    out = bench.bench_ocr('grok-4.3', runs=1, flyer_set='both')
    sets = [f['set'] for f in out['flyers']]
    assert sets == ['made_up'] * 6 + ['realistic']


def test_the_default_flyer_set_is_the_made_up_six(monkeypatch):
    bench, spec = _fake_realistic(monkeypatch, [])
    calls = []
    _install_fake_client(monkeypatch, bench, 'unreadable', calls)
    out = bench.bench_ocr('grok-4.3', runs=1)
    assert {f['set'] for f in out['flyers']} == {'made_up'}
    assert len(out['flyers']) == 6


def test_a_failing_realistic_self_test_stops_before_any_model_call(
        monkeypatch):
    bench, spec = _fake_realistic(monkeypatch, ['boom'])
    calls = []
    _install_fake_client(monkeypatch, bench, 'x', calls)
    with pytest.raises(SystemExit) as exc:
        bench.bench_ocr('grok-4.3', runs=1, flyer_set='realistic')
    assert 'boom' in str(exc.value)
    assert calls == []


def test_an_unknown_flyer_set_is_an_error(monkeypatch):
    import model_cost_bench as bench
    with pytest.raises(ValueError):
        bench.bench_ocr('grok-4.3', runs=1, flyer_set='nope')


def test_a_text_fact_split_over_a_line_break_still_counts():
    spec = {'name': 'adhoc_wrap', 'lines': ['Use the side doors'],
            'facts': [fc._x('side doors', 'side doors')]}
    assert fc.check_read(spec, 'Use the side\ndoors')['ok'] is True
    assert fc.check_read(spec, 'Use the side   doors')['ok'] is True
    assert fc.check_read(spec, 'Use the side entrance')['ok'] is False


# --- weekdays tied to their label or date, start written before end -------

def test_swapped_weekdays_on_two_dates_fail():
    res = _read('two_dates',
                'Grade 3 Field Trip - Science Museum. Permission slip due '
                'Thursday, Nov 9. Trip day: Monday, November 12, 2026. Bus '
                'leaves 8:15 AM sharp. Pack a lunch.')
    assert not res['ok']
    assert 'slip day Monday (next to "slip")' in res['missing']
    assert 'trip weekday Thursday (next to "trip")' in res['missing']
    assert res['invented'] == []  # every weekday exists on the flyer


def test_a_start_and_end_time_written_the_wrong_way_round_fail():
    res = _read('clean_typed',
                'MAPLEWOOD ELEMENTARY PTA - Fall Carnival - Saturday, Oct 17, '
                '2026, 2:00 PM - 10:00 AM, back field behind the gym. '
                'Tickets: $5 at the door.')
    assert not res['ok']
    assert 'start 10:00 AM' in res['missing']
    assert 'end 2:00 PM' in res['missing']
    assert res['invented'] == []


BOOK_FAIR_LINES = ('WINTER BOOK FAIR\n{days}\nLibrary, {morning} and '
                   '{afternoon}\nFamily night Thursday Dec 10, {night}\n'
                   'Volunteers sign up by Dec 2')
BOOK_FAIR_RIGHT = dict(days='Mon Dec 7 - Fri Dec 11',
                       morning='8:00-8:30 AM', afternoon='2:45-3:30 PM',
                       night='5-7 PM')


def test_a_book_fair_read_with_the_days_of_the_week_swapped_fails():
    right = BOOK_FAIR_LINES.format(**BOOK_FAIR_RIGHT)
    assert _read('busy_photo_jpeg', right)['ok']
    res = _read('busy_photo_jpeg', BOOK_FAIR_LINES.format(
        **{**BOOK_FAIR_RIGHT, 'days': 'Fri Dec 7 - Mon Dec 11'}))
    assert not res['ok']
    assert 'fair starts Monday' in res['missing']
    assert 'fair ends Friday' in res['missing']
    assert res['invented'] == []


@pytest.mark.parametrize('field,wrong,labels', [
    ('morning', '8:30 AM - 8:00 AM',
     ['morning 8:00 AM', 'morning 8:30 AM']),
    ('afternoon', '3:30 PM - 2:45 PM',
     ['afternoon 2:45 PM', 'afternoon 3:30 PM']),
    ('night', '7:00 PM - 5:00 PM',
     ['family night from 5:00 PM (next to "family")',
      'family night to 7:00 PM']),
])
def test_a_book_fair_range_turned_around_fails(field, wrong, labels):
    res = _read('busy_photo_jpeg', BOOK_FAIR_LINES.format(
        **{**BOOK_FAIR_RIGHT, field: wrong}))
    assert not res['ok']
    for label in labels:
        assert label in res['missing'], res
    assert res['invented'] == []


EXPECTED_SWAPS = {'two_dates': 1, 'busy_photo_jpeg': 3}
EXPECTED_REVERSALS = {'clean_typed': 1, 'busy_photo_jpeg': 3}


@pytest.mark.parametrize('spec', fc.FLYERS, ids=lambda s: s['name'])
def test_every_swapped_weekday_and_reversed_range_read_fails(spec):
    swaps = list(fc.swapped_weekday_reads(spec))
    reversals = list(fc.reversed_range_reads(spec))
    assert len(swaps) == EXPECTED_SWAPS.get(spec['name'], 0)
    assert len(reversals) == EXPECTED_REVERSALS.get(spec['name'], 0)
    for text in swaps + reversals:
        res = fc.check_read(spec, text)
        assert not res['ok'], text
        assert res['missing'], text


def test_the_swap_and_reversal_reads_change_only_what_they_should():
    src = fc.source_text(BY_NAME['two_dates'])
    [swapped] = fc.swapped_weekday_reads(BY_NAME['two_dates'])
    assert swapped == src.replace('Monday', 'TMP').replace(
        'Thursday', 'Monday').replace('TMP', 'Thursday')
    src = fc.source_text(CLEAN)
    [flipped] = fc.reversed_range_reads(CLEAN)
    assert flipped == src.replace('10:00 AM - 2:00 PM', '2:00 PM - 10:00 AM')


def _without_anchors(spec, kinds):
    import copy
    spec = copy.deepcopy(spec)
    for fact in spec['facts']:
        if fact['kind'] not in kinds:
            continue
        for key in ('near', 'on', 'before', 'after'):
            if key in fact:
                fact[key] = None
    return spec


def test_the_weekday_anchors_are_what_catch_swapped_weekdays():
    real = BY_NAME['two_dates']
    loose = _without_anchors(real, ('weekday',))
    [text] = fc.swapped_weekday_reads(real)
    assert fc.check_read(loose, text)['ok']
    assert not fc.check_read(real, text)['ok']
    book_fair = BY_NAME['busy_photo_jpeg']
    loose = _without_anchors(book_fair, ('weekday',))
    for text in fc.swapped_weekday_reads(book_fair):
        assert fc.check_read(loose, text)['ok'], text
        assert not fc.check_read(book_fair, text)['ok'], text


def test_the_time_order_anchors_are_what_catch_a_reversed_range():
    loose = _without_anchors(CLEAN, ('time',))
    [text] = fc.reversed_range_reads(CLEAN)
    assert fc.check_read(loose, text)['ok']
    assert not fc.check_read(CLEAN, text)['ok']
    book_fair = BY_NAME['busy_photo_jpeg']
    loose = _without_anchors(book_fair, ('time',))
    for text in fc.reversed_range_reads(book_fair):
        assert fc.check_read(loose, text)['ok'], text
        assert not fc.check_read(book_fair, text)['ok'], text


# The order rule on a small ad hoc flyer.
HOURS = {'name': 'hours', 'lines': ['Open 10:00 AM - 2:00 PM'],
         'facts': [fc._t('start', 10, 0, before=(14, 0)),
                   fc._t('end', 14, 0, after=(10, 0))]}


@pytest.mark.parametrize('read', [
    'Open 10:00 AM - 2:00 PM', 'Open 10:00 AM to 2:00 PM', 'Open 10am-2pm',
    'Open 10:00 AM until 2:00 PM', 'Starts 10:00 AM. Ends 2:00 PM.',
    'Open 10-2 PM', 'Open 10:00 AM \u2013 2:00 PM',
    'Open\n10:00 AM\n2:00 PM', 'Open 10:00 AM - 2:00 PM (10:00 AM sharp)'])
def test_a_start_written_before_its_end_passes_in_any_layout(read):
    assert fc.check_read(HOURS, read)['ok'], read


@pytest.mark.parametrize('read', [
    'Open 2:00 PM - 10:00 AM', 'Start: 2:00 PM. End: 10:00 AM.',
    'Open 2pm to 10am'])
def test_an_end_written_before_its_start_fails(read):
    res = fc.check_read(HOURS, read)
    assert not res['ok']
    assert res['missing'] == ['start', 'end']
    assert res['invented'] == []


def test_a_read_with_only_the_start_reports_only_the_end_as_missing():
    res = fc.check_read(HOURS, 'Open 10:00 AM')
    assert res['missing'] == ['end']
    res = fc.check_read(HOURS, 'Open until 2:00 PM')
    assert res['missing'] == ['start']


def test_another_time_written_between_start_and_end_breaks_the_pair():
    assert not fc.check_read(HOURS, 'Open 10:00 AM, lunch 12:00 PM, '
                                    'close 2:00 PM')['ok']


@pytest.mark.parametrize('text,spans,sequence', [
    ('8:00-8:30 AM', [(0, 12, {480, 510})], [480, 510]),
    ('5-7 PM', [(0, 6, {1020, 1140})], [1020, 1140]),
    ('10-2 PM', [(0, 7, {600, 840})], [600, 840]),
    ('3:00', [(0, 4, {('bare', 3, 0)})], [('bare', 3, 0)]),
    ('9 AM, then 2:45-3:30 PM',
     [(0, 4, {540}), (11, 23, {885, 930})], [540, 885, 930]),
    ('2:00 PM - 10:00 AM', [(0, 18, {840, 600})], [840, 600]),
])
def test_time_spans_keep_their_sets_and_the_sequence_keeps_the_order(
        text, spans, sequence):
    assert fc._time_spans(text) == spans
    assert fc._time_sequence(text) == sequence


def test_time_spans_ordered_lists_a_range_in_written_order():
    assert fc._time_spans_ordered('2:00 PM - 10:00 AM') == [
        (0, 18, [840, 600])]
    assert fc._time_spans_ordered('8:00-8:30 AM') == [(0, 12, [480, 510])]
    assert fc._time_spans_ordered('no times here') == []
    assert fc._time_sequence(None) == []


# The `on` rule: a weekday goes with the date written nearest to it.
THURSDAY = {'name': 'thursday', 'lines': ['Thursday, November 12'],
            'facts': [fc._w('thursday on Nov 12', 'thu', on=(11, 12)),
                      fc._d('Nov 12', 11, 12)]}


@pytest.mark.parametrize('read', [
    'Thursday, November 12', 'Thu 11/12', 'Nov 12 (Thursday)',
    'Thu. Nov. 12', 'Thurs. November 12', 'Thu, Nov 12th',
    'Event: Thursday Nov 12.', '| Thu | Nov 12 |'])
def test_a_weekday_with_its_date_passes_in_any_layout(read):
    assert fc.check_read(THURSDAY, read)['ok'], read


def test_a_weekday_with_no_date_on_its_line_belongs_to_no_date():
    assert not fc.check_read(THURSDAY, 'Thursday\nNov 12')['ok']
    assert not fc.check_read(THURSDAY, 'Thursday. Nov 12')['ok']


SCHEDULE = {'name': 'schedule',
            'lines': ['Mon Nov 9', 'Thu Nov 12'],
            'facts': [fc._w('monday on Nov 9', 'mon', on=(11, 9)),
                      fc._w('thursday on Nov 12', 'thu', on=(11, 12)),
                      fc._d('Nov 9', 11, 9), fc._d('Nov 12', 11, 12)]}


@pytest.mark.parametrize('read', [
    'Mon Nov 9\nThu Nov 12', 'Mon Nov 9 and Thu Nov 12',
    'Mon. Nov. 9, Thu. Nov. 12', 'Monday 11/9; Thursday 11/12',
    'Nov 9 (Mon), Nov 12 (Thu)'])
def test_each_weekday_with_its_own_date_passes(read):
    assert fc.check_read(SCHEDULE, read)['ok'], read


@pytest.mark.parametrize('read', [
    'Thu Nov 9\nMon Nov 12', 'Thu Nov 9 and Mon Nov 12',
    'Thu. Nov. 9, Mon. Nov. 12', 'Nov 9 (Thu), Nov 12 (Mon)'])
def test_a_weekday_sitting_with_the_other_date_fails(read):
    res = fc.check_read(SCHEDULE, read)
    assert not res['ok']
    assert res['missing'] == ['monday on Nov 9', 'thursday on Nov 12']
    assert res['invented'] == []


def test_a_weekday_between_two_dates_goes_to_the_one_after_it_on_a_tie():
    assert fc._weekday_on('Dec 7 Mon Dec 11', (12, 11), 'mon')
    assert not fc._weekday_on('Dec 7 Mon Dec 11', (12, 7), 'mon')
    assert fc._weekday_on('Dec 7 Mon', (12, 7), 'mon')


def test_one_date_range_gives_its_dates_to_both_weekdays():
    week = {'name': 'week', 'lines': ['Mon-Fri, Dec 7-11'],
            'facts': [fc._w('monday on Dec 7', 'mon', on=(12, 7)),
                      fc._w('friday on Dec 11', 'fri', on=(12, 11)),
                      fc._d('Dec 7', 12, 7), fc._d('Dec 11', 12, 11)]}
    assert fc.check_read(week, 'Mon-Fri, Dec 7-11')['ok']
    assert fc.check_read(week, 'Mon Dec 7 - Fri Dec 11')['ok']
    assert fc.check_read(week, 'Monday-Friday, Dec. 7-11')['ok']
    assert not fc.check_read(week, 'Fri Dec 7 - Mon Dec 11')['ok']


def test_a_weekday_kept_with_its_label_when_the_label_ends_its_line():
    spec = BY_NAME['two_dates']
    text = FAITHFUL['two_dates'][2]
    assert text.split('\n')[2] == '**Permission slip due:**'
    assert fc.check_read(spec, text)['ok']
    assert fc._tied_to('**Trip day:**\nThursday, Nov 12', 'trip',
                       fc._weekday_spans, 'thu')
    assert not fc._tied_to('**Trip day:**\nMonday, Nov 12', 'trip',
                           fc._weekday_spans, 'thu')


def test_weekday_spans_have_the_same_shape_as_date_and_time_spans():
    assert fc._weekday_spans('Mon Dec 7 - Friday') == [
        (0, 3, {'mon'}), (12, 18, {'fri'})]
    assert fc._weekday_spans('Saturdays') == []


def test_abbreviation_dots_are_dropped_after_months_and_weekdays_only():
    assert fc._no_abbrev_dots('Mon. Nov. 9, Tues. Dec. 1') == (
        'Mon Nov 9, Tues Dec 1')
    assert fc._no_abbrev_dots('Thurs. Aug. 13. Sun. Sept. 5') == (
        'Thurs Aug 13. Sun Sept 5')
    assert fc._no_abbrev_dots('See you Monday. Next week.') == (
        'See you Monday. Next week.')
    assert fc._no_abbrev_dots(None) == ''


def test_facts_made_before_the_anchors_still_work():
    old_weekday = {'kind': 'weekday', 'label': 'sat', 'value': 'sat'}
    old_time = {'kind': 'time', 'label': 'ten', 'value': 600, 'near': None}
    assert fc._fact_check(old_weekday, 'Saturday')
    assert not fc._fact_check(old_weekday, 'Sunday')
    assert fc._fact_check(old_time, 'Open 10 AM')
