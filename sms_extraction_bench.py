"""
Extraction test-bench for user-submitted SMS content.

WHY THIS EXISTS (consultant audit, 2026-07-28). The founder was the only
oracle for extraction quality. Every SMS test INJECTS the parsed result
(tests/test_sms_photo_capture.py `_run(..., parsed, ...)`), so the suite
proves the plumbing and can never catch an extraction regression — the
camp newsletter returned 2 of 4 dated items three separate times and CI
was green throughout. Worse, the "fix" was guarded by
`assert 'EXTRACT EVERY DATED ITEM' in header`, which asserts the prompt
contains a sentence I wrote, not that four dates produce four items.

This runs the REAL ClaudeParser (user_submitted=True, exactly as inbound
SMS builds it) over frozen transcriptions of the founder's actual
screenshots, and checks EVERY expected date came back. It runs
server-side via /admin/sms/extraction-bench, where ANTHROPIC_API_KEY
lives — so a prompt change is proven BEFORE it reaches her phone.

Read-only: builds a parser, parses text, compares. Writes nothing, sends
nothing, touches no user state.
"""

import json
import os


# Frozen transcriptions of REAL founder screenshots + what MUST come back.
# expect_dates is the contract: every one of these must appear on some
# extracted item. Extra items are fine (over-extraction is cheap); a
# missing date is the failure that costs trust.
CASES = [
    {
        'name': 'camp_newsletter_4_dates',
        'note': "Founder screenshot 2026-07-26. Returned 2 of 4 THREE times.",
        'text': (
            "Riverside Day Camp\n"
            "Week 6 Newsletter\n\n"
            "What a week! The campers built rockets and only two landed in "
            "the pond.\n\n"
            "Coming up\n\n"
            "- Visiting Day is Sunday, August 9 - gates open 10am\n"
            "- Color War kicks off Tuesday, August 11\n"
            "- Last day of camp: Friday, August 14\n\n"
            "Action required: The medication form is due back by Monday, "
            "August 3. Campers without it cannot attend the overnight."),
        'expect_dates': ['2026-08-03', '2026-08-09', '2026-08-11',
                         '2026-08-14'],
    },
    {
        'name': 'spirit_week_5_days',
        'note': 'Five theme days, each on its own weekday.',
        'text': (
            "MAPLE GROVE ELEMENTARY\n"
            "Spirit Week\n"
            "September 14 - 18\n"
            "Monday: Pajama Day - wear PJs to school\n"
            "Tuesday: Crazy Hair Day\n"
            "Wednesday: Jersey Day - favorite team\n"
            "Thursday: Twin Day - pair up with a friend\n"
            "Friday: School Colors - green and gold\n"
            "Note: Friday is also an early dismissal at 12:15 for staff "
            "development."),
        'expect_dates': ['2026-09-14', '2026-09-15', '2026-09-16',
                         '2026-09-17', '2026-09-18'],
    },
    {
        'name': 'bake_sale_two_days',
        'note': "Founder's typed note. Two to-dos, two different days.",
        'text': ("Bake sale - ethical culture\n"
                 "Monday - bring cupcakes\n"
                 "Tuesday- bring brownies"),
        'expect_dates': [],          # relative days; count-only below
        'expect_min_items': 2,
    },
    {
        'name': 'typed_personal_errand',
        'note': ("Founder 2026-07-30: 'On Tuesday, remind me to pick up my "
                 "dry cleaning.' returned NOTHING. The guards passed a "
                 "canned item through fine, so the MODEL dropped it — the "
                 "prompt listed her kids without saying non-kid errands "
                 "count. She texts this number for anything she needs to "
                 "remember, not just school."),
        'text': 'On Tuesday, remind me to pick up my dry cleaning.',
        'expect_dates': [],
        'expect_min_items': 1,
    },
    {
        'name': 'typed_kid_reminder',
        'note': 'The plainest possible typed note with a weekday.',
        'text': "Remind me to return Jack's library books Friday",
        'expect_dates': [],
        'expect_min_items': 1,
    },
    {
        'name': 'typed_appointment',
        'note': 'A personal appointment, no kid involved.',
        'text': 'Dentist Thursday at 2pm',
        'expect_dates': [],
        'expect_min_items': 1,
    },
    {
        'name': 'carpool_thread_time_change',
        'note': 'Conversation screenshot. Must not be skipped as chatter.',
        'text': ("Soccer Carpool (4)\n\n"
                 "Yesterday 7:41 PM\n\n"
                 "Reminder: practice moves to Thursday this week, field 4 "
                 "at Riverside\n\n"
                 "5:30 not 5:00! Coach has a conflict\n\n"
                 "got it, I can drive Thursday\n\n"
                 "Amazing. Also they need shin guards, a few kids forgot "
                 "last time"),
        'expect_dates': [],
        'expect_min_items': 2,       # the practice change + shin guards
    },
    {
        'name': 'save_the_date_camp_flyer',
        'note': ("Founder screenshot 2026-08-02. 'Save the date for One "
                 "More Day of Camp, Sun Oct 4' landed as an ACTION ITEM "
                 "(a to-do with no real deadline) instead of an EVENT on "
                 "Oct 4 -- 'save the date' reads as an instruction, but "
                 "the occasion is the thing to remember."),
        'text': (
            "One More Day of Camp\n"
            "this Fall!\n"
            "Join us for one more day of sports, arts & crafts, "
            "rockclimbing, air games, matrix, go-carts, archery, "
            "ramazone, hayrides, and much more!\n"
            "SUNDAY, OCTOBER 4TH\n"
            "Save the Date!"),
        'expect_dates': ['2026-10-04'],
        'expect_events_not_actions': ['camp'],
    },
]


