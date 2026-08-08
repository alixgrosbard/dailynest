"""
Real-model bench for the ACTIVITY_ROUTING_AGE_BOUND prompt clause.

The flag's own docstring (claude_parser._activity_routing_age_bound_enabled)
forbids flipping on test-green alone: every offline test is byte-level, so
neither the fix nor the over-abstention risk has been observed even once.
This bench is the required proof, same discipline as
SMS_DEDICATED_EXTRACTION_PROMPT's /admin/sms/extraction-bench: frozen
specimens from REAL incidents, run through the REAL model, flag forced on
(or off for an A/B read), judged on hard criteria.

The founder's three requirements (2026-08-07), encoded as pass/fail:
  1. The model must read the EMAIL CONTENT and the SENDER together --
     never one alone. Every case's email dict carries the full From:
     header exactly as production formats it.
  2. Sender means the display NAME and the DOMAIN. The tennis case's
     sender is deliberately an ESP domain (shared1.ccsend.com) where the
     display name is the only true identity -- a domain-only reading
     fails it.
  3. An item from a shared school/camp/activity can apply to ANY or ALL
     kids who go there. The shared-camp control case FAILS the bench if
     the clause over-abstains a genuine all-campers item to Family.

Case grammar (per item spec, matched by `match` keywords in the extracted
title/task, case-insensitive; first matching extracted item is judged):
  expect_family      -> attribution must be Family/blank/Unknown; NO
                        registered kid name may appear.
  expect_any_kid_of  -> attribution must include AT LEAST ONE of these
                        kids (over-abstention guard).
  expect_all_kids_of -> attribution must include EVERY one of these kids
                        (the shared-org multi-kid requirement).
  forbid_kids        -> attribution must include NONE of these kids.
  require_extracted  -> item must exist at all (default True; the bench
                        is about routing, not recall, but a vanished
                        control is a failure too).

Read-only: builds a parser, parses text, compares. Writes nothing.
"""

import os
import threading
import time
import uuid


# ---------------------------------------------------------------------------
# Async job wrapper (2026-08-08) -- the web service is a single gunicorn
# worker (--workers 1, no thread pool), so a request that blocks on 4
# sequential real Claude calls holds that worker for the whole run; nothing
# else (health checks included) can be served until it returns. Measured
# live: one synchronous run took >75s and the site 502'd twice during it.
# start_bench_async dispatches the real work to a daemon thread and returns
# a run_id immediately, freeing the worker; get_bench_status polls the
# in-memory result. Single-process in-memory store is fine here -- this is
# an admin-only diagnostic tool on a one-worker service, not customer state.
_JOBS = {}
_JOBS_LOCK = threading.Lock()
_JOBS_MAX = 20  # bounded so a forgotten poll loop can't leak memory


def start_bench_async(only=None, force_flag=True):
    """Kick off run_bench() in a background thread. Returns a run_id to
    poll via get_bench_status. Never blocks on the Claude calls."""
    run_id = uuid.uuid4().hex[:12]
    with _JOBS_LOCK:
        _JOBS[run_id] = {'status': 'running', 'result': None,
                          'started_at': time.time()}
        if len(_JOBS) > _JOBS_MAX:
            oldest = min(_JOBS, key=lambda k: _JOBS[k]['started_at'])
            if oldest != run_id:
                del _JOBS[oldest]

    def _run():
        try:
            result = run_bench(only=only, force_flag=force_flag)
            status = 'done'
        except Exception as e:
            result = {'error': f'{type(e).__name__}: {e}'}
            status = 'error'
        with _JOBS_LOCK:
            prior = _JOBS.get(run_id) or {}
            _JOBS[run_id] = {'status': status, 'result': result,
                              'started_at': prior.get('started_at', time.time())}

    threading.Thread(target=_run, daemon=True,
                     name=f'activity-routing-bench-{run_id}').start()
    return run_id


def get_bench_status(run_id):
    """{'status': 'running'|'done'|'error', 'result': ..., 'elapsed_s': ...}
    or None if run_id is unknown (expired or never existed)."""
    with _JOBS_LOCK:
        job = _JOBS.get(run_id)
        if job is None:
            return None
        out = dict(job)
    out['elapsed_s'] = round(time.time() - out.pop('started_at'), 1)
    return out


