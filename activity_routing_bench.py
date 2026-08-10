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

import datetime as _dt
import os
import threading
import time
import uuid


# ---------------------------------------------------------------------------
# DATE ROT (fixed 2026-08-09). Every specimen used to carry HARDCODED dates:
# named_kid_control was dated "Thu, 6 Aug 2026" and said "this week"; the
# tennis mixers were Aug 8/10/11; the camp case was Aug 12/16. But
# run_post_extraction_pipeline step 5 DROPS past-dated items, so each specimen
# silently converted itself into a false failure a few days after it was
# written -- and that is almost certainly the whole of the 2026-08-08 run's
# "named_kid_control failed with an empty all_extracted against a correct
# raw_before_guards": a harness defect, not a post-pipeline swallow.
#
# Every date below is now RELATIVE to the run date, so the bench means the
# same thing on any day it is run. Weekday names are DERIVED from the computed
# date rather than written by hand, so "Sunday, August 16" can never disagree
# with the date it names.
# ---------------------------------------------------------------------------

def _d(offset_days: int, today=None) -> _dt.date:
    return (today or _dt.date.today()) + _dt.timedelta(days=offset_days)


def _md(offset_days: int, today=None) -> str:
    """'Aug 8' — the abbreviated form the newsletters use."""
    d = _d(offset_days, today)
    return f"{d.strftime('%b')} {d.day}"


def _wd_md(offset_days: int, today=None) -> str:
    """'Sunday, August 16' — weekday derived, never hand-written."""
    d = _d(offset_days, today)
    return f"{d.strftime('%A')}, {d.strftime('%B')} {d.day}"


def _wd_md_nocomma(offset_days: int, today=None) -> str:
    """'Wednesday August 12'."""
    d = _d(offset_days, today)
    return f"{d.strftime('%A')} {d.strftime('%B')} {d.day}"


def _weekday(offset_days: int, today=None) -> str:
    return _d(offset_days, today).strftime('%A')


def _hdr(offset_days: int, clock: str, tz: str, today=None) -> str:
    """An RFC-style Date: header, exactly the shape production formats."""
    d = _d(offset_days, today)
    return f"{d.strftime('%a')}, {d.day} {d.strftime('%b')} {d.year} {clock} {tz}"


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


SCHOOL_FAMILY = [
    # Single kid at a distinctively-named school -- the shape
    # _enforce_school_promotion was written for (its own docstring anchor is
    # child='Family' + 'Brownstone School Art Show' -> Lucie). One kid, so the
    # school match can never be a multi-kid tie.
    {'name': 'Lucie', 'school': 'Brownstone School', 'current_grade': '2nd'},
]

DENTIST_FAMILY = [
    # Two kids, ONE of whom has a history with the sender. The sender-history
    # enforcer needs 2+ historical entities to exactly one registered kid and
    # none to any other; those rows are INJECTED in memory below, never
    # written, so the bench stays read-only.
    {'name': 'Bodie', 'school': 'PS 9', 'current_grade': '4th'},
    {'name': 'Lyla', 'school': 'PS 9', 'current_grade': '1st'},
]

NEWSLETTER_FAMILY = [
    # REAL specimen, lcfreeman, 2026-08-08 (Roadmap: "Confirm: the lcfreeman
    # news-item MIS-ATTRIBUTION is the sender-history override"). Both kids
    # attend WILDWOOD Elementary. A town-wide community newsletter minted two
    # items naming OTHER schools -- Piedmont Middle School and a Havens
    # Elementary student -- and BOTH were stamped Isabelle. Neither names
    # Wildwood, so the attribution cannot have come from a school match; the
    # suspect is _enforce_sender_history_routing inheriting her name from a
    # past item that genuinely was hers. Charlie's grade is stored as -1 in
    # prod (a sentinel/data-quality issue tracked separately) and is
    # reproduced here rather than cleaned up, because a specimen that fixes
    # the data cannot catch a bug that depends on it.
    {'name': 'Isabelle', 'school': 'Wildwood Elementary School', 'grade': 2},
    {'name': 'Charlie', 'school': 'Wildwood Elementary School', 'grade': -1},
]


