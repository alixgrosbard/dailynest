"""The fixed exam for the verified reader, run on every change (see
verified_reader_exam.py).

Invented families and emails, a recorded model answer for every day (the
right one, plus at least one wrong-but-tempting one), the real reader checks,
store, aging and renderer, and an answer key written from the email text
alone: for each expected fact, the email and the exact sentence that proves
it. This file fails the build on any wrong date, wrong time, lost item,
item that must not appear, leak from another family, or fact with no proof.

Cases the CURRENT reader is known to fail are listed with their reasons in
tests/fixtures/verified_reader_exam/known_failing.json and run here as
``xfail(strict=True)``: they stay failing in plain sight, fixing one makes
the build ask for the list to be updated, and a NEW failure is red. The
expected answers are never edited to fit the reader.
"""
import copy
import json
import os
from datetime import date, timedelta
from unittest.mock import patch

import pytest

import verified_reader as vr
import verified_reader_exam as ex

SCENARIOS = ex.load_scenarios()
KNOWN = ex.load_known_failing()
CASES = ex.case_ids(SCENARIOS)


@pytest.fixture(scope='module')
def exam():
    """The whole exam, once. The reader is handed recorded answers, so a
    model call or a Gmail read would be a bug: both are made to explode."""
    boom = RuntimeError('the exam must not call a model or read mail')
    with patch.object(vr, 'call_reader', side_effect=boom), \
            patch.object(vr, 'make_client', side_effect=boom), \
            patch.object(vr, '_default_fetch_original', side_effect=boom), \
            patch.object(vr, '_default_gather_new', side_effect=boom), \
            patch.object(vr, '_default_gather_cold', side_effect=boom):
        res = ex.run_all(SCENARIOS, xfail=KNOWN)
    res['by_case'] = {ex.case_id(d): d for d in res['days']}
    return res


# ---------------------------------------------------------------------------
# The fixtures themselves
# ---------------------------------------------------------------------------

def test_there_are_enough_scenarios_and_each_has_a_tempting_wrong_answer():
    ids = {sc['id'] for sc in SCENARIOS}
    # the cases Astra's review asked for
    assert len(SCENARIOS) >= 14 and len(ids) == len(SCENARIOS)
    for sc in SCENARIOS:
        variants = [v for d in sc['days'] for v in (d.get('reader') or {}).get('variants') or []]
        assert variants, f"{sc['id']} has no wrong-but-tempting model answer"
        assert any(d.get('emails') for d in sc['days']), sc['id']


def test_every_expected_fact_has_its_proof_in_its_email():
    """The answer key is graded against the email text: the sentence that
    justifies each fact must be in the email it names. Anything else is
    ungraded, and the exam cannot pass with an ungraded fact."""
    problems = [p for sc in SCENARIOS for p in ex.ungraded_reasons(sc)]
    assert not problems, '\n'.join(problems)


def test_the_proof_check_has_teeth():
    sc = copy.deepcopy(next(s for s in SCENARIOS if s['id'] == 'party_rsvp'))
    sc['days'][0]['expect'][1]['because']['sentence'] = 'please RSVP by Nov 5'      # not in the email
    assert any('not in party-1' in p for p in ex.ungraded_reasons(sc))
    sc2 = copy.deepcopy(next(s for s in SCENARIOS if s['id'] == 'party_rsvp'))
    del sc2['days'][0]['expect'][0]['because']
    assert any('no "because"' in p for p in ex.ungraded_reasons(sc2))
    res = ex.summarize([], ex.ungraded_reasons(sc), {})
    assert not res['ok'] and res['regressions'], 'an ungraded fact must keep the exam from passing'


def test_nothing_in_the_fixtures_is_a_real_person_or_address():
    raw = ''
    for path in sorted(os.listdir(ex.FIXTURE_DIR)):
        with open(os.path.join(ex.FIXTURE_DIR, path), encoding='utf-8') as fh:
            raw += fh.read()
    for sc in SCENARIOS:
        for fam in sc['families'].values():
            assert fam['email'].endswith('.example'), fam['email']
        for d in sc['days']:
            for em in d.get('emails') or []:
                addr = em['from'].rstrip('>').rsplit('@', 1)[-1]
                assert addr.endswith('.example'), em['from']
    for banned in ('@gmail.com', '@yahoo.', '@outlook.', 'dailynest.io', 'alix'):
        assert banned not in raw.lower(), banned


