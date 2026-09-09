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
        'name': 'rsvp_deadline_stays_a_task',
        'note': ("The fail-direction control for the case above, and the one "
                 "that matters more. Wrongly turning a real task into an "
                 "event means a parent is never told to DO something. A "
                 "dated RSVP ask must STAY an action item even with the "
                 "occurrence rule on."),
        'text': ("Jack is invited to Maya's birthday party!\n"
                 "Sunday, October 4 at 2pm, Chelsea Piers\n"
                 "Please RSVP by Friday, September 25."),
        'expect_dates': ['2026-09-25'],
        'expect_action_dates': ['2026-09-25'],
        'forbid_event_dates': ['2026-09-25'],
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
        'note': ("Founder screenshot 2026-08-02 (the real flyer text). "
                 "'Save the date for One More Day of Camp, Sun Oct 4' "
                 "landed as an ACTION ITEM (a to-do with no real deadline) "
                 "instead of an EVENT on Oct 4 -- 'save the date' reads as "
                 "an instruction, but the occasion is the thing to "
                 "remember. Pins the bucket, not just the date: the old "
                 "date-only contract passed this defect silently. Also "
                 "exercised by the deadline-vs-occurrence rule "
                 "(DEADLINE_VS_OCCURRENCE_RULE; run with &rule=on). "
                 "Absolute-date case, goes stale after 2026-10-04."),
        'text': (
            "One More Day of Camp\n"
            "this Fall!\n"
            "Join us for one more day of sports, arts & crafts, "
            "rockclimbing, air games, matrix, go-carts, archery, "
            "ramazone, hayrides, and much more!\n"
            "SUNDAY, OCTOBER 4TH\n"
            "Save the Date!"),
        'expect_dates': ['2026-10-04'],
        # Right date, RIGHT BUCKET — and no residual to-do echo of the
        # occasion (a dateless 'Save the date...' task would still be the
        # founder's complaint, so forbid the title in actions outright).
        'expect_event_dates': ['2026-10-04'],
        'forbid_action_dates': ['2026-10-04'],
        'forbid_action_titles': ['camp'],
    },
    {
        'name': 'maple_room_multi_topic_zero_extraction',
        'note': ("Founder screenshot 2026-08-03. A WhatsApp group chat "
                 "mixing an invitation-card-style party invite, a coach's "
                 "schedule note, a video-share aside, a 'cleats' aside, "
                 "and a no-deadline order announcement. REAL production "
                 "run (debug capture id 36, 2026-08-03 15:12) returned "
                 "ZERO items across every bucket and a false 'quiet day' "
                 "summary -- the reply said 'I couldn't find a date or "
                 "to-do in that one' despite 4 clean dated items. This "
                 "bench case exists to see whether the model itself "
                 "returned nothing (raw_dates empty) or a guard stripped "
                 "a real extraction (raw has dates, final doesn't) --  "
                 "the exact diagnostic this bench was built for."),
        'text': (
            "Dana Whitfield\n"
            "YOU'RE INVITED\n"
            "Maya turns 8!\n"
            "Sunday, November 8th\n"
            "2:00 - 4:00 PM - Chelsea Piers Field House\n"
            "Whole class is invited! Please RSVP by Friday Oct 30 so we "
            "can give a headcount. No gifts, $45 per family covers pizza "
            "+ skate rental. Room 214 moms I'm looking at you\n\n"
            "Coach Rob\n"
            "Team - practice this Thursday moves to 5:45, not 5:15 "
            "(field conflict). Same field. Also marking your calendars "
            "now: no practice Wednesday Nov 11, Veterans Day.\n\n"
            "Karen Voss\n"
            "The recital video from June 12 is FINALLY up, link in the "
            "drive folder, worth the wait\n\n"
            "Mike Chen\n"
            "Jack left his cleats at the field again. I've got them, "
            "I'll bring them Thursday\n\n"
            "Dana Whitfield\n"
            "Also spirit wear orders are open! $45 per family, form "
            "went home in backpacks. No deadline yet, I'll post when "
            "they give us one"),
        'expect_dates': ['2026-08-06', '2026-10-30', '2026-11-08',
                         '2026-11-11'],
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


def _bucket_dates(parsed: dict, bucket: str) -> list:
    """Dates carried by ONE bucket only. Lets a case assert not just that a
    date came back but that it came back in the right SHAPE — an occurrence
    date on an event, a deadline on an action item. Nothing else in the suite
    can check that: every offline SMS test injects the parsed result."""
    field = {'events': 'date', 'schedule_changes': 'date',
             'action_items': 'deadline', 'items_to_bring': 'date_needed'
             }.get(bucket, 'date')
    out = []
    for it in (parsed.get(bucket) or []):
        if isinstance(it, dict):
            d = (it.get(field) or '')[:10]
            if d:
                out.append(d)
    return out


def _bucket_violations(case: dict, parsed: dict) -> list:
    """Every bucket expectation this case declared and did not get. Empty list
    = clean. THE one assertion vocabulary for right-bucket checks (2026-08-02
    reconciliation of two parallel inventions: the date-directional fields
    below absorbed 055067d's title-pair `expect_events_not_actions` — its
    'must land in events' half maps to expect_event_dates, its 'must not be
    an action' half to forbid_action_dates + forbid_action_titles).

    A 'forbid' hit is the fail-direction check: an RSVP deadline showing up
    as an event means a parent is never asked to do it. forbid_action_titles
    (case-insensitive substring against action task text) exists for the
    residual-echo shape a date check cannot see: a DATELESS 'Save the date
    for X' to-do alongside the correct event would still be the founder's
    complaint."""
    ev = _bucket_dates(parsed, 'events')
    ac = _bucket_dates(parsed, 'action_items')
    bad = []
    for d in (case.get('expect_event_dates') or []):
        if d not in ev:
            bad.append(f'{d} expected on an EVENT, was not')
    for d in (case.get('expect_action_dates') or []):
        if d not in ac:
            bad.append(f'{d} expected on an ACTION ITEM, was not')
    for d in (case.get('forbid_action_dates') or []):
        if d in ac:
            bad.append(f'{d} must NOT be an action item (it is an occurrence)')
    for d in (case.get('forbid_event_dates') or []):
        if d in ev:
            bad.append(f'{d} must NOT be an event (it is a deadline)')
    action_text = ' | '.join(
        (it.get('task') or '') for it in (parsed.get('action_items') or [])
        if isinstance(it, dict)).lower()
    for s in (case.get('forbid_action_titles') or []):
        if s.lower() in action_text:
            bad.append(f'{s!r} must NOT appear in any action item task')
    return bad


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
    """Name WHERE a date was lost, so the next fix targets the right layer.

    raw_dates is None only when the raw capture itself never ran/failed;
    an empty LIST [] means the raw call succeeded and the model genuinely
    returned nothing -- a real, diagnosable "MODEL UNDER-EXTRACTED" case,
    not an unknown one (bug found 2026-08-03: `not raw_dates` treated a
    real empty list the same as a failed capture, always reporting
    "unknown" for a hard zero-extraction case)."""
    if not expected:
        return 'n/a'
    if raw_dates is None or (raw_dates and str(raw_dates[0]).startswith(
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


_LEAVE = object()


def _override_env(name, value):
    """Set/clear one env flag for the duration of a bench run and return the
    prior raw value so the caller can restore it exactly. value=None means
    'leave alone' and returns the sentinel _LEAVE."""
    import os as _os
    if value is None:
        return _LEAVE
    prior = _os.environ.get(name)
    _os.environ[name] = '1' if value else '0'
    return prior


def _restore_env(name, prior):
    import os as _os
    if prior is _LEAVE:
        return
    if prior is None:
        _os.environ.pop(name, None)
    else:
        _os.environ[name] = prior


def run_bench(db, user, only=None, parser_factory=None,
             force_dedicated_prompt=None, force_event_vs_task=None,
             force_oneshot=None) -> dict:
    """Parse every case with the REAL user-submitted parser and report
    pass/fail per case. parser_factory is an injectable seam so the unit
    test can run offline; production passes None and gets the real one.

    force_dedicated_prompt: True/False temporarily overrides the
    SMS_DEDICATED_EXTRACTION_PROMPT env flag for this run only (restored
    after), so the bench can prove the new prompt BEFORE flipping it on
    for real traffic — the whole reason this bench exists. None reads
    whatever is actually set in the environment.

    force_event_vs_task: same seam for DEADLINE_VS_OCCURRENCE_RULE (the
    deadline-vs-occurrence bucket rule, default OFF). With it off, the
    save_the_date_is_an_event case is EXPECTED to fail — that failure is
    the reproduction of the founder's bug. Force it on to prove the fix
    before the flag is flipped for real traffic.

    force_oneshot: same seam for SUBMITTED_ONESHOT_EXTRACT (Phase 2.1). The
    flag swaps ONLY the extraction call inside claude_parser._parse_batch_
    single onto the 2.0 writer client (submitted_extract.
    extract_submitted_buckets); the entire post-extraction contract
    (routing, promoters, audience veto, dedup, past-date filter, urgency
    recompute, summary) runs unchanged either way, since the real parser
    this bench builds owns all of it. True forces the 2.0 extraction
    engine before flipping the flag for real traffic; False forces the 1.0
    dedicated-prompt extraction for an honest A/B even after the flag is
    on in prod; None reads whatever is actually set. Because the rest of
    the pipeline is held constant, this is a clean A/B on the extraction
    engine alone."""
    results = []
    _restore_flag = _override_env('SMS_DEDICATED_EXTRACTION_PROMPT',
                                  force_dedicated_prompt)
    _restore_rule = _override_env('DEADLINE_VS_OCCURRENCE_RULE',
                                  force_event_vs_task)
    _restore_oneshot = _override_env('SUBMITTED_ONESHOT_EXTRACT',
                                     force_oneshot)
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
        raw_dates, raw_items, raw_model_response = None, None, None
        try:
            raw = parser._parse_batch([email]) or {}
            raw_dates = sorted(set(_extracted_dates(raw)))
            raw_items = _count_items(raw)
            # On a hard zero, surface the model's actual raw text (bench
            # 2026-08-03) -- a zero-item result is otherwise
            # indistinguishable between "the model confidently said
            # nothing applies" and "JSON parse failed silently."
            if raw_items == 0:
                raw_model_response = getattr(
                    parser, '_last_user_submitted_raw', None)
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
        # just on an action_item instead of an event. One vocabulary for
        # every right-bucket assertion; see _bucket_violations.
        bucket_bad = _bucket_violations(case, parsed)
        passed = (not missing) and n >= min_items and not bucket_bad
        results.append({
            'case': case['name'],
            'note': case.get('note', ''),
            'passed': passed,
            'items': n,
            'expected_min_items': min_items,
            'expected_dates': case.get('expect_dates') or [],
            'got_dates': sorted(set(got_dates)),
            'missing_dates': missing,
            'bucket_violations': bucket_bad,
            'event_dates': sorted(set(_bucket_dates(parsed, 'events'))),
            'action_dates': sorted(set(_bucket_dates(parsed, 'action_items'))),
            'titles': _titles(parsed),
            'raw_model_response': raw_model_response,
            # The diagnosis: if raw has the date and final doesn't, a GUARD
            # dropped it. If raw is missing it too, the MODEL under-extracted
            # and no guard change can help.
            'raw_dates_before_guards': raw_dates,
            'raw_item_count': raw_items,
            'diagnosis': _diagnose(case.get('expect_dates') or [],
                                   raw_dates, got_dates),
        })

    _restore_env('SMS_DEDICATED_EXTRACTION_PROMPT', _restore_flag)
    _restore_env('DEADLINE_VS_OCCURRENCE_RULE', _restore_rule)
    _restore_env('SUBMITTED_ONESHOT_EXTRACT', _restore_oneshot)

    passed = sum(1 for r in results if r.get('passed'))
    return {
        'ok': True,
        'dedicated_prompt_forced': force_dedicated_prompt,
        'event_vs_task_rule_forced': force_event_vs_task,
        'oneshot_forced': force_oneshot,
        'passed': passed,
        'failed': len(results) - passed,
        'verdict': 'PASS' if passed == len(results) else 'FAIL',
        'results': results,
        'note': ('Runs the REAL parser (user_submitted=True) over frozen '
                 'founder screenshots. A missing date is the failure that '
                 'costs trust; extra items are acceptable.'),
    }