def _extracted_dates(parsed: dict) -> list:
    out = []
    for key, field in (('events', 'date'), ('schedule_changes', 'date'),
                       ('action_items', 'deadline'),
                       ('items_to_bring', 'date_needed')):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict):
                d = (it.get(field) or '')[:10]
                if d:
                    out.append(d)
    return out


def _count_items(parsed: dict) -> int:
    return sum(len(parsed.get(k) or []) for k in
               ('events', 'action_items', 'schedule_changes',
                'items_to_bring'))


def _titles(parsed: dict) -> list:
    out = []
    for key, fields in (('events', ('title',)),
                        ('schedule_changes', ('change',)),
                        ('action_items', ('task',)),
                        ('items_to_bring', ('item',))):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict):
                t = next((it.get(f) for f in fields if it.get(f)), '')
                if t:
                    out.append(t)
    return out


def _diagnose(expected, raw_dates, final_dates) -> str:
    """Name WHERE a date was lost, so the next fix targets the right layer."""
    if not expected:
        return 'n/a'
    if not raw_dates or (raw_dates and str(raw_dates[0]).startswith(
            'raw-capture-failed')):
        return 'unknown (raw capture unavailable)'
    missing_final = [d for d in expected if d not in (final_dates or [])]
    if not missing_final:
        return 'ok'
    missing_raw = [d for d in expected if d not in raw_dates]
    if missing_raw == missing_final:
        return ('MODEL UNDER-EXTRACTED: the dates never came back from the '
                'model, so no guard change can fix this — it is a prompt or '
                'input-quality problem')
    if not missing_raw:
        return ('GUARD DROPPED: the model DID return these dates and the '
                'post-extraction guard stack removed them')
    return 'MIXED: some lost at the model, some at a guard'