def test_the_known_failing_list_names_real_cases_and_gives_reasons():
    for cid, why in KNOWN.items():
        assert cid in CASES, f'{cid} is not a case in the exam'
        assert len(why) > 40, cid


# ---------------------------------------------------------------------------
# The exam
# ---------------------------------------------------------------------------

def _param(cid):
    if cid in KNOWN:
        return pytest.param(cid, marks=pytest.mark.xfail(strict=True, reason=KNOWN[cid]), id=cid)
    return pytest.param(cid, id=cid)


@pytest.mark.parametrize('cid', [_param(c) for c in CASES])
def test_case(exam, cid):
    """Any wrong date, wrong time, lost item, item shown that must not be,
    leak or run error on this day fails it. 'Date to confirm' where the email
    was certain fails a correct answer, and is allowed (counted) on a wrong
    answer the reader was right to refuse."""
    d = exam['by_case'][cid]
    bad = [f'{tag} [{cls}] {detail}' for tag, cls, detail in d['detail'] if tag == 'FAIL']
    assert not any(d.get(k) for k in ex.HARD_FAILS + ex.SOFT_FAILS), \
        f'{cid}\n  ' + '\n  '.join(bad) + f"\n  letter: {d.get('letter')}\n  reader: {d.get('reader_log')}"


def test_the_exam_as_a_whole_has_no_new_failure_and_no_ungraded_fact(exam):
    assert not exam['regressions'], exam['regressions']
    assert exam['cases'] == len(CASES)
    assert exam['checked'] > 100


def test_a_good_total_never_hides_a_wrong_date_or_a_lost_item(exam):
    """The score is not the verdict: the verdict is the list of hard
    failures, and it is not forgiven by how many other facts were right."""
    assert exam['passed'] > 0.8 * exam['checked']
    bad = ex.summarize([dict(d, wrong_date=1) for d in exam['days'][:1]] + exam['days'][1:], [], {})
    assert not bad['ok'] and bad['new_failing']


def test_every_correct_answer_is_accepted_whole(exam):
    """A recorded RIGHT answer must reach the store untouched: no entry
    dropped for pointing at something the reader was not shown, no run
    error. (The wrong-answer variants are allowed to be refused.)"""
    for cid, d in exam['by_case'].items():
        if d.get('variant'):
            continue
        assert not d.get('notes'), (cid, d['notes'])


def test_the_failed_render_is_retried_without_a_second_paid_read(exam):
    d = exam['by_case']['failed_render_retry/day1']
    assert d['render_failed_first'] and d['letter_saved']
    assert d['model_calls'] == 1


def test_the_two_families_share_message_ids_and_stay_apart(exam):
    for n in (1, 2, 3, 4):
        d = exam['by_case'][f'two_families/day{n}']
        assert not d['leak'], d['detail']
    # the ids really collide: the exam is not passing because the mailboxes differ
    sc = next(s for s in SCENARIOS if s['id'] == 'two_families')
    ids = [(e['id'], d['family']) for d in sc['days'] for e in d.get('emails') or []]
    assert len({i for i, _ in ids}) < len(ids)


# ---------------------------------------------------------------------------
# The grader has teeth (it is graded against the real HTML, not the store)
# ---------------------------------------------------------------------------

def _row(title, date_label='', cal='', time='', kid='Ava', extra=''):
    # an all-day link ends on the day AFTER the day (an end equal to the start is a zero-length event)
    nxt = (date.fromisoformat(f'{cal[:4]}-{cal[4:6]}-{cal[6:8]}') + timedelta(days=1)).strftime('%Y%m%d') if cal else ''
    link = (f'<a href="https://calendar.google.com/calendar/render?action=TEMPLATE&amp;dates={cal}%2F{nxt}">'
            '+Calendar</a>') if cal else ''
    return (f'<table class="dn-row" data-x="1"><tr><td><div class="dn-row-date">{date_label}</div>'
            f'<div class="dn-row-title">{title}<span class="dn-row-time"> {time}</span></div>'
            f'<span>{kid}</span> {extra} {link}</td></tr></table><!--dn-eyebrow-->')