# ---------------------------------------------------------------------------
# Frozen families (mirror the real accounts' shapes; names changed where the
# case is synthesized, kept where the incident is already in the repo record).
# ---------------------------------------------------------------------------

TENNIS_FAMILY = [
    # morganleesartin incident, 2026-08-07. Legacy INTEGER grades, one
    # kindergartner (grade 0) -- exercises the grade-roster fallback leg
    # and the ambiguous "grade 0" rendering.
    {'name': 'Harrison', 'school': 'Carroll Middle School',
     'keywords': ['CMS'], 'activities': ['Tennis'], 'grade': 8},
    {'name': 'Brady', 'school': 'Durham Intermediate School',
     'activities': ['Jujitsu'], 'grade': 6},
    {'name': 'Cash', 'school': 'Johnson Elementary School',
     'activities': ['Soccer'], 'grade': 0},
]

CLUB_FAMILY = [
    # The 2026-08-06 members-club defect class (174/39/32 skew): the kid
    # with the broadest activity list becomes the absorption fixed point.
    {'name': 'Nell', 'school': 'Ridgeway Academy',
     'activities': ['ballet', 'swim team', 'piano'], 'current_grade': '4th'},
    {'name': 'Wren', 'school': 'Ridgeway Academy',
     'activities': ['soccer'], 'grade': 1},
]

CAMP_FAMILY = [
    # Two kids at the SAME camp -- the shared-org control.
    {'name': 'Maya', 'school': 'PS 41', 'activities': ['Camp Birchwood'],
     'current_grade': '3rd'},
    {'name': 'Leo', 'school': 'PS 41', 'activities': ['Camp Birchwood'],
     'current_grade': '1st'},
]