def run_bench(db, user, only=None, parser_factory=None,
             force_dedicated_prompt=None) -> dict:
    """Parse every case with the REAL user-submitted parser and report
    pass/fail per case. parser_factory is an injectable seam so the unit
    test can run offline; production passes None and gets the real one.

    force_dedicated_prompt: True/False temporarily overrides the
    SMS_DEDICATED_EXTRACTION_PROMPT env flag for this run only (restored
    after), so the bench can prove the new prompt BEFORE flipping it on
    for real traffic — the whole reason this bench exists. None reads
    whatever is actually set in the environment."""
    results = []
    _restore_flag = None
    if force_dedicated_prompt is not None:
        import os as _os
        _restore_flag = _os.environ.get('SMS_DEDICATED_EXTRACTION_PROMPT')
        _os.environ['SMS_DEDICATED_EXTRACTION_PROMPT'] = (
            '1' if force_dedicated_prompt else '0')
    for case in CASES:
        if only and case['name'] != only:
            continue
        email = {
            'id': f"bench-{case['name']}",
            'gmail_id': f"bench-{case['name']}",
            'subject': 'Text from you',
            'body': case['text'],
            'sender': 'bench',
            'source_sender': 'bench',
        }
        try:
            if parser_factory is not None:
                parser = parser_factory(user, db)
            else:
                from forward_in import _default_parser
                parser = _default_parser(
                    db, user, user.get('timezone') or 'America/New_York')
            parsed = parser.parse_emails([email]) or {}
        except Exception as e:                        # noqa: BLE001
            results.append({'case': case['name'], 'passed': False,
                            'error': f'{type(e).__name__}: {e}'})
            continue

        # RAW (pre-guard) capture. Without this the bench can detect a
        # missing date but not DIAGNOSE it: "the model returned 2" and
        # "the model returned 4 and a guard dropped 2" look identical in
        # the final output (consultant, 2026-07-28). _parse_batch is the
        # model's own answer before the post-extraction guard stack runs.
        raw_dates, raw_items = None, None
        try:
            raw = parser._parse_batch([email]) or {}
            raw_dates = sorted(set(_extracted_dates(raw)))
            raw_items = _count_items(raw)
        except Exception as e:                        # noqa: BLE001
            raw_dates = [f'raw-capture-failed: {type(e).__name__}']

        got_dates = _extracted_dates(parsed)
        missing = [d for d in (case.get('expect_dates') or [])
                   if d not in got_dates]
        n = _count_items(parsed)
        min_items = case.get('expect_min_items',
                             len(case.get('expect_dates') or []))
        # Bucket check: some content is date-complete but classified into
        # the wrong list entirely (a "save the date" mistaken for a to-do).
        # A missing date wouldn't have caught that -- the date is present,
        # just on an action_item instead of an event.
        event_titles = ' | '.join(
            (it.get('title') or '') for it in (parsed.get('events') or [])
            if isinstance(it, dict)).lower()
        action_tasks = ' | '.join(
            (it.get('task') or '') for it in (parsed.get('action_items') or [])
            if isinstance(it, dict)).lower()
        wrong_bucket = [
            s for s in (case.get('expect_events_not_actions') or [])
            if s.lower() not in event_titles or s.lower() in action_tasks]
        passed = (not missing) and n >= min_items and not wrong_bucket
        results.append({
            'case': case['name'],
            'note': case.get('note', ''),
            'passed': passed,
            'items': n,
            'expected_min_items': min_items,
            'expected_dates': case.get('expect_dates') or [],
            'got_dates': sorted(set(got_dates)),
            'missing_dates': missing,
            'wrong_bucket': wrong_bucket,
            'titles': _titles(parsed),
            # The diagnosis: if raw has the date and final doesn't, a GUARD
            # dropped it. If raw is missing it too, the MODEL under-extracted
            # and no guard change can help.
            'raw_dates_before_guards': raw_dates,
            'raw_item_count': raw_items,
            'diagnosis': _diagnose(case.get('expect_dates') or [],
                                   raw_dates, got_dates),
        })

    if force_dedicated_prompt is not None:
        import os as _os
        if _restore_flag is None:
            _os.environ.pop('SMS_DEDICATED_EXTRACTION_PROMPT', None)
        else:
            _os.environ['SMS_DEDICATED_EXTRACTION_PROMPT'] = _restore_flag

    passed = sum(1 for r in results if r.get('passed'))
    return {
        'ok': True,
        'dedicated_prompt_forced': force_dedicated_prompt,
        'passed': passed,
        'failed': len(results) - passed,
        'verdict': 'PASS' if passed == len(results) else 'FAIL',
        'results': results,
        'note': ('Runs the REAL parser (user_submitted=True) over frozen '
                 'founder screenshots. A missing date is the failure that '
                 'costs trust; extra items are acceptable.'),
    }