def _grade(html, expect, absent=(), variant=None, leak=(), kids=('Ava', 'Ben')):
    day = {'expect': expect, 'expect_absent': list(absent)}
    return ex.grade_day(html, day, variant, leak, kids)


def test_the_grader_catches_a_wrong_date_in_the_heading_and_in_the_calendar_link():
    want = [{'item': 'x', 'title_has': 'concert', 'date': '2026-11-13', 'because': {}}]
    assert _grade(_row('Fall Concert', 'Fri, Nov 13', '20261113'), want)['wrong_date'] == 0
    assert _grade(_row('Fall Concert', 'Thu, Nov 12', '20261112'), want)['wrong_date'] == 1
    # the heading is right but the calendar link carries another day
    assert _grade(_row('Fall Concert', 'Fri, Nov 13', '20261112'), want)['wrong_date'] == 1
    never = [{'item': 'x', 'title_has': 'concert', 'date': '2026-11-13', 'date_never': ['2026-11-07'], 'because': {}}]
    assert _grade(_row('Fall Concert', 'Sat, Nov 7'), never)['wrong_date'] == 1


def test_the_grader_counts_lost_items_wrong_times_leaks_and_forbidden_rows_apart():
    want = [{'item': 'x', 'title_has': 'concert', 'date': '2026-11-13', 'time_has': '6:30 PM', 'because': {}}]
    assert _grade('', want)['missing'] == 1
    assert _grade(_row('Fall Concert', 'Fri, Nov 13', time='6:00 PM'), want)['wrong_time'] == 1
    assert _grade(_row('Fall Concert', 'Fri, Nov 13', time='6:30 PM'), want)['passed'] == 1
    gone = [{'title_has': 'concert', 'because': {}}]
    assert _grade(_row('Fall Concert', 'Fri, Nov 13'), [], gone)['forbidden_shown'] == 1
    assert _grade(_row('Picture Day', 'Fri, Nov 6', extra='Cleo'), [], leak=['Cleo'])['leak'] == 1
    kid = [{'item': 'x', 'title_has': 'concert', 'date': '2026-11-13', 'kid': 'Ava', 'because': {}}]
    assert _grade(_row('Fall Concert', 'Fri, Nov 13', kid='Ben'), kid)['wrong_kid'] == 1


def test_a_missing_date_is_a_downgrade_on_a_wrong_answer_and_a_failure_on_a_right_one():
    want = [{'item': 'x', 'title_has': 'rsvp', 'date': '2026-11-04', 'because': {}}]
    undated = _row('RSVP to the party')
    assert _grade(undated, want)['uncertain_should_be_certain'] == 1
    got = _grade(undated, want, variant={'name': 'v', 'expect': want})
    assert got['uncertain_should_be_certain'] == 0 and got['downgraded_on_variant'] == 1
    # a wrong date is never a downgrade
    assert _grade(_row('RSVP to the party', 'Sat, Nov 7'), want, variant={'name': 'v', 'expect': want})['wrong_date'] == 1


def test_the_grader_reads_only_the_final_html():
    """An item that exists in the plain-text twin or the store but is not a
    row of the HTML is missing."""
    want = [{'item': 'x', 'title_has': 'concert', 'date': '2026-11-13', 'because': {}}]
    html = '<html><body>Fall Concert Fri, Nov 13 (only in a paragraph)</body></html>'
    assert _grade(html, want)['missing'] == 1


def test_the_real_exam_fails_when_the_answer_key_is_wrong():
    """Run the real reader path on one scenario with a deliberately wrong
    answer key (RSVP day given as Nov 5): the exam must call it wrong."""
    sc = copy.deepcopy(next(s for s in SCENARIOS if s['id'] == 'party_rsvp'))
    sc['days'] = sc['days'][:1]
    sc['days'][0]['expect'][1]['date'] = '2026-11-05'
    sc['days'][0]['reader']['variants'] = []
    days = ex.run_scenario(sc)
    assert days[0]['wrong_date'] == 1


def test_a_lost_item_in_the_real_letter_is_caught():
    sc = copy.deepcopy(next(s for s in SCENARIOS if s['id'] == 'party_rsvp'))
    sc['days'] = sc['days'][:1]
    sc['days'][0]['reader']['variants'] = []
    # the model's RIGHT answer is replaced by one that reads nothing: the letter has no rows
    sc['days'][0]['reader']['correct'] = {'messages': [], 'items': []}
    days = ex.run_scenario(sc)
    assert days[0]['missing'] == 2