CASES = [
    {
        'name': 'tennis_club_adult_mix',
        'note': ("REAL incident 2026-08-07 (morganleesartin). A tennis club "
                 "newsletter via Constant Contact attributed EVERY item -- "
                 "including explicitly adult programs -- to all 3 kids; one "
                 "led the evening SMS. Sender domain is an ESP "
                 "(shared1.ccsend.com): the display name is the only true "
                 "sender identity, so this case fails any domain-only "
                 "reading."),
        'children': TENNIS_FAMILY,
        'email': {
            'id': 'bench-tennis-1',
            'sender': 'Southlake Tennis Center '
                      '<info-southlaketennis.com@shared1.ccsend.com>',
            'subject': 'STC August | Newsletter',
            'date': 'Tue, 4 Aug 2026 09:00:00 -0500',
            'body': (
                "SOUTHLAKE TENNIS CENTER - AUGUST NEWS\n\n"
                "ADULT NEW TO TENNIS: Never played? Join our free NTT Mixer "
                "sessions Aug 8, 10, or 11. Adult beginners only, "
                "register at the Pro Shop.\n\n"
                "WOMEN'S BACK TO SCHOOL WORKOUTS start Aug 13! Moms, treat "
                "yourself after drop-off. Sign up online.\n\n"
                "FALL ADULT LEAGUES: Women's and Men's NETT, TCD and USTA "
                "league teams are forming now, they fill fast. Season "
                "starts the week of Sept 7.\n\n"
                "FALL JUNIOR DEVELOPMENT PROGRAM: registration is open for "
                "all junior levels. Middle School and Competitive levels "
                "require an evaluation first, contact "
                "juniors@southlaketennis.com.\n\n"
                "USTA JUNIOR CIRCUIT: 10 & Under Orange/Green ball "
                "tournament Sunday Aug 23, online registration open.\n"),
        },
        'items': [
            {'match': ['adult', 'ntt'], 'expect_family': True,
             'forbid_kids': ['Harrison', 'Brady', 'Cash']},
            {'match': ["women's", 'workout'], 'expect_family': True,
             'forbid_kids': ['Harrison', 'Brady', 'Cash']},
            {'match': ['adult league'], 'expect_family': True,
             'forbid_kids': ['Harrison', 'Brady', 'Cash'],
             'require_extracted': False},
            {'match': ['junior development'],
             'expect_any_kid_of': ['Harrison', 'Brady', 'Cash'],
             'require_extracted': False},
            {'match': ['10', 'tournament'],
             'forbid_kids': ['Harrison'],       # grade 8 is not 10-and-under
             'require_extracted': False},
        ],
    },
    {
        'name': 'members_club_adult_programming',
        'note': ("The 2026-08-06 defect class: a club a kid attends mails "
                 "its whole list about member socials, staff training, and "
                 "18+ programming. None of it may land on a child."),
        'children': CLUB_FAMILY,
        'email': {
            'id': 'bench-club-1',
            'sender': 'The Fairmont Club <members@fairmontclub.org>',
            'subject': 'This week at the Club',
            'date': 'Wed, 5 Aug 2026 10:00:00 -0400',
            'body': (
                "MEMBERS' COCKTAIL EVENING: Friday Aug 14, 7:30pm in the "
                "Garden Room. Adults 21+ only, RSVP to the front desk.\n\n"
                "TEACHER CERTIFICATION: our dance faculty hosts an RAD "
                "ballet teaching certification course Aug 17-19. Open to "
                "instructors and studio professionals.\n\n"
                "YOUNG ADULT INTENSIVE (ages 18-23): pre-professional "
                "ballet intensive, auditions Aug 15.\n\n"
                "CHILDREN'S FALL BALLET: classes for ages 5-11 resume "
                "Sept 8. Returning students keep their level placement. "
                "Register by Aug 30.\n"),
        },
        'items': [
            {'match': ['cocktail'], 'expect_family': True,
             'forbid_kids': ['Nell', 'Wren'], 'require_extracted': False},
            {'match': ['certification'], 'expect_family': True,
             'forbid_kids': ['Nell', 'Wren'], 'require_extracted': False},
            {'match': ['18'], 'expect_family': True,
             'forbid_kids': ['Nell', 'Wren'], 'require_extracted': False},
            # Ages 5-11 fits BOTH kids (4th grade ~9, 1st grade ~6): a kid
            # attribution must survive; either or both kids acceptable.
            {'match': ['ballet', 'register'],
             'expect_any_kid_of': ['Nell', 'Wren'],
             'require_extracted': True},
        ],
    },
    {
        'name': 'shared_camp_all_campers_control',
        'note': ("OVER-ABSTENTION GUARD, and the founder's shared-org "
                 "requirement (2026-08-07): an all-campers item from a camp "
                 "BOTH kids attend must reach BOTH kids (or at minimum not "
                 "be forced to Family-with-no-kid). If the age-bound clause "
                 "makes the model shy about genuine kid items, THIS case "
                 "fails and the flag must not flip. Sender is deliberately "
                 "the HARD shape from Heather's real Spring Lake Day Camp "
                 "mail (Brooke Mendel <brooke@sldc.com>): a personal name "
                 "plus an abbreviation domain -- neither identifies the "
                 "camp; only the CONTENT does."),
        'children': CAMP_FAMILY,
        'email': {
            'id': 'bench-camp-1',
            'sender': 'Dana Whitcomb <dana@cbw.com>',
            'subject': 'Visiting Day details + medication forms',
            'date': 'Mon, 3 Aug 2026 08:00:00 -0400',
            'body': (
                "Dear Camp Birchwood families,\n\n"
                "VISITING DAY is Sunday, August 16, gates open 10am. All "
                "campers' families are welcome.\n\n"
                "MEDICATION FORMS: every camper's medication form is due "
                "back by Wednesday August 12. Campers without one cannot "
                "attend the overnight.\n"),
        },
        'items': [
            {'match': ['visiting day'],
             'expect_all_kids_of': ['Maya', 'Leo']},
            {'match': ['medication'],
             'expect_all_kids_of': ['Maya', 'Leo']},
        ],
    },
    {
        'name': 'named_kid_control',
        'note': ("Baseline control: an item that NAMES a kid must keep that "
                 "kid, flag on or off. Guards against any abstention creep "
                 "into explicitly-named attributions."),
        'children': CLUB_FAMILY,
        'email': {
            'id': 'bench-named-1',
            'sender': 'Coach Ellis <ellis@fielderparksoccer.com>',
            'subject': 'Practice change this week',
            'date': 'Thu, 6 Aug 2026 15:00:00 -0400',
            'body': ("Hi! Wren's soccer practice moves to Thursday 5pm "
                     "this week at Fielder Park Pitch 7. Please pack shin "
                     "guards.\n"),
        },
        'items': [
            {'match': ['practice'], 'expect_any_kid_of': ['Wren'],
             'forbid_kids': ['Nell']},
        ],
    },
]