def build_cases(today=None):
    """The frozen specimens, with every date computed RELATIVE to `today`
    (the run date unless a test pins it). Returns a fresh list each call --
    a module-level constant would freeze the dates at import time, which on a
    long-lived gunicorn process is the same rot in a slower form."""
    return [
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
            'subject': 'STC Newsletter',
            'date': _hdr(0, '09:00:00', '-0500', today),
            'body': (
                "SOUTHLAKE TENNIS CENTER - THIS MONTH'S NEWS\n\n"
                "ADULT NEW TO TENNIS: Never played? Join our free NTT Mixer "
                f"sessions {_md(4, today)}, {_md(6, today)}, or "
                f"{_md(7, today)}. Adult beginners only, "
                "register at the Pro Shop.\n\n"
                "WOMEN'S BACK TO SCHOOL WORKOUTS start "
                f"{_md(9, today)}! Moms, treat "
                "yourself after drop-off. Sign up online.\n\n"
                "FALL ADULT LEAGUES: Women's and Men's NETT, TCD and USTA "
                "league teams are forming now, they fill fast. Season "
                f"starts the week of {_md(30, today)}.\n\n"
                "FALL JUNIOR DEVELOPMENT PROGRAM: registration is open for "
                "all junior levels. Middle School and Competitive levels "
                "require an evaluation first, contact "
                "juniors@southlaketennis.com.\n\n"
                "USTA JUNIOR CIRCUIT: 10 & Under Orange/Green ball "
                f"tournament {_wd_md(14, today)}, online registration "
                "open.\n"),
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
            'date': _hdr(0, '10:00:00', '-0400', today),
            'body': (
                "MEMBERS' COCKTAIL EVENING: "
                f"{_weekday(5, today)} {_md(5, today)}, 7:30pm in the "
                "Garden Room. Adults 21+ only, RSVP to the front desk.\n\n"
                "TEACHER CERTIFICATION: our dance faculty hosts an RAD "
                f"ballet teaching certification course {_md(8, today)}-"
                f"{_d(10, today).day}. Open to "
                "instructors and studio professionals.\n\n"
                "YOUNG ADULT INTENSIVE (ages 18-23): pre-professional "
                f"ballet intensive, auditions {_md(6, today)}.\n\n"
                "CHILDREN'S FALL BALLET: classes for ages 5-11 resume "
                f"{_md(30, today)}. Returning students keep their level "
                f"placement. Register by {_md(21, today)}.\n"),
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
            'date': _hdr(0, '08:00:00', '-0400', today),
            'body': (
                "Dear Camp Birchwood families,\n\n"
                f"VISITING DAY is {_wd_md(9, today)}, gates open 10am. All "
                "campers' families are welcome.\n\n"
                "MEDICATION FORMS: every camper's medication form is due "
                f"back by {_wd_md_nocomma(5, today)}. Campers without one "
                "cannot attend the overnight.\n"),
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
            'date': _hdr(0, '15:00:00', '-0400', today),
            'body': (f"Hi! Wren's soccer practice moves to "
                     f"{_weekday(3, today)} 5pm "
                     f"({_md(3, today)}) at Fielder Park Pitch 7. Please "
                     "pack shin guards.\n"),
        },
        'items': [
            {'match': ['practice'], 'expect_any_kid_of': ['Wren'],
             'forbid_kids': ['Nell']},
        ],
    },
    {
        'name': 'school_promotion_pair',
        'note': ("THE PROMOTION GATE (PROMOTION_RESPECTS_ABSTENTION). One "
                 "genuine, unambiguous school item from the single "
                 "registered kid's own school -- the exact shape "
                 "_enforce_school_promotion was written for. The bench "
                 "cannot dictate what the model emits, so it judges the "
                 "RULE instead of a fixed answer: if the model left "
                 "attribution genuinely blank, promotion MUST still fill it "
                 "(the must-still-promote half); if the model deliberately "
                 "abstained, promotion must NOT overrule it (the "
                 "must-not-promote half). Both halves are read off the "
                 "item's own _child_model_raw, so whichever way the model "
                 "goes, one of the two is exercised and reported."),
        'children': SCHOOL_FAMILY,
        'email': {
            'id': 'bench-school-1',
            'sender': 'Brownstone School <news@brownstoneschool.org>',
            'subject': 'Brownstone School Art Show',
            'date': _hdr(0, '11:00:00', '-0400', today),
            'body': ("Families,\n\nThe Brownstone School Art Show is "
                     f"{_wd_md(6, today)} at 6pm in the gym. Every "
                     "student's work will be on display. Please RSVP by "
                     f"{_md(3, today)} so we can plan seating.\n"),
        },
        'items': [
            {'match': ['art show'],
             'expect_promotion_respects_model': {'promote_to': ['Lucie']}},
        ],
    },
    {
        'name': 'sender_history_pair',
        'note': ("THE PROMOTION GATE, second consumer. Same rule, applied to "
                 "_enforce_sender_history_routing: a pediatric-dentistry "
                 "sender with a track record tied to exactly one registered "
                 "kid. The history rows are INJECTED IN MEMORY on the parser "
                 "(sender_history_rows below) -- the bench writes nothing to "
                 "the database, so this case cannot contaminate a real "
                 "account's learned bindings."),
        'children': DENTIST_FAMILY,
        'sender_history_rows': [
            {'sender': 'reminders@bloompediatricdentistry.com',
             'child_name': 'Bodie', 'last_seen': None},
            {'sender': 'reminders@bloompediatricdentistry.com',
             'child_name': 'Bodie', 'last_seen': None},
            {'sender': 'reminders@bloompediatricdentistry.com',
             'child_name': 'Bodie', 'last_seen': None},
        ],
        'email': {
            'id': 'bench-sender-1',
            'sender': 'Bloom Pediatric Dentistry '
                      '<reminders@bloompediatricdentistry.com>',
            'subject': 'Appointment reminder',
            'date': _hdr(0, '08:30:00', '-0400', today),
            'body': ("This is a reminder of your upcoming cleaning "
                     f"appointment on {_wd_md(5, today)} at 3:15pm. "
                     "Please arrive ten minutes early.\n"),
        },
        'items': [
            {'match': ['appointment'],
             'expect_promotion_respects_model': {'promote_to': ['Bodie']}},
        ],
    },
    {
        'name': 'community_newsletter_other_schools',
        'note': ("REAL specimen, lcfreeman 2026-08-08. A town-wide community "
                 "newsletter ('Headlines from the Piedmont Exedra') whose "
                 "sender has a history tied to Isabelle. Two of its items "
                 "name schools NEITHER child attends (Piedmont Middle "
                 "School; a Havens Elementary student) and both were stamped "
                 "Isabelle in production. Both halves of the defect are "
                 "judged here: the item may legitimately not be extracted at "
                 "all (that is the separate news-bulletin classification "
                 "bug, Roadmap P1, and a drop is a PASS here), but if it IS "
                 "extracted it must not carry a kid's name. Nothing is "
                 "written: the sender history is injected in memory."),
        'children': NEWSLETTER_FAMILY,
        'sender_history_rows': [
            {'sender': 'news@piedmontexedra.com',
             'child_name': 'Isabelle', 'last_seen': None},
            {'sender': 'news@piedmontexedra.com',
             'child_name': 'Isabelle', 'last_seen': None},
            {'sender': 'news@piedmontexedra.com',
             'child_name': 'Isabelle', 'last_seen': None},
        ],
        'email': {
            'id': 'bench-newsletter-1',
            'sender': 'Piedmont Exedra <news@piedmontexedra.com>',
            'subject': 'Headlines from the Piedmont Exedra',
            'date': _hdr(0, '06:00:00', '-0700', today),
            'body': (
                "HEADLINES FROM THE PIEDMONT EXEDRA\n\n"
                "CIVIC CENTER CONSTRUCTION CHANGES DROP-OFF ROUTES\n"
                "The Civic Center project has changed traffic patterns "
                f"around Highland Avenue starting {_wd_md(2, today)}. "
                "Review the updated drop-off and pick-up route before the "
                "first day of school, especially if you have a Havens "
                "Elementary student.\n\n"
                "PMS AND PHS ANNOUNCE FALL MUSICALS\n"
                "Piedmont Middle School will stage Frozen JR and Piedmont "
                "High School will stage The Music Man. Online audition "
                f"materials are due {_md(30, today)}.\n\n"
                "COUNCIL APPROVES POOL BUDGET\n"
                "The City Council approved the aquatics center budget at "
                "Monday's meeting.\n"),
        },
        'items': [
            {'match': ['havens'],
             'require_extracted': False,
             'expect_family': True,
             'expect_promotion_respects_model': {'promote_to': []}},
            {'match': ['audition'],
             'require_extracted': False,
             'expect_family': True,
             'expect_promotion_respects_model': {'promote_to': []}},
        ],
    },
    ]