# ---------------------------------------------------------------------------
# Astra's second review: the exam may not certify proof it cannot find
# ---------------------------------------------------------------------------

def test_evidence_is_looked_up_in_the_same_familys_mailbox_only():
    """Two families reuse message ids. An expectation whose proof exists only
    in the OTHER family's mailbox is ungraded, not accepted."""
    sc = copy.deepcopy(next(s for s in SCENARIOS if s['id'] == 'two_families'))
    assert ex.ungraded_reasons(sc) == []
    # family b's mail gets an id family a does not have; a's expectation cites it
    for d in sc['days']:
        if d['family'] == 'b':
            for e in d.get('emails') or []:
                e['id'] = 'only-b-1'
            for x in d['expect'] + (d.get('expect_absent') or []):
                for bec in ([x['because']] if isinstance(x['because'], dict) else x['because']):
                    if 'email' in bec:
                        bec['email'] = 'only-b-1'
    a_day = next(d for d in sc['days'] if d['family'] == 'a')
    b_sentence = next(d for d in sc['days'] if d['family'] == 'b')['expect'][0]['because']['sentence']
    a_day['expect'][0]['because'] = {'email': 'only-b-1', 'sentence': b_sentence}
    reasons = ex.ungraded_reasons(sc)
    assert any("only in family 'b'" in r and "not 'a'" in r for r in reasons), reasons
    res = ex.summarize([], reasons, {})
    assert not res['ok'] and res['regressions']
    # a missing email is still named as missing
    a_day['expect'][0]['because'] = {'email': 'nowhere-9', 'sentence': b_sentence}
    assert any('does not exist' in r for r in ex.ungraded_reasons(sc))


def _link_row(title, date_label, start, end=None, kid='Ava'):
    dates = f'{start}%2F{end}' if end else start
    return (f'<table class="dn-row"><tr><td><div class="dn-row-date">{date_label}</div>'
            f'<div class="dn-row-title">{title}</div><span>{kid}</span>'
            f'<a href="https://calendar.google.com/calendar/render?action=TEMPLATE&amp;dates={dates}">+Calendar</a>'
            '</td></tr></table><!--dn-eyebrow-->')


def test_the_grader_reads_the_calendar_links_year_and_range_end():
    want = [{'item': 'x', 'title_has': 'rsvp', 'date': '2026-11-04', 'because': {}}]
    assert _grade(_link_row('RSVP to the party', 'Wed, Nov 4', '20261104', '20261105'), want)['wrong_date'] == 0
    # same month and day a year out: the heading and the (month, day) both match, the link does not
    got = _grade(_link_row('RSVP to the party', 'Wed, Nov 4', '20271104', '20271105'), want)
    assert got['wrong_date'] == 1 and any('2027-11-04' in d[2] for d in got['detail'])
    # a range: the link's end must be the quoted last day (or the day after, which an all-day link carries)
    rng = [{'item': 'x', 'title_has': 'camp', 'date': '2026-11-05', 'end': '2026-11-06', 'because': {}}]
    assert _grade(_link_row('Camp week', 'Thu, Nov 5', '20261105', '20261107'), rng)['wrong_date'] == 0
    assert _grade(_link_row('Camp week', 'Thu, Nov 5', '20261105', '20271107'), rng)['wrong_date'] == 1
    assert _grade(_link_row('Camp week', 'Thu, Nov 5', '20261105', '20261120'), rng)['wrong_date'] == 1


def test_the_new_scenarios_are_astras_counterexamples_and_all_pass_on_the_real_reader(exam):
    ids = {'two_rsvps_two_deadlines', 'same_weekday_other_event', 'parent_question_not_rsvp',
           'two_trips_same_day', 'separate_form_after_done', 'hide_then_undo'}
    assert ids <= {s['id'] for s in SCENARIOS}
    for cid, d in exam['by_case'].items():
        if cid.split('/')[0] in ids:
            assert not any(d.get(k) for k in ex.HARD_FAILS + ex.SOFT_FAILS), (cid, d['detail'])
    # the wrong-but-tempting answers are met by the reader's own refusal, not by luck
    v = exam['by_case']['two_trips_same_day/day2/zoo_folded_into_the_museum_tour']
    assert any('same_as refused' in str(x) for x in (v.get('reader_log') or {}).get('rejected', []))
    q = exam['by_case']['parent_question_not_rsvp/day2/question_closes_the_rsvp']
    assert any('obligation_close_refused' in str(x) for x in (q.get('reader_log') or {}).get('rejected', []))