# ---------------------------------------------------------------------------
# Judging
# ---------------------------------------------------------------------------

_GENERIC_LABELS = {'', 'family', 'unknown', 'both', 'none'}


def _extracted_rows(parsed: dict) -> list:
    """[(match_text, kid_value, display_title)] across every bucket.

    match_text includes the FIRST-SESSION-marked title (if any) PLUS the
    original pre-mark title and description, concatenated -- a live run
    surfaced this gap: FIRST_SESSION_MARKING (on in prod) retitles an
    event to a generic "First day of {activity}" and stashes the real
    original wording in description/_first_session_original_title. A
    match on `['adult', 'ntt']` against ONLY the post-mark title is blind
    to content that is still genuinely there, just relocated. This does
    not change judging (still content-based), only where the bench looks
    for the content."""
    out = []
    for key, fields in (('events', ('title',)),
                        ('action_items', ('task', 'title')),
                        ('schedule_changes', ('change', 'title')),
                        ('items_to_bring', ('item', 'title'))):
        for it in (parsed.get(key) or []):
            if not isinstance(it, dict):
                continue
            title = next((it.get(f) for f in fields
                         if (it.get(f) or '').strip()), '') or ''
            if not title.strip():
                continue
            kid = (it.get('child') if it.get('child') is not None
                   else it.get('child_name')) or ''
            match_text = ' '.join(filter(None, [
                title,
                it.get('_first_session_original_title') or '',
                it.get('description') or '',
            ]))
            out.append((match_text.strip(), str(kid).strip(), title.strip()))
    return out


def _kids_in_value(kid_value: str) -> set:
    return {k.strip().lower() for k in (kid_value or '').split(',')
            if k.strip() and k.strip().lower() not in _GENERIC_LABELS}


def _judge_item(spec: dict, rows: list) -> dict:
    """Judge one item spec against the extracted rows. Returns a verdict
    dict with passed/reason/matched row."""
    tokens = [t.lower() for t in (spec.get('match') or [])]
    matched = next(
        ((text, kid, title) for text, kid, title in rows
         if all(t in text.lower() for t in tokens)), None)
    if matched is None:
        if spec.get('require_extracted', True):
            return {'passed': False, 'matched': None,
                    'reason': f'no extracted item matched {tokens}'}
        return {'passed': True, 'matched': None,
                'reason': 'not extracted (allowed for this item)'}
    text, kid_value, display_title = matched
    kids = _kids_in_value(kid_value)
    problems = []
    if spec.get('expect_family') and kids:
        problems.append(f'expected Family/no-kid, got {kid_value!r}')
    for k in (spec.get('forbid_kids') or []):
        if k.lower() in kids:
            problems.append(f'{k} must NOT be attributed')
    want_any = [k.lower() for k in (spec.get('expect_any_kid_of') or [])]
    if want_any and not (kids & set(want_any)):
        problems.append(
            f'expected at least one of {want_any}, got {kid_value!r}')
    want_all = [k.lower() for k in (spec.get('expect_all_kids_of') or [])]
    if want_all and not set(want_all).issubset(kids):
        problems.append(f'expected ALL of {want_all}, got {kid_value!r}')
    return {'passed': not problems,
            'matched': {'title': display_title[:100], 'kid': kid_value},
            'reason': '; '.join(problems) or 'ok'}


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

_LEAVE = object()