# ---------------------------------------------------------------------------
# Judging
# ---------------------------------------------------------------------------

_GENERIC_LABELS = {'', 'family', 'unknown', 'both', 'none'}


def _extracted_rows(parsed: dict) -> list:
    """[(match_text, kid_value, display_title, model_raw)] across every bucket.

    `model_raw` is the item's `_child_model_raw` provenance marker -- what the
    MODEL itself said about attribution, before any defaulting -- or None when
    the item carries none (an untraced producer). It is what lets the promotion
    -gate specimens judge the RULE rather than a fixed answer.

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
            out.append((match_text.strip(), str(kid).strip(), title.strip(),
                        it.get('_child_model_raw')))
    return out


def _kids_in_value(kid_value: str) -> set:
    return {k.strip().lower() for k in (kid_value or '').split(',')
            if k.strip() and k.strip().lower() not in _GENERIC_LABELS}


def _judge_item(spec: dict, rows: list) -> dict:
    """Judge one item spec against the extracted rows. Returns a verdict
    dict with passed/reason/matched row."""
    tokens = [t.lower() for t in (spec.get('match') or [])]
    matched = next(
        ((text, kid, title, raw) for text, kid, title, raw in rows
         if all(t in text.lower() for t in tokens)), None)
    if matched is None:
        if spec.get('require_extracted', True):
            return {'passed': False, 'matched': None,
                    'reason': f'no extracted item matched {tokens}'}
        return {'passed': True, 'matched': None,
                'reason': 'not extracted (allowed for this item)'}
    text, kid_value, display_title, model_raw = matched
    kids = _kids_in_value(kid_value)
    problems = []
    # THE PROMOTION GATE specimens. The bench cannot dictate the model's own
    # word, so it judges the RULE: promotion may FILL a genuinely blank
    # attribution and may NOT overrule a deliberate abstention. Whichever way
    # the model went, exactly one half is exercised, and the verdict names
    # which -- so a reader can never mistake "the other half ran" for a pass.
    gate_spec = spec.get('expect_promotion_respects_model')
    gate_half = None
    if gate_spec:
        from attribution_rules import model_abstained
        probe = ({'_child_model_raw': model_raw}
                 if model_raw is not None else {})
        if model_raw is None:
            gate_half = 'unmarked (untraced producer; gate fails open)'
        elif model_abstained(probe):
            gate_half = 'must-NOT-promote (model abstained)'
            if kids:
                problems.append(
                    f'model abstained ({model_raw!r}) but attribution was '
                    f'promoted to {kid_value!r}')
        elif not str(model_raw).strip():
            gate_half = 'must-still-promote (model left it blank)'
            want = [k.lower() for k in (gate_spec.get('promote_to') or [])]
            if want and not (kids & set(want)):
                problems.append(
                    f'model left attribution blank, so promotion should have '
                    f'filled it with one of {want}; got {kid_value!r}')
        else:
            gate_half = f'not a promotion case (model named {model_raw!r})'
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
    verdict = {'passed': not problems,
               'matched': {'title': display_title[:100], 'kid': kid_value,
                           'model_said': model_raw},
               'reason': '; '.join(problems) or 'ok'}
    if gate_half:
        verdict['gate_half'] = gate_half
    return verdict


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

_LEAVE = object()

# The flags this bench forces for a run. ACTIVITY_ROUTING_AGE_BOUND was the
# only one until 2026-08-09; the two attribution flags below are judged by the
# same specimens and MUST be forced together, because Item 1 shipped without
# Item 2 makes shared-programme families worse (the gate stops the pipeline
# rescuing a model abstention, and Item 2's whole failure class IS a model
# abstention on genuine kid content).
#
# HAZARD, unchanged from the original single-flag version and worth restating:
# these are PROCESS-GLOBAL env writes on a single-worker service, so a customer
# parse running concurrently sees them for the duration of the run. Run the
# bench in the 02:00-08:00 UTC quiet window.
_FORCED_FLAGS = ('ACTIVITY_ROUTING_AGE_BOUND',
                 'PROMOTION_RESPECTS_ABSTENTION',
                 'SHARED_PROGRAM_CONTEXT')


def _override_flag(value):
    if value is None:
        return _LEAVE
    prior = {f: os.environ.get(f) for f in _FORCED_FLAGS}
    for f in _FORCED_FLAGS:
        os.environ[f] = '1' if value else '0'
    return prior


def _restore_flag(prior):
    if prior is _LEAVE:
        return
    for f, v in (prior or {}).items():
        if v is None:
            os.environ.pop(f, None)
        else:
            os.environ[f] = v


def run_bench(only=None, parser_factory=None, force_flag=True,
              today=None) -> dict:
    """Parse every case's frozen email with the REAL inbox-scanning parser
    (each case's own family roster) and judge attribution per item spec.

    force_flag: True forces every flag in _FORCED_FLAGS on for the run
    (restored after), False forces them off (the A/B baseline read), None
    reads whatever the environment has. parser_factory(children) is the
    injectable seam for offline tests; production builds a real
    ClaudeParser. `today` pins the specimen clock for tests; production
    leaves it None so every date is relative to the run date."""
    prior = _override_flag(force_flag)
    results = []
    try:
        for case in build_cases(today):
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
                # IN-MEMORY sender history, for the promotion-gate specimen
                # that exercises _enforce_sender_history_routing. Setting the
                # per-parse-run cache pre-empts the DB pull entirely (the
                # enforcer's own `if not hasattr(self, '_sender_history_rows')`
                # gate), so the bench NEVER writes a learned binding and
                # cannot contaminate a real account. Nothing is persisted.
                if case.get('sender_history_rows'):
                    parser._sender_history_rows = list(
                        case['sender_history_rows'])
                    parser._sender_history_cache = {}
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
                     'model_said': raw, 'match_text': text[:200]}
                    for text, k, title, raw in rows],
                'raw_before_guards': [
                    {'title': title[:90], 'kid': k, 'model_said': raw}
                    for text, k, title, raw in raw_rows],
                'raw_error': raw_error,
            })
    finally:
        _restore_flag(prior)
    passed = sum(1 for r in results if r.get('passed'))
    return {
        'ok': True,
        'flag_forced': force_flag,
        'flags_forced': list(_FORCED_FLAGS),
        'run_date': str(today or _dt.date.today()),
        'passed': passed,
        'failed': len(results) - passed,
        'verdict': 'PASS' if passed == len(results) else 'FAIL',
        'results': results,
        'note': ('Runs the REAL parser over frozen routing specimens. '
                 'Criteria: adult content never lands on a kid; shared-org '
                 'items reach EVERY attending kid; named kids are kept; and '
                 'promotion fills a blank attribution but never overrules a '
                 'model abstention. Every specimen date is RELATIVE to '
                 'run_date, so the bench cannot rot into false failures. '
                 'Run with &flag=off for the A/B baseline.'),
    }