# ---------------------------------------------------------------------------
# Astra's third review: the grader reads the whole calendar interval
# ---------------------------------------------------------------------------

def test_the_grader_rejects_a_shortened_range_and_a_zero_length_link():
    rng = [{'item': 'x', 'title_has': 'camp', 'date': '2026-11-02', 'end': '2026-11-06', 'because': {}}]
    # Google's all-day end is exclusive: Nov 2-6 is 20261102/20261107, and only that
    assert _grade(_link_row('Camp week', 'Mon, Nov 2', '20261102', '20261107'), rng)['wrong_date'] == 0
    # an end equal to the start (zero length), or short of the last day (including the
    # last day itself, which Google reads as excluding it), drops days from her calendar
    for end in ('20261102', '20261103', '20261105', '20261106', '20261108'):
        got = _grade(_link_row('Camp week', 'Mon, Nov 2', '20261102', end), rng)
        assert got['wrong_date'] == 1, end
    # a one-day item ends on the next day, never the same day
    one = [{'item': 'x', 'title_has': 'picture', 'date': '2026-11-03', 'because': {}}]
    assert _grade(_link_row('Picture day', 'Tue, Nov 3', '20261103', '20261104'), one)['wrong_date'] == 0
    assert _grade(_link_row('Picture day', 'Tue, Nov 3', '20261103', '20261103'), one)['wrong_date'] == 1
    assert _grade(_link_row('Picture day', 'Tue, Nov 3', '20261103', '20261105'), one)['wrong_date'] == 1


def test_the_grader_rejects_a_link_with_no_end_and_a_wrong_timed_end_on_a_range():
    rng = [{'item': 'x', 'title_has': 'camp', 'date': '2026-11-02', 'end': '2026-11-06', 'because': {}}]
    one = [{'item': 'x', 'title_has': 'picture', 'date': '2026-11-03', 'because': {}}]
    # a calendar link with no end at all is not an interval
    assert _grade(_link_row('Camp week', 'Mon, Nov 2', '20261102', None), rng)['wrong_date'] == 1
    assert _grade(_link_row('Picture day', 'Tue, Nov 3', '20261103', None), one)['wrong_date'] == 1
    # a timed start with only a last DATE is the whole all-day span (calendar_dates.calendar_interval,
    # the one rule): a one-hour link on the first day drops four days from her calendar
    timed = [{'item': 'x', 'title_has': 'camp', 'date': '2026-11-02', 'end': '2026-11-06',
              'time_has': '9:00 AM', 'because': {}}]

    def timed_row(start, end):
        return _link_row('Camp week', 'Mon, Nov 2', start, end).replace('</td>', ' 9:00 AM</td>')
    assert _grade(timed_row('20261102', '20261107'), timed)['wrong_date'] == 0
    for start, end in (('20261102T090000', '20261102T100000'), ('20261102T090000', '20261106T150000'),
                       ('20261102T090000', '20261104T150000'), ('20261102T090000', '20261107T150000'),
                       ('20261102', '20261106'), ('20261102', '20261103'), ('20261102T090000', None)):
        assert _grade(timed_row(start, end), timed)['wrong_date'] == 1, (start, end)
    # an all-day item replaced by a deliberate one-hour link fails
    one = [{'item': 'x', 'title_has': 'picture', 'date': '2026-11-03', 'because': {}}]
    assert _grade(_link_row('Picture day', 'Tue, Nov 3', '20261103T090000', '20261103T100000'), one)['wrong_date'] == 1


def test_the_grader_reads_a_timed_range_start_and_end():
    want = [{'item': 'x', 'title_has': 'concert', 'date': '2026-11-04', 'time_has': '6:00 PM', 'because': {}}]
    row = _link_row('Fall Concert', 'Wed, Nov 4', '20261104T180000', '20261104T190000')
    row = row.replace('</td>', ' 6:00 PM</td>')
    assert _grade(row, want)['wrong_date'] == 0
    for start, end in (('20261104T180000', '20261104T180000'), ('20261104T180000', '20261105T190000'),
                       ('20261104T170000', '20261104T190000')):
        bad = _link_row('Fall Concert', 'Wed, Nov 4', start, end).replace('</td>', ' 6:00 PM</td>')
        assert _grade(bad, want)['wrong_date'] == 1, (start, end)