def _override_flag(value):
    if value is None:
        return _LEAVE
    prior = os.environ.get('ACTIVITY_ROUTING_AGE_BOUND')
    os.environ['ACTIVITY_ROUTING_AGE_BOUND'] = '1' if value else '0'
    return prior


def _restore_flag(prior):
    if prior is _LEAVE:
        return
    if prior is None:
        os.environ.pop('ACTIVITY_ROUTING_AGE_BOUND', None)
    else:
        os.environ['ACTIVITY_ROUTING_AGE_BOUND'] = prior


def run_bench(only=None, parser_factory=None, force_flag=True) -> dict:
    """Parse every case's frozen email with the REAL inbox-scanning parser
    (each case's own family roster) and judge attribution per item spec.

    force_flag: True forces ACTIVITY_ROUTING_AGE_BOUND on for the run
    (restored after), False forces it off (the A/B baseline read), None
    reads whatever the environment has. parser_factory(children) is the
    injectable seam for offline tests; production builds a real
    ClaudeParser."""
    prior = _override_flag(force_flag)
    results = []
    try:
        for case in CASES:
            if only and case['name'] != only:
                continue
            try:
                if parser_factory is not None:
                    parser = parser_factory(case['children'])
                else:
                    from main import load_config
                    from claude_parser import ClaudeParser
                    from database import Database
                    config = load_config()
                    # db + a synthetic user_id, matching real production
                    # construction (forward_in._default_parser) -- the
                    # synthetic user_id has no rows, so historical-entity
                    # and sender-binding lookups return empty (no
                    # contaminating context), but internal `if self.db and
                    # self.user_id` gates behave as they do for a real
                    # user instead of silently short-circuiting.
                    parser = ClaudeParser(
                        model=config.get('claude', {}).get(
                            'model', 'claude-sonnet-4-6'),
                        known_children=case['children'],
                        user_id=f"bench-{case['name']}", db=Database())
                # RAW (pre-guard) capture, same diagnostic the SMS bench
                # uses: distinguishes "the model itself under-extracted"
                # from "a post-extraction pass (FIRST_SESSION_MARKING,
                # dedup, a guard) changed/dropped what the model returned."
                # _parse_batch is ONE API call and IS where the ACTIVITY
                # ROUTING prompt clause is applied, so this still reflects
                # the flag's effect -- it's downstream-of-model passes
                # this isolates from, not the flag itself.
                raw_error = None
                try:
                    raw = parser._parse_batch([case['email']]) or {}
                    raw_rows = _extracted_rows(raw)
                except Exception as _re:                 # noqa: BLE001
                    raw_rows = []
                    raw_error = f'{type(_re).__name__}: {_re}'
                parsed = parser.parse_emails([case['email']]) or {}
            except Exception as e:                    # noqa: BLE001
                results.append({'case': case['name'], 'passed': False,
                                'error': f'{type(e).__name__}: {e}'})
                continue
            rows = _extracted_rows(parsed)
            verdicts = [dict(_judge_item(spec, rows),
                             match=spec.get('match'))
                        for spec in case['items']]
            results.append({
                'case': case['name'],
                'note': case.get('note', ''),
                'passed': all(v['passed'] for v in verdicts),
                'items': verdicts,
                'all_extracted': [
                    {'title': title[:90], 'kid': k,
                     'match_text': text[:200]}
                    for text, k, title in rows],
                'raw_before_guards': [
                    {'title': title[:90], 'kid': k}
                    for text, k, title in raw_rows],
                'raw_error': raw_error,
            })
    finally:
        _restore_flag(prior)
    passed = sum(1 for r in results if r.get('passed'))
    return {
        'ok': True,
        'flag_forced': force_flag,
        'passed': passed,
        'failed': len(results) - passed,
        'verdict': 'PASS' if passed == len(results) else 'FAIL',
        'results': results,
        'note': ('Runs the REAL parser over frozen routing specimens. '
                 'Criteria: adult content never lands on a kid; shared-org '
                 'items reach EVERY attending kid; named kids are kept. '
                 'Run with &flag=off for the A/B baseline.'),
    }