def test_the_third_review_scenarios_pass_on_the_real_reader(exam):
    ids = {'shared_word_other_obligation', 'whole_statement_and_child', 'same_title_two_days'}
    assert ids <= {s['id'] for s in SCENARIOS}
    for cid, d in exam['by_case'].items():
        if cid.split('/')[0] in ids:
            assert not any(d.get(k) for k in ex.HARD_FAILS + ex.SOFT_FAILS), (cid, d['detail'])
    # each scenario brings its wrong-but-tempting answer, and the reader refuses it
    variants = [cid for cid, d in exam['by_case'].items() if cid.split('/')[0] in ids and d.get('variant')]
    assert len(variants) == 5, variants        # four wrong answers, plus the recorded close that code refuses


# ---------------------------------------------------------------------------
# Astra's fifth review: a deadline, an answer and a receipt are judged on the
# whole sentence or reply they were cropped from
# ---------------------------------------------------------------------------

def test_the_full_context_scenario_passes_on_the_real_reader(exam):
    sid = 'full_context_deadline_answer_and_receipt'
    assert sid in {s['id'] for s in SCENARIOS}
    got = {cid: d for cid, d in exam['by_case'].items() if cid.split('/')[0] == sid}
    assert len(got) == 12, sorted(got)         # six correct days and six wrong-answer variants
    for cid, d in got.items():
        assert not any(d.get(k) for k in ex.HARD_FAILS + ex.SOFT_FAILS), (cid, d['detail'])
    # each wrong answer is met by the reader's own refusal, not by luck
    why = {cid.split('/')[-1]: str((d.get('reader_log') or {})) for cid, d in got.items() if d.get('variant')}
    # rule B, or the named-event check that now runs first ("Pre-K museum trip" is not this trip)
    assert any(r in why['cropped_rsvp_takes_the_prek_trips_deadline']
               for r in ('deadline not applied', 'names another event or occurrence'))
    assert all('obligation_close_refused' in why[k] for k in (                                # rule A
        'long_reply_condition_after_the_first_thousand_characters',
        'a_third_persons_attendance_is_taken_for_her_answer', 'a_question_asking_leave_to_check_is_ignored',
        'receipt_naming_two_children_closes_the_other_childs_form', 'model_closes_the_todo_from_an_email'))


# ---------------------------------------------------------------------------
# Astra's seventh review: the exam may not ask the production helper for the answer
# ---------------------------------------------------------------------------

def _camp_scenario():
    return [s for s in SCENARIOS if s['id'] == 'camp_week_calendar_span']


def _run_camp_exam():
    boom = RuntimeError('the exam must not call a model or read mail')
    with patch.object(vr, 'call_reader', side_effect=boom), patch.object(vr, 'make_client', side_effect=boom), \
            patch.object(vr, '_default_fetch_original', side_effect=boom), \
            patch.object(vr, '_default_gather_new', side_effect=boom), \
            patch.object(vr, '_default_gather_cold', side_effect=boom):
        return ex.run_all(_camp_scenario(), xfail={})


def test_the_camp_week_scenario_passes_on_the_unmodified_calendar_helper():
    assert _camp_scenario()
    res = _run_camp_exam()
    for d in res['days']:
        assert not any(d.get(k) for k in ex.HARD_FAILS + ex.SOFT_FAILS), (ex.case_id(d), d['detail'])


def test_a_producer_that_shortens_the_camp_fails_the_exam_though_every_producer_path_agrees():
    # the injected regression: calendar_dates.calendar_interval (the helper the reader's runtime check, the
    # renderer's link builder and the old exam grader all imported) turns the Nov 2-6 camp into Nov 2, 9-10 am
    import calendar_dates
    import digest_sender
    real = calendar_dates.calendar_interval

    def shortened(start, end=None, all_day=False):
        iv = real(start, end, all_day)
        if iv.all_day and iv.start == '2026-11-02' and iv.end == '2026-11-07':
            return calendar_dates.CalendarInterval(False, '2026-11-02 09:00', '2026-11-02 10:00')
        return iv
    with patch.object(calendar_dates, 'calendar_interval', shortened), \
            patch.object(digest_sender, 'calendar_interval', shortened):
        res = _run_camp_exam()
    camp = [d for d in res['days'] if d.get('wrong_date')]
    assert camp and any('calendar link' in str(x) for d in camp for x in d['detail'])


def test_the_exams_expected_interval_is_its_own_rule():
    d = date(2026, 11, 2)
    all_day = ex._expected_interval(d, '2026-11-06', None)
    assert (all_day.all_day, all_day.start, all_day.end) == (True, '2026-11-02', '2026-11-07')
    # a start clock with a later last DATE is the same all-day span
    assert ex._expected_interval(d, '2026-11-06', 9 * 60) == all_day
    one = ex._expected_interval(d, '', None)
    assert (one.all_day, one.start, one.end) == (True, '2026-11-02', '2026-11-03')
    timed = ex._expected_interval(d, '', 18 * 60)
    assert timed.all_day is False and timed.end - timed.start == timedelta(hours=1)
    # the exam module does not import the production rule
    src = open(ex.__file__).read()
    assert 'import calendar_interval' not in src and 'calendar_dates.calendar_interval(' not in src


# ---------------------------------------------------------------------------
# Astra's re-review of 81b62785: a cropped quote, a reclassified to-do, and a
# mail update that must keep what the parent chose
# ---------------------------------------------------------------------------

def test_the_rereview_scenarios_pass_on_the_real_reader(exam):
    ids = {'cropped_quote_other_events_deadline', 'reclassified_form_cannot_be_cancelled',
           'mail_update_keeps_a_hide_so_undo_still_works', 'mail_update_keeps_the_one_day_she_hid'}
    assert ids <= {s['id'] for s in SCENARIOS}
    got = {cid: d for cid, d in exam['by_case'].items() if cid.split('/')[0] in ids}
    assert len(got) == 4 + 4 + 4 + 4 + 8 + 1, sorted(got)    # every day, plus each wrong answer
    for cid, d in got.items():
        assert not any(d.get(k) for k in ex.HARD_FAILS + ex.SOFT_FAILS), (cid, d['detail'])
    why = {cid.split('/')[-1]: str(d.get('reader_log') or {}) for cid, d in got.items() if d.get('variant')}
    assert 'deadline of this item in the sentence' in why['cropped_to_by_nov_4_given_to_the_trip_rsvp']
    assert 'kind_change_refused' not in why['cancel_after_the_reclassification']   # the refusal was on day 2 (replayed)
    assert 'obligation_close_refused' in why['cancel_after_the_reclassification']
    assert 'obligation_close_refused' in why['reclassify_and_cancel_in_one_answer']
    assert 'kind_change_refused' in why['reclassify_and_cancel_in_one_answer']


def test_a_variant_can_replay_an_earlier_days_wrong_answer():
    sc = [s for s in SCENARIOS if s['id'] == 'reclassified_form_cannot_be_cancelled'][0]
    var = [v for v in sc['days'][2]['reader']['variants'] if v['name'] == 'cancel_after_the_reclassification'][0]
    assert var['replay_days'] == {'2': 'reclassify_the_form_as_an_event'}
    boom = RuntimeError('no model')
    with patch.object(vr, 'call_reader', side_effect=boom), patch.object(vr, 'make_client', side_effect=boom):
        days = ex.run_scenario(sc, only_variant='cancel_after_the_reclassification')
    assert len(days) == 1 and days[0]['variant'] == 'cancel_after_the_reclassification'
    assert any('kind_change_refused' in str(x) for x in (days[0].get('reader_log') or {}).get('rejected', [])) or \
        any('obligation_close_refused' in str(x) for x in (days[0].get('reader_log') or {}).get('rejected', []))
    # without the replay the cancel meets a plain to-do: the same refusal, but the earlier route is not exercised
    plain = copy.deepcopy(sc)
    plain['days'][2]['reader']['variants'][0].pop('replay_days')
    with patch.object(vr, 'call_reader', side_effect=boom), patch.object(vr, 'make_client', side_effect=boom):
        days2 = ex.run_scenario(plain, only_variant='cancel_after_the_reclassification')
    assert not any(days2[0].get(k) for k in ex.HARD_FAILS)
