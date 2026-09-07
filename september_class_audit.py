"""September content-class audit harness — brief B8 (2026-07-29).

Given a user's real Sept-2025 corpus (same read-only shadow replay machinery
as sim_september.py), this:

  1. TAGS every in-window email with the founder's five September classes
     (AI classifier pass over subject/sender/snippet — cheap, batched):
       welcome_back      — welcome-back / teacher-assignment / classroom /
                           supply-list beginning-of-school mail
       phase_in          — staggered starts, half-days by group, multi-day
                           ramp calendars
       closure           — school closures, no-school days, early dismissals,
                           PD days, religious holidays
       activity_signup   — activity registration/sign-up + season starts
       first_session     — announces the first class/session/day of a program
  2. Replays the CAPTURED emails through today's scanner+parser (write-free,
     shadow DB) keeping ALL parser output keys — including schedule_changes
     and kid_profile_signals, which sim_september discards. Since 2026-07-30
     this includes the SHARED production post-extraction pipeline
     (ClaudeParser.run_post_extraction_pipeline): before that the audit
     scored raw _parse_batch output, so every parse_emails-only pass
     (completeness, first-session marking, routing, validators, dedup) was
     invisible to it — first_session read 0% while the marking pass was
     live in production.
  3. Runs a DEMAND pass (AI, full body) on tagged+captured emails: what does
     this email's class concretely demand (teacher names, ramp dates, closure
     dates, deadline/start/slot triple, first-session phrase)?
  4. Scores each (email, class) DETERMINISTICALLY against the extraction:
     FAILED_CAPTURE / EXTRACTED_FULL / EXTRACTED_PARTIAL / EXTRACTED_NONE /
     NO_DEMANDS, and rolls up a per-class scorecard with real email receipts.

MEASUREMENT ONLY (moratorium-clean): no scanner tier, no filter, no render
change, nothing customer-facing. Same safety contract as sim_september —
shadow DB, read-only Gmail, sends nothing, state-tables digest verified.

All AI + Gmail seams are injectable so tests run fully offline.
"""

import json
import os
import re

from models import DEFAULT_MODEL
import tempfile
import uuid
from datetime import datetime, timezone

# The five September classes (founder checklist, B8). Order = report order.
SEPTEMBER_CLASSES = (
    'welcome_back', 'phase_in', 'closure', 'activity_signup', 'first_session',
)

# Per-(email, class) verdicts the deterministic scorer emits.
CLASS_VERDICTS = (
    'FAILED_CAPTURE',    # tagged with the class but the scanner dropped it
    'EXTRACTED_FULL',    # everything the class demands was extracted
    'EXTRACTED_PARTIAL', # some of it
    'EXTRACTED_NONE',    # captured, but none of the class's demands extracted
    'NO_DEMANDS',        # tagged, but the demand pass found nothing concrete
                         # (tagger false positive or purely narrative mail)
    'DEMAND_FAILED',     # demand AI batch failed — unmeasured, NOT a zero
    'DROPPED_NO_DEMANDS',# dropped by the scanner, AND the full-body demand
                         # pass found nothing concrete — a tagger false
                         # positive on a correctly-dropped email, not a
                         # capture failure. Only emitted when the caller ran
                         # the demand pass on dropped mail
                         # (CLASS_AUDIT_EXONERATE_DROPPED).
)


def _exonerate_dropped_enabled():
    """Default-OFF flag (CLASS_AUDIT_EXONERATE_DROPPED) for running the
    full-body DEMAND pass on tagged-but-DROPPED emails, so the audit can tell
    a real capture failure from a tagger false positive.

    WHY (traced 2026-07-30, not assumed). The 2026-07-29 + 07-30 class-audit
    runs both recorded programs@tennisinnovators.com "You're all set" as
    activity_signup FAILED_CAPTURE — including AFTER the youth-sport
    classifier fix was live, which is what triggered this trace. Fetching the
    actual email body (admin/email-body, gmail id 19983543c7c012ed) showed it
    is a Klaviyo marketing blast for the provider's ADULT drop-in program
    ("COMMITTED TO YOUR FLEXIBILITY. Book your spot up to 5 minutes before
    class", Calendly links, unsubscribe footer) — no kid, no registration
    fact, no date, nothing any class demands. The household has no tennis
    enrollment registered anywhere (children.activities / kid_profiles
    current_activities checked). The AI classifier REJECTED it correctly,
    twice.

    The measurement bug: pass 1 tags from a 300-char snippet and its own
    prompt says "When unsure from the snippet alone, INCLUDE the tag (a later
    full-body pass verifies)" — but the verifying demand pass only ever ran
    on CAPTURED emails, so score_email_class condemns every tagged-but-
    dropped email as FAILED_CAPTURE with detail {} and no ground-truth check.
    A correctly-dropped marketing blast is a permanent, unfixable
    FAILED_CAPTURE on the scorecard, and any "fix" that cleared it would have
    to capture marketing.

    When ON: dropped-but-tagged emails get their bodies fetched (read-only,
    same Gmail seam) and go through the same demand pass; an email whose body
    demands NOTHING for the tagged class scores DROPPED_NO_DEMANDS (excluded
    from the measurable denominator, receipts kept); an email whose body DOES
    demand facts stays FAILED_CAPTURE, now with the lost facts in its detail.
    Fail-conservative: if the body fetch or demand batch fails, the email
    stays FAILED_CAPTURE exactly as today.

    Measurement-instrument change only — no scanner tier, no filter, nothing
    customer-facing (moratorium-clean). Read at call time; OFF = the caller
    passes demands=None for dropped mail and behavior is unchanged."""
    from user_config import env_flag
    return env_flag('CLASS_AUDIT_EXONERATE_DROPPED', default_on=False)

# Mirror of the kid_profile_signals persist gate in main.py (:4009 / :4598)
# and claude_parser.parse_emails' merge: signals with these child values are
# DISCARDED unless the parser can resolve them to exactly one registered kid
# from an existing deterministic store (attribution_rules.
# resolve_profile_signal_kid — GAP 1a fix, flag PROFILE_SIGNAL_KID_RESOLUTION_
# ENABLED). The welcome_back scorer distinguishes "teacher extracted and would
# write" from "teacher extracted but the write gate drops it".
_PROFILE_WRITE_SKIP = frozenset({'family', 'unknown', 'both', ''})


def _flag_state(module_name, func_name):
    """Call-time state of a flag gate in another module, or None when the
    state is UNKNOWN (import/call failure) — never a fake False."""
    try:
        import importlib
        mod = importlib.import_module(module_name)
        return bool(getattr(mod, func_name)())
    except Exception:
        return None


def _profile_resolution_flag_state():
    """Whether the GAP 1a resolution is ON for this run (reported in the
    audit output so a scorecard is never read against the wrong gate)."""
    try:
        from attribution_rules import profile_signal_resolution_enabled
        return bool(profile_signal_resolution_enabled())
    except Exception:
        return False


def _signal_would_write(sig, resolve_kid=None):
    """True when this kid_profile_signal would actually reach
    db.update_kid_profile. Mirrors the live gate exactly: a named kid writes;
    an unnamed one writes only if `resolve_kid` (the same resolver the parser
    uses) returns a unique registered kid for its sender."""
    child = (sig.get('child') or '').strip().lower()
    if child not in _PROFILE_WRITE_SKIP:
        return True
    if resolve_kid is None:
        return False
    try:
        return bool(resolve_kid(sig))
    except Exception:
        return False


TAG_BATCH_SIZE = 20
DEMAND_BATCH_SIZE = 8

# Caps mirror sim_september's reasoning (single web worker, AI budget).
MAX_EMAILS_PER_RUN = 200
MAX_EMAILS_HARD_CEILING = 1000

# --- MEASUREMENT DETERMINISM (2026-07-30) -----------------------------------
# The tag + demand passes are MEASUREMENT calls — they decide what the
# scorecard grades — so they are pinned to temperature 0, the same mechanism
# sim_september uses for its grader (default constant + _UNSET sentinel +
# the Opus rejects-temperature guard, config-null escape hatch). Before this,
# both passes ran at the model default (temp=1.0) and the audit's numbers were
# irreproducible: the first run's "0% on all five classes" was quoted to the
# founder with unmeasured error bars (see scratchpad class_audit_comparison,
# 2026-07-29/30).
#
# The REPLAYED scanner + parser are deliberately NOT pinned — this reuses
# sim_september's documented decision exactly (sim_september.py:125-128, :652):
# the replay must measure the same stochastic pipeline customers get, so its
# run-to-run variance is SURFACED, not hidden, via run_class_audit_multi
# (median-of-N with per-run counts, the sim's aggregate_multi_run pattern).
# Config override: claude.class_audit_temperature (present-but-null = omit the
# kwarg so the model default applies; absent = 0.0).
DEFAULT_AUDIT_TEMPERATURE = 0.0

# Sentinel distinguishing "temperature arg omitted" (use the 0.0 default) from
# "temperature explicitly None" (omit the kwarg entirely — the config-null
# escape hatch AND the Opus path, which 400s on any temperature). Same idiom
# as sim_september._UNSET.
_UNSET = object()

# N-run bounds for the median-of-N governance path — single-sourced from the
# sim so the two instruments can never drift apart on what "runs=3" means.
from sim_september import MULTI_RUN_DEFAULT, MULTI_RUN_MAX  # noqa: E402

_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday',
             'saturday', 'sunday')


# ----------------------------------------------------------------------------
# AI pass 1 — class tagging (subject/sender/snippet; cheap + batched)
# ----------------------------------------------------------------------------

_TAG_SYSTEM = """You tag school/activity emails with September content \
classes. For each email below (subject, sender, snippet only) return which of \
these classes apply (zero or more):

- welcome_back: beginning-of-school welcome mail — "welcome back", teacher \
assignment ("her teacher is X", "meet your teacher"), classroom/room \
assignment, school supply lists.
- phase_in: staggered-start / phase-in schedules — half-days by group or age, \
multi-day ramp calendars for the first week(s) of school or a new program.
- closure: a school closure, no-school day, early dismissal, delayed opening, \
professional development day, or religious holiday the school closes for.
- activity_signup: activity/league/lesson registration or sign-up (deadline \
to register) OR a season/program start announcement ("baseball starts Sep \
14", "ballet starts Oct 6, Mondays 3:30pm").
- first_session: announces the FIRST class/session/day/practice of a specific \
program (first day of school counts).

Tag ONLY when the email plausibly carries the class. Marketing from retailers \
gets NO tags (a store's "back to school sale" is not welcome_back). An email \
can carry several classes. When unsure from the snippet alone, INCLUDE the \
tag (a later full-body pass verifies; missing a tag here silently exempts the \
email from audit).

Return ONLY valid JSON:
{"emails": [{"email_index": <1-based int>, "classes": ["closure", ...]}]}
Use an empty list for untagged emails.
"""

# --- phase_in RECALL (CLASS_AUDIT_PHASE_IN_FLOOR, default OFF) --------------
# The phase_in bullet above names TWO surface forms ("staggered-start",
# "phase-in") and nothing else. Real school mail almost never uses either
# word: the anchor specimen (one paying household, July 2026 window) is
# subject "Kindergarten 2026 Transition Schedule" — a school's own term for
# the same thing. Production extracted that email correctly, but the
# audit tagged it phase_in ZERO times, so the grader graded nothing and the
# class reported 0% on a 46-user fleet run. This bullet enumerates the real
# vocabulary instead. Selected by _tag_system(); OFF sends the original bytes.
_TAG_SYSTEM_PHASE_IN_V2 = _TAG_SYSTEM.replace(
    """- phase_in: staggered-start / phase-in schedules — half-days by group or age, \
multi-day ramp calendars for the first week(s) of school or a new program.""",
    """- phase_in: the ramp-in schedule for the start of school or a new program, \
WHATEVER THE SCHOOL CALLS IT — "phase-in", "phased start", "staggered start", \
"staggered entry", "gradual entry", "soft start", "ramp-up week", "transition \
schedule", "orientation week", "first-week schedule", half-days / shortened \
days for the first week(s), or a calendar telling different groups of children \
which days they attend. A multi-day ramp calendar is phase_in even when the \
schedule itself is in an attachment and the mail body is only a cover note.""")
# A .replace() that ever stops matching would silently send the OLD bullet
# with the flag ON — fail-safe, but invisible. tests/
# test_class_audit_phase_in_tagger.py::test_flag_on_widens_only_the_phase_in_
# bullet is the guard; no import-time assert (it would take the admin route
# down for a docs-shaped edit, and asserts vanish under -O anyway).


def _phase_in_floor_enabled():
    """Default-OFF flag (CLASS_AUDIT_PHASE_IN_FLOOR) for the phase_in TAGGER
    fix: the widened phase_in prompt bullet (_TAG_SYSTEM_PHASE_IN_V2) plus the
    deterministic keyword floor (phase_in_floor_signals) unioned into the
    model's tags.

    WHY (traced 2026-08-02, not assumed). The 46-user fleet run over
    2026-07-01..07-31 reported phase_in tagged=6 / measurable=2 /
    EXTRACTED_FULL=0 across the WHOLE fleet — read to the founder as
    "phase_in ~0%". It is not an extraction failure. One paying household in
    that run reports phase_in tagged=0, while the delivered digest for the
    same window carries that household's Kindergarten transition schedule as
    real dated rows ("Review Kindergarten 2026 transition schedule attachment
    and arrange pick-up/drop-off for Sept 10-16"). The email was in-window,
    captured and extracted; the TAGGER never put it in the class, so the
    grader graded nothing and the denominator stayed empty.

    Two independent mechanisms in the tagging stage, both fixed here:

      1. NO FLOOR. Tagging is one snippet-only model call and nothing else.
         Its phase_in bullet names only "staggered-start / phase-in", which
         is not what schools write ("transition schedule", "gradual entry",
         "soft start", "orientation week"). A model that shrugs on the
         snippet silently exempts the email from the audit forever, and the
         same shrug is invisible in the output.
      2. WHOLE-BATCH LOSS. A tag batch that raises (that same run: "tag_
         batch_14: JSONDecodeError") `continue`s, so 20 emails get NO tags at
         all — and build_scorecard still prints tagged=0 for every class with
         no per-class trace that 20 emails were never asked about. The floor
         runs over ALL in-window mail after the batch loop, so it also
         re-tags emails a failed batch dropped, and counts.tag_unmeasured_
         emails now states the loss out loud.

    MEASUREMENT-INSTRUMENT ONLY (moratorium-clean): no scanner tier, no
    filter, no parser or render change, nothing customer-facing. Read at call
    time; OFF = the original prompt bytes and no floor, i.e. byte-identical
    audit behavior."""
    from user_config import env_flag
    return env_flag('CLASS_AUDIT_PHASE_IN_FLOOR', default_on=False)


def _tag_system():
    """The tag-pass system prompt for this run (flag-selected, call time)."""
    return (_TAG_SYSTEM_PHASE_IN_V2 if _phase_in_floor_enabled()
            else _TAG_SYSTEM)


# A floor match requires SCHOOL/CHILD CONTEXT somewhere in
# subject+sender+snippet. Without it, "we'll phase in the new invoicing
# system" from a vendor would tag, and an over-tagged denominator makes the
# score look bad for a reason that has nothing to do with the product.
_PHASE_IN_CONTEXT_RE = re.compile(
    r'\b(school\w*|kindergart\w*|pre-?k\w*|prek\w*|pre-?school\w*|nursery|'
    r'grade|grades|classroom\w*|homeroom|teacher\w*|student\w*|child|children|'
    r'kid|kids|famil(?:y|ies)|parent\w*|camp|campers|daycare|day\s*care|'
    r'montessori|elementary|lower\s+(?:division|school))\b',
    re.IGNORECASE)

# The sender alone can carry the context ("office@someprimaryschool.org") —
# deliberately un-anchored, because a school domain is a compound word.
_PHASE_IN_SENDER_CONTEXT_RE = re.compile(
    r'school|academy|elementary|montessori|kindergart|preschool|k12|\.edu\b',
    re.IGNORECASE)

# STRONG — any ONE of these, with context, is a phase_in tag. Each entry is
# (signal_name, pattern) so the audit can show WHY it tagged (receipts).
_PHASE_IN_STRONG = (
    ('phase_in', re.compile(
        r'\bphas(?:e|ed|ing)[-\s]?in\b', re.IGNORECASE)),
    ('phased_start', re.compile(
        r'\bphased\s+(?:start|entry|entrance|schedule|opening|beginning)\b',
        re.IGNORECASE)),
    ('staggered_start', re.compile(
        r'\bstagger(?:ed|ing)?\s+(?:start|starts|entry|entrance|arrival|'
        r'arrivals|schedule|schedules|opening|beginning|days?|week)\b',
        re.IGNORECASE)),
    ('gradual_entry', re.compile(
        r'\bgradual(?:ly)?\s+(?:entry|entrance|start|onboarding|transition|'
        r'introduction|introduce)\b', re.IGNORECASE)),
    ('soft_start', re.compile(
        r'\bsoft\s+(?:start|opening|launch)\b', re.IGNORECASE)),
    ('ramp_up_week', re.compile(
        r'\bramp[-\s]?up\s+(?:week|weeks|days?|schedule|period)\b',
        re.IGNORECASE)),
    ('easing_in', re.compile(
        r'\beasing\s+in(?:to)?\b', re.IGNORECASE)),
    # "Kindergarten 2026 Transition Schedule" — the anchor specimen. Bounded
    # gap, same line: "transition to middle school" must NOT match, and
    # neither must a "schedule" two sentences below an unrelated transition.
    ('transition_schedule', re.compile(
        r'\btransition(?:al)?\b[^.\n]{0,40}?\b(?:schedule|schedules|calendar|'
        r'plan|days|dates|week|weeks)\b'
        r'|\b(?:schedule|schedules|calendar|plan)\b[^.\n]{0,40}?'
        r'\btransition(?:al)?\b', re.IGNORECASE)),
    ('orientation_week', re.compile(
        r'\borientation\s+(?:week|weeks|days?|schedule)\b', re.IGNORECASE)),
    ('first_week_schedule', re.compile(
        r'\b(?:first|opening)\s+week\'?s?\s+(?:schedule|calendar|plan|hours|'
        r'times|dismissal)\b'
        r'|\bschedule\s+for\s+the\s+(?:first|opening)\s+(?:week|few\s+days|'
        r'days)\b', re.IGNORECASE)),
    ('entry_schedule', re.compile(
        r'\b(?:entry|start-?up|start\s+up)\s+(?:schedule|plan|days|week)\b',
        re.IGNORECASE)),
)

# WEAK — a ramp signal and a first-week signal must BOTH appear. Either alone
# is ordinary school mail: "half day Friday" is a closure, "first day of
# school" is welcome_back. Together they are the class.
_PHASE_IN_WEAK_RAMP = (
    ('half_days', re.compile(
        r'\bhalf[-\s]?days?\b|\bhalf[-\s]?day\s+schedule\b', re.IGNORECASE)),
    ('shortened_days', re.compile(
        r'\b(?:shortened|partial|abbreviated|modified)\s+'
        r'(?:day|days|schedule|schedules|hours)\b', re.IGNORECASE)),
    ('by_group', re.compile(
        r'\bsmall\s+groups?\b|\bgroup\s+[ab12]\b|\bby\s+group\b|'
        r'\bin\s+(?:two\s+|three\s+)?groups\b', re.IGNORECASE)),
    ('attends_on_days', re.compile(
        r'\b(?:child|children|student|students|they)\s+(?:will\s+)?'
        r'attends?\s+on\b'
        r'|\battends?\s+on\s+(?:these|the\s+following|their\s+assigned)\b',
        re.IGNORECASE)),
)

_PHASE_IN_WEAK_FIRSTWEEK = (
    ('first_week', re.compile(
        r'\bfirst\s+(?:few\s+)?(?:week|weeks|days)\b', re.IGNORECASE)),
    ('first_day_of_school', re.compile(
        r'\bfirst\s+day\s+of\s+(?:school|kindergarten|pre-?k|classes)\b',
        re.IGNORECASE)),
    ('start_of_year', re.compile(
        r'\b(?:start|beginning)\s+of\s+(?:the\s+)?(?:school\s+)?year\b',
        re.IGNORECASE)),
    ('new_students', re.compile(
        r'\bnew\s+students?\b|\bincoming\s+(?:kindergart\w+|students|'
        r'families)\b', re.IGNORECASE)),
)


def phase_in_floor_signals(subject, snippet='', sender=''):
    """Deterministic phase_in evidence in an email's tag-pass fields.

    Pure: same three fields the model sees (subject, sender, snippet), no I/O,
    no flag read — the caller owns the flag. Returns the list of matched
    signal names (receipts for the audit), empty when the email is not a
    phase_in on the surface. A match needs school/child CONTEXT plus either
    one STRONG signal or one ramp + one first-week signal.
    """
    blob = ' '.join(str(x or '') for x in (subject, sender, snippet))
    if not blob.strip():
        return []
    if not (_PHASE_IN_CONTEXT_RE.search(blob)
            or _PHASE_IN_SENDER_CONTEXT_RE.search(str(sender or ''))):
        return []
    hits = [name for name, rx in _PHASE_IN_STRONG if rx.search(blob)]
    if hits:
        return hits
    ramp = [name for name, rx in _PHASE_IN_WEAK_RAMP if rx.search(blob)]
    week = [name for name, rx in _PHASE_IN_WEAK_FIRSTWEEK if rx.search(blob)]
    if ramp and week:
        return ramp + week
    return []


def _default_tag_batch(entries, model, client=None, temperature=_UNSET):
    """Tag one batch of {'subject','sender','snippet'} dicts. Injectable.

    `temperature` pins the tag pass's sampling (it is a measurement call).
    Three cases, kept distinct via the _UNSET sentinel — same contract as
    sim_september._default_grade_batch:
      - omitted (default): DEFAULT_AUDIT_TEMPERATURE (0.0) — deterministic.
      - explicit None: OMIT the kwarg (config-null escape hatch / Opus, which
        400s on any temperature).
      - a number: pass it through.
    """
    import llm_client
    if client is None:
        client = llm_client.make_client(
            timeout=llm_client.client_timeout(120.0))
    if temperature is _UNSET:
        temperature = DEFAULT_AUDIT_TEMPERATURE
    lines = []
    for i, e in enumerate(entries, 1):
        lines.append(
            f"=== EMAIL {i} ===\n"
            f"Subject: {e.get('subject') or ''}\n"
            f"Sender: {e.get('sender') or ''}\n"
            f"Snippet: {(e.get('snippet') or '')[:300]}\n"
        )
    prompt = _tag_system() + "\n\n" + "\n".join(lines)
    create_kwargs = {
        'model': model, 'max_tokens': 2000,
        'messages': [{"role": "user", "content": prompt}],
    }
    if temperature is not None:
        create_kwargs['temperature'] = temperature
    response = client.messages.create(**create_kwargs)
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='september_class_audit_tagger',
                    model=model)
    except Exception:
        pass
    return json.loads(_strip_fences(llm_client.response_text(response)))


# ----------------------------------------------------------------------------
# AI pass 2 — per-class demands (full body; tagged + captured emails only)
# ----------------------------------------------------------------------------

_DEMAND_SYSTEM = """You read school/activity emails and list the CONCRETE \
FACTS a parent-assistant must extract for each. For each email below return:

- teacher_names: teacher/homeroom names ASSIGNED to a child in this email \
(e.g. "her teacher is Ms. Chen", "your child is in Mrs. Shugar's class", or a \
signature identifying the class teacher). [] if none.
- kid_named_in_body: true if a child is referred to BY NAME in subject or \
body (not "your child"/"your student").
- phase_in_dates: every date of a staggered-start / phase-in / ramp schedule \
(YYYY-MM-DD). [] if the email has no phase-in schedule.
- family_group: the group/cohort THIS family's child is explicitly assigned \
in the email ("Your child is in GROUP A" -> "A"), or null if the email \
assigns none. Read the body, not the schedule.
- phase_in_grid: for a staggered-start / phase-in schedule, one row per \
(date, cohort) cell AS WRITTEN (a PDF-attachment day grid counts): \
{"date": "YYYY-MM-DD", "groups": ["A"] or ["A","B"] or ["all"], \
"start_time": "8:45am" or null, "end_time": "10:00am" or null, \
"note": "no lunch" or null}. groups is ["all"] when the row applies to \
everyone / the whole group. [] if the email has no phase-in schedule.
- closure_dates: every no-school / closure / early-dismissal / PD-day / \
holiday-closing date (YYYY-MM-DD). [] if none.
- signup_deadline: registration/sign-up deadline date (YYYY-MM-DD) or null.
- season_start_date: the start date of a program/season/league (YYYY-MM-DD) \
or null.
- recurring_slot: the recurring weekly slot as written ("Mondays 3:30pm", \
"Tuesdays and Thursdays 4-5") or null.
- first_session_date: the date of an explicitly-announced FIRST \
class/session/day (YYYY-MM-DD) or null.

Dates: resolve month/day against the email's own send date (given per email); \
if a date is genuinely unresolvable, omit it. Do not invent facts.

Return ONLY valid JSON:
{"emails": [{"email_index": <1-based int>, "teacher_names": [],
"kid_named_in_body": false, "phase_in_dates": [], "family_group": null,
"phase_in_grid": [], "closure_dates": [], "signup_deadline": null,
"season_start_date": null, "recurring_slot": null,
"first_session_date": null}]}
"""

_BODY_HEAD = 6000
_PDF_MARKER = '--- PDF ATTACHMENT TEXT ---'   # gmail_client.py's append marker


def _demand_body(body):
    """The body slice the demand pass reads. A flat [:6000] cut was blind to
    PDF-attachment text appended past the head — exactly where a phase-in
    day grid lives — which is how a tagged phase_in email came back with no
    concrete demands (measurable=0). Keep the head AND, when the PDF marker
    falls beyond it, splice in the attachment section (same budget)."""
    body = body or ''
    if len(body) <= _BODY_HEAD:
        return body
    head = body[:_BODY_HEAD]
    idx = body.find(_PDF_MARKER)
    if idx >= 0 and idx + len(_PDF_MARKER) > _BODY_HEAD:
        return head + '\n' + body[idx:idx + _BODY_HEAD]
    return head


def _default_demand_batch(entries, model, client=None, temperature=_UNSET):
    """Demand pass for one batch of {'subject','sender','body','date'} dicts.
    Injectable. `temperature` pins the demand pass's sampling (measurement
    call) — same three-case _UNSET contract as _default_tag_batch."""
    import llm_client
    if client is None:
        client = llm_client.make_client(
            timeout=llm_client.client_timeout(120.0))
    if temperature is _UNSET:
        temperature = DEFAULT_AUDIT_TEMPERATURE
    lines = []
    for i, e in enumerate(entries, 1):
        lines.append(
            f"=== EMAIL {i} ===\n"
            f"Sent: {e.get('date') or 'unknown'}\n"
            f"Subject: {e.get('subject') or ''}\n"
            f"Sender: {e.get('sender') or ''}\n"
            f"Body:\n{_demand_body(e.get('body'))}\n"
        )
    prompt = _DEMAND_SYSTEM + "\n\n" + "\n".join(lines)
    create_kwargs = {
        'model': model, 'max_tokens': 3000,
        'messages': [{"role": "user", "content": prompt}],
    }
    if temperature is not None:
        create_kwargs['temperature'] = temperature
    response = client.messages.create(**create_kwargs)
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='september_class_audit_demands',
                    model=model)
    except Exception:
        pass
    return json.loads(_strip_fences(llm_client.response_text(response)))


def _strip_fences(text):
    """Strip a ```json fence if present (same idiom as sim_september)."""
    text = (text or '').strip()
    if text.startswith('```'):
        parts = text.split('\n')
        end_idx = -1
        for i, ln in enumerate(parts[1:], 1):
            if ln.strip() == '```':
                end_idx = i
                break
        text = ('\n'.join(parts[1:end_idx]) if end_idx > 0
                else '\n'.join(parts[1:]))
    return text


# ----------------------------------------------------------------------------
# Deterministic per-class scoring (pure — fully unit-testable)
# ----------------------------------------------------------------------------

def _norm_date(s):
    """First 10 chars of a date-ish string, or ''."""
    return (str(s or '').strip())[:10]


def _surname_match(demanded, extracted):
    """True when an extracted teacher string shares a name token (len>=3,
    honorifics excluded) with a demanded teacher name. 'Ms. Chen' matches
    'Chen', 'Mrs. Sarah Shugar' matches 'Shugar'."""
    honorifics = {'ms', 'mrs', 'mr', 'miss', 'dr', 'ms.', 'mrs.', 'mr.',
                  'dr.', 'teacher'}
    def toks(s):
        return {t.strip('.,').lower() for t in str(s or '').split()
                if len(t.strip('.,')) >= 3
                and t.strip('.,').lower() not in honorifics}
    return bool(toks(demanded) & toks(extracted))


def _item_dates(items, *fields):
    """Set of normalized dates found on `fields` across items."""
    out = set()
    for it in items:
        for f in fields:
            d = _norm_date(it.get(f))
            if d:
                out.add(d)
    return out


def _time_to_hm(s):
    """'8:45am' / '08:45' / '8:45 AM' / '9am' -> zero-padded 'HH:MM' (24h);
    '' when no clock time is present."""
    s = str(s or '')
    m = re.search(r'\b(\d{1,2}):(\d{2})\s*(am|pm)?\b', s, re.IGNORECASE)
    if m:
        h, mm, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or '')
    else:
        m = re.search(r'\b(\d{1,2})\s*(am|pm)\b', s, re.IGNORECASE)
        if not m:
            return ''
        h, mm, ap = int(m.group(1)), 0, m.group(2)
    ap = ap.lower()
    if ap == 'pm' and h != 12:
        h += 12
    elif ap == 'am' and h == 12:
        h = 0
    if not 0 <= h <= 23 or not 0 <= mm <= 59:
        return ''
    return f'{h:02d}:{mm:02d}'


def _score_phase_in_grid(demands, grid, events, changes):
    """Grid-aware phase_in scoring (the founder Pre-K specimen class). A
    phase-in email with a day grid + a stated family group demands:

      * a per-day item for the FAMILY'S group on every grid date the family
        participates in (whole-group rows count for everyone),
      * NO extracted row scoped exclusively to OTHER groups ("Lunch for
        Group B only" shown to a Group A family is a wrong item),
      * the grid's start time visible on each covered day (in the item's own
        date stamp or its title),
      * ONE row per day (the same-day generic/specific twin pair is the
        day-redundancy defect — measured, so it can never look fine).

    Group parsing is group_scope.mentioned_groups — the SAME implementation
    the pipeline's scope pass uses, so scorer and pipeline cannot drift."""
    from group_scope import mentioned_groups

    fam = str(demands.get('family_group') or '').strip().upper() or None

    def _row_groups(row):
        return {str(g or '').strip().upper()
                for g in (row.get('groups') or []) if str(g or '').strip()}

    def _applies(row):
        gs = _row_groups(row)
        return (not fam) or (not gs) or ('ALL' in gs) or (fam in gs)

    relevant = [r for r in grid if _applies(r)]
    rel_dates = sorted({_norm_date(r.get('date')) for r in relevant})
    if not rel_dates:
        return {'verdict': 'NO_DEMANDS', 'detail': {}}

    items = list(events or []) + list(changes or [])

    def _text(it):
        return ' '.join(str(it.get(f) or '')
                        for f in ('title', 'change', 'description'))

    def _fam_scoped(it):
        if not fam:
            return True
        gs, has_all = mentioned_groups(_text(it))
        return (not gs) or has_all or (fam in gs)

    fam_items = [it for it in items if _fam_scoped(it)]
    other_group_rows = [str(it.get('title') or it.get('change') or '')
                        for it in items if not _fam_scoped(it)]
    have = {_norm_date(it.get('date')) for it in fam_items
            if _norm_date(it.get('date'))}
    covered = [d for d in rel_dates if d in have]
    missing = [d for d in rel_dates if d not in have]

    time_misses = []
    for r in relevant:
        want = _time_to_hm(r.get('start_time'))
        d = _norm_date(r.get('date'))
        if not want or d not in have:
            continue     # a wholly missing day is already in dates_missing
        hit = False
        for it in fam_items:
            if _norm_date(it.get('date')) != d:
                continue
            if want in (_time_to_hm(str(it.get('date') or '')[10:]),
                        _time_to_hm(it.get('title'))):
                hit = True
                break
        if not hit:
            time_misses.append(f"{d} {r.get('start_time')}")

    duplicate_days = sorted(
        d for d in rel_dates
        if sum(1 for it in fam_items if _norm_date(it.get('date')) == d) > 1)

    detail = {'graded_by': 'grid', 'family_group': fam,
              'dates_demanded': rel_dates, 'dates_covered': covered,
              'dates_missing': missing,
              'other_group_rows': other_group_rows,
              'time_misses': time_misses,
              'duplicate_days': duplicate_days}
    if not covered:
        return {'verdict': 'EXTRACTED_NONE', 'detail': detail}
    if missing or other_group_rows or time_misses or duplicate_days:
        return {'verdict': 'EXTRACTED_PARTIAL', 'detail': detail}
    return {'verdict': 'EXTRACTED_FULL', 'detail': detail}


def _all_text(extracted):
    """One lowercase blob of every text field the parser emitted for an
    email — used for the recurring-slot weekday check."""
    parts = []
    for key in ('events', 'action_items', 'schedule_changes',
                'items_to_bring'):
        for it in extracted.get(key) or []:
            for f in ('title', 'task', 'change', 'item', 'description',
                      'notes', 'new_time'):
                v = it.get(f)
                if v:
                    parts.append(str(v))
    return ' '.join(parts).lower()


def compute_dup_metrics(events, max_examples=5):
    """Deterministic same-email duplicate census over the FINAL post-pipeline
    EVENTS — the flip-condition instrument for DEDUP_CROSS_DATE_GUARD
    (2026-07-30). Read-only, pure, no model calls.

    Why: the audit could already show "did the grid days come back", but was
    blind to the guard's RESIDUAL RISK in the other direction — a near-date
    twin where both dates read as grounded (date_in_source's relative-token
    path) makes the guard abstain, so a possibly wrong-dated duplicate
    survives to the digest. This counts exactly that class.

    Method: group surviving events by gmail_id; count unordered pairs whose
    titles the parser's OWN Strategy-1 comparator calls similar
    (claude_parser._dedup_normalize_title + _dedup_titles_similar, imported —
    never reimplemented, so instrument and dedup cannot drift). Buckets:

      same_date_pairs  — both dates present and equal (the phase-in same-day
                         twin class; PHASE_IN_DAY_COLLAPSE's territory)
      cross_date_pairs — both dates present and DIFFERENT: either a real
                         series the guard correctly preserved, or the
                         wrong-dated-duplicate residual. This is the number
                         that must not silently inflate when the guard flips.
      undated_pairs    — at least one side missing a date (neither bucket's
                         claim can be made; kept visible, never folded in)

    Returns {'events_counted', 'emails_with_pairs', 'same_date_pairs',
             'cross_date_pairs', 'undated_pairs', 'per_email': {gid: {...}}}.
    """
    from collections import defaultdict
    from claude_parser import _dedup_normalize_title, _dedup_titles_similar

    by_gid = defaultdict(list)
    counted = 0
    for ev in (events or []):
        if not isinstance(ev, dict):
            continue
        counted += 1
        gid = ev.get('gmail_id') or ev.get('source_email_id') or ''
        if gid:
            by_gid[gid].append(ev)

    totals = {'same_date_pairs': 0, 'cross_date_pairs': 0, 'undated_pairs': 0}
    per_email = {}
    for gid in sorted(by_gid):
        evs = by_gid[gid]
        if len(evs) < 2:
            continue
        norms = [_dedup_normalize_title(e.get('title') or '') for e in evs]
        counts = {'same_date_pairs': 0, 'cross_date_pairs': 0,
                  'undated_pairs': 0}
        examples = []
        for i in range(len(evs)):
            for j in range(i + 1, len(evs)):
                if not _dedup_titles_similar(norms[i], norms[j]):
                    continue
                di = _norm_date(evs[i].get('date'))
                dj = _norm_date(evs[j].get('date'))
                if not di or not dj:
                    bucket = 'undated_pairs'
                elif di == dj:
                    bucket = 'same_date_pairs'
                else:
                    bucket = 'cross_date_pairs'
                counts[bucket] += 1
                if len(examples) < max_examples:
                    examples.append({
                        'bucket': bucket,
                        'titles': [evs[i].get('title') or '',
                                   evs[j].get('title') or ''],
                        'dates': [di or None, dj or None],
                    })
        if any(counts.values()):
            per_email[gid] = {'events': len(evs), **counts,
                              'examples': examples}
            for k in totals:
                totals[k] += counts[k]

    return {
        'events_counted': counted,
        'emails_with_pairs': len(per_email),
        **totals,
        'per_email': per_email,
    }


def _class_demanded(cls, demands):
    """(has_demands, detail) for one class from a demand-pass dict — the SAME
    thresholds the captured-path branches below apply before scoring (a
    phase_in needs >= 2 dates, etc.). Used only to judge tagged-but-dropped
    emails; keep it in lockstep with the branch it mirrors."""
    if cls == 'welcome_back':
        teachers = [t for t in (demands.get('teacher_names') or []) if t]
        return bool(teachers), {'teachers_demanded': teachers}
    if cls == 'phase_in':
        dates = sorted({_norm_date(d) for d in
                        (demands.get('phase_in_dates') or []) if d})
        return len(dates) >= 2, {'dates_demanded': dates}
    if cls == 'closure':
        dates = sorted({_norm_date(d) for d in
                        (demands.get('closure_dates') or []) if d})
        return bool(dates), {'dates_demanded': dates}
    if cls == 'activity_signup':
        demanded = {
            'deadline': bool(_norm_date(demands.get('signup_deadline'))),
            'start': bool(_norm_date(demands.get('season_start_date'))),
            'slot': bool((demands.get('recurring_slot') or '').strip()),
        }
        return any(demanded.values()), {'demanded': demanded}
    if cls == 'first_session':
        fs_date = _norm_date(demands.get('first_session_date')) or None
        return bool(fs_date), {'first_session_date': fs_date}
    raise ValueError(f'unknown class {cls!r}')


def score_email_class(cls, demands, extracted, captured, resolve_kid=None):
    """Score ONE email against ONE tagged class. Pure function.

    demands: the demand-pass dict for this email (may be None if the demand
             batch failed). For a NON-captured email the caller passes None
             unless the exonerate-dropped mode ran the demand pass on its
             fetched body (CLASS_AUDIT_EXONERATE_DROPPED) — the scorer itself
             reads no flags.
    extracted: {'events': [...], 'action_items': [...],
                'schedule_changes': [...], 'items_to_bring': [...],
                'kid_profile_signals': [...]} — parser output for THIS email.
    captured: whether the scanner kept the email.
    resolve_kid: optional callable(signal) -> kid-or-None, the SAME resolver
                 the parser uses for unknown-kid profile signals. Passed so
                 teacher_signal_would_write tracks the live write gate
                 instead of drifting one layer behind it.

    Returns {'verdict': <CLASS_VERDICTS>, 'detail': {...}}.
    """
    if not captured:
        if demands is None:
            # No body-level ground truth available: conservative, a dropped
            # tagged email counts as a capture failure (historical behavior).
            return {'verdict': 'FAILED_CAPTURE', 'detail': {}}
        has_demands, demand_detail = _class_demanded(cls, demands)
        if not has_demands:
            # The full body demands nothing for this class — the snippet-only
            # tagger over-tagged a correctly-dropped email. Exonerated.
            return {'verdict': 'DROPPED_NO_DEMANDS', 'detail': demand_detail}
        # The drop lost real demanded facts — a TRUE capture failure, now
        # with receipts saying exactly what was lost.
        demand_detail['dropped_with_demands'] = True
        return {'verdict': 'FAILED_CAPTURE', 'detail': demand_detail}
    if demands is None:
        return {'verdict': 'DEMAND_FAILED', 'detail': {}}

    events = extracted.get('events') or []
    actions = extracted.get('action_items') or []
    changes = extracted.get('schedule_changes') or []
    signals = extracted.get('kid_profile_signals') or []

    if cls == 'welcome_back':
        teachers = [t for t in (demands.get('teacher_names') or []) if t]
        if not teachers:
            return {'verdict': 'NO_DEMANDS', 'detail': {}}
        matched = [s for s in signals
                   if (s.get('teacher') or '').strip()
                   and any(_surname_match(t, s.get('teacher'))
                           for t in teachers)]
        # Mirror the live persist gate: would this signal actually WRITE?
        writable = [s for s in matched if _signal_would_write(s, resolve_kid)]
        resolved = [s for s in writable
                    if (s.get('child') or '').strip().lower()
                    in _PROFILE_WRITE_SKIP]
        detail = {
            'teachers_demanded': teachers,
            'teacher_signal_extracted': bool(matched),
            'teacher_signal_would_write': bool(writable),
            'teacher_signal_kid_resolved': bool(resolved),
            'kid_named_in_body': bool(demands.get('kid_named_in_body')),
        }
        if writable:
            return {'verdict': 'EXTRACTED_FULL', 'detail': detail}
        if matched:
            # Extracted, but the write gate discards it (GAP 1a receipt).
            detail['write_gate_blocked'] = True
            return {'verdict': 'EXTRACTED_PARTIAL', 'detail': detail}
        return {'verdict': 'EXTRACTED_NONE', 'detail': detail}

    if cls == 'phase_in':
        # Grid-aware path (specimen class): when the demand pass produced a
        # day grid spanning >= 2 days, grade the family's-group coverage,
        # other-group leakage, times, and day redundancy. Falls back to the
        # legacy union-of-dates check when no grid came back.
        grid = [r for r in (demands.get('phase_in_grid') or [])
                if isinstance(r, dict) and _norm_date(r.get('date'))]
        if len({_norm_date(r.get('date')) for r in grid}) >= 2:
            try:
                return _score_phase_in_grid(demands, grid, events, changes)
            except Exception as e:
                print(f'[class-audit] grid scorer failed, falling back: {e}')
        dates = sorted({_norm_date(d) for d in
                        (demands.get('phase_in_dates') or []) if d})
        if len(dates) < 2:
            return {'verdict': 'NO_DEMANDS', 'detail': {}}
        have = _item_dates(events, 'date') | _item_dates(changes, 'date')
        covered = [d for d in dates if d in have]
        missing = [d for d in dates if d not in have]
        detail = {'dates_demanded': dates, 'dates_covered': covered,
                  'dates_missing': missing}
        if not missing:
            return {'verdict': 'EXTRACTED_FULL', 'detail': detail}
        if covered:
            return {'verdict': 'EXTRACTED_PARTIAL', 'detail': detail}
        return {'verdict': 'EXTRACTED_NONE', 'detail': detail}

    if cls == 'closure':
        dates = sorted({_norm_date(d) for d in
                        (demands.get('closure_dates') or []) if d})
        if not dates:
            return {'verdict': 'NO_DEMANDS', 'detail': {}}
        as_change = _item_dates(changes, 'date')
        as_event = _item_dates(events, 'date')
        sc = [d for d in dates if d in as_change]
        ev_only = [d for d in dates if d not in as_change and d in as_event]
        missing = [d for d in dates
                   if d not in as_change and d not in as_event]
        detail = {'dates_demanded': dates,
                  'as_schedule_change': sc,       # renders red-flag block
                  'as_event_only': ev_only,       # renders generic (GAP 3a)
                  'dates_missing': missing}
        if sc and not ev_only and not missing:
            return {'verdict': 'EXTRACTED_FULL', 'detail': detail}
        if sc or ev_only:
            return {'verdict': 'EXTRACTED_PARTIAL', 'detail': detail}
        return {'verdict': 'EXTRACTED_NONE', 'detail': detail}

    if cls == 'activity_signup':
        deadline = _norm_date(demands.get('signup_deadline')) or None
        start = _norm_date(demands.get('season_start_date')) or None
        slot = (demands.get('recurring_slot') or '').strip() or None
        demanded = {'deadline': bool(deadline), 'start': bool(start),
                    'slot': bool(slot)}
        if not any(demanded.values()):
            return {'verdict': 'NO_DEMANDS', 'detail': {}}
        got = {}
        if deadline:
            got['deadline'] = deadline in _item_dates(actions, 'deadline')
        if start:
            got['start'] = start in _item_dates(events, 'date')
        if slot:
            slot_l = slot.lower()
            wd = next((w for w in _WEEKDAYS if w in slot_l), None)
            blob = _all_text(extracted)
            got['slot'] = bool(wd and wd in blob)
        detail = {'demanded': demanded, 'extracted': got,
                  'recurring_slot_text': slot}
        if got and all(got.values()):
            return {'verdict': 'EXTRACTED_FULL', 'detail': detail}
        if any(got.values()):
            return {'verdict': 'EXTRACTED_PARTIAL', 'detail': detail}
        return {'verdict': 'EXTRACTED_NONE', 'detail': detail}

    if cls == 'first_session':
        fs_date = _norm_date(demands.get('first_session_date')) or None
        if not fs_date:
            return {'verdict': 'NO_DEMANDS', 'detail': {}}
        marked = [e for e in events
                  if 'first' in (e.get('title') or '').lower()
                  or (e.get('memory_type') or '').strip().lower()
                  == 'milestone']
        date_hit = fs_date in _item_dates(events, 'date')
        marked_on_date = any(_norm_date(e.get('date')) == fs_date
                             for e in marked)
        detail = {'first_session_date': fs_date,
                  'event_on_date': date_hit,
                  'marked_as_first': marked_on_date}
        if marked_on_date:
            return {'verdict': 'EXTRACTED_FULL', 'detail': detail}
        if date_hit:
            # The event exists but nothing marks it as a FIRST (GAP 5a).
            return {'verdict': 'EXTRACTED_PARTIAL', 'detail': detail}
        return {'verdict': 'EXTRACTED_NONE', 'detail': detail}

    raise ValueError(f'unknown class {cls!r}')


def build_scorecard(email_rows):
    """Roll per-email rows into the per-class scorecard.

    email_rows: [{'id','subject','sender','classes',
                  'results': {cls: {'verdict','detail'}}}]
    Returns {cls: {counts..., 'examples': {...}}} plus a 'totals' entry.
    """
    card = {}
    for cls in SEPTEMBER_CLASSES:
        counts = {v: 0 for v in CLASS_VERDICTS}
        # DROPPED_NO_DEMANDS keeps receipts too: an exoneration must stay
        # eyeball-checkable (was that really marketing?), not silent.
        examples = {'FAILED_CAPTURE': [], 'EXTRACTED_PARTIAL': [],
                    'EXTRACTED_NONE': [], 'DROPPED_NO_DEMANDS': []}
        tagged = 0
        for row in email_rows:
            res = (row.get('results') or {}).get(cls)
            if not res:
                continue
            tagged += 1
            v = res.get('verdict')
            if v in counts:
                counts[v] += 1
            if v in examples and len(examples[v]) < 10:
                examples[v].append({
                    'id': row.get('id'), 'subject': row.get('subject'),
                    'sender': row.get('sender'),
                    'detail': res.get('detail'),
                })
        measurable = (tagged - counts['NO_DEMANDS'] - counts['DEMAND_FAILED']
                      - counts['DROPPED_NO_DEMANDS'])
        full = counts['EXTRACTED_FULL']
        card[cls] = {
            'tagged': tagged,
            'measurable': measurable,
            'counts': counts,
            'full_rate': (round(full / measurable, 4) if measurable else None),
            'examples': examples,
        }
    card['totals'] = {
        'emails_tagged_any_class': sum(
            1 for r in email_rows if r.get('results')),
    }
    return card


# ----------------------------------------------------------------------------
# Source-id stamping (extends main._stamp_source_ids to kid_profile_signals)
# ----------------------------------------------------------------------------

def _stamp_ids_all(batch_result, batch):
    """Stamp gmail_id on every output key we score, including
    kid_profile_signals (which main._stamp_source_ids does not cover).
    source_sender rides along because the profile-signal kid resolver keys
    off it — same field claude_parser.parse_emails stamps in production.
    The four item kinds also get source_sender + source_subject_full
    (production's merge loop stamps both, and the shared post-extraction
    pipeline's sender-based passes read source_sender — without it those
    passes would silently no-op here, the same drift class this file was
    fixed for on 2026-07-30)."""
    from main import _stamp_source_ids
    _stamp_source_ids(batch_result, batch)  # events/actions/changes/brings
    by_id = {(e.get('id') or ''): e for e in batch}
    for key in ('events', 'action_items', 'schedule_changes',
                'items_to_bring'):
        for item in (batch_result.get(key) or []):
            src = by_id.get(item.get('gmail_id') or '')
            if src:
                item.setdefault('source_sender', src.get('sender', ''))
                item.setdefault('source_subject_full', src.get('subject', ''))
    for item in (batch_result.get('kid_profile_signals') or []):
        num = item.get('source_email_num')
        try:
            num = int(num)
        except (TypeError, ValueError):
            num = None
        src = None
        if num and 1 <= num <= len(batch):
            src = batch[num - 1]
        elif len(batch) == 1:
            src = batch[0]
        if not src and batch:
            src = batch[0]
        item['gmail_id'] = (src or {}).get('id', '')
        item['source_sender'] = (src or {}).get('sender', '')


def _extracted_for_email(parsed, gmail_id):
    """All parser output rows stamped with this gmail_id, keyed by kind."""
    out = {}
    for key in ('events', 'action_items', 'schedule_changes',
                'items_to_bring', 'kid_profile_signals'):
        out[key] = [it for it in (parsed.get(key) or [])
                    if it.get('gmail_id') == gmail_id]
    return out


# ----------------------------------------------------------------------------
# The run — mirrors sim_september's shadow replay, keeps all output keys
# ----------------------------------------------------------------------------

def run_class_audit(user_id, start_date, end_date,
                    real_db=None,
                    fetch_metadata=None,
                    fetch_full=None,
                    classify_fn=None,
                    parse_fn=None,
                    tag_batch=None,
                    demand_batch=None,
                    max_emails=MAX_EMAILS_PER_RUN,
                    shadow_dir=None):
    """Tag + replay + demand + score one user's [start, end) window.

    Seams mirror sim_september.run_september_sim; tag_batch/demand_batch are
    the two audit-specific AI seams (entries, model) -> parsed JSON dict.
    Read-only: shadow DB, no sends, state-tables digest verified.
    """
    from database import Database
    from smart_scanner import SmartScanner
    from claude_parser import ClaudeParser
    from main import load_config
    import sim_september as sim

    config = load_config()
    model = config.get('claude', {}).get('model', DEFAULT_MODEL)
    # Cheap-model seam for the tag/demand passes. Defaults to the parser
    # model (proven callable on this deployment); config.claude.
    # class_audit_model overrides when a cheaper family is wanted.
    audit_model = (config.get('claude', {}).get('class_audit_model')
                   or model)
    # Audit-pass temperature (tag + demand are measurement calls; see
    # DEFAULT_AUDIT_TEMPERATURE). config.claude.class_audit_temperature
    # overrides; present-but-null means "model default" (omit the kwarg).
    # Opus-class audit models REJECT temperature — omit it there too rather
    # than 400 every batch (sim's dead-scoreboard lesson, 2026-07-26). The
    # value actually sent is reported as audit_temperature_sent. The replayed
    # scanner + parser stay at production temperature ON PURPOSE (sim parity;
    # variance is surfaced by run_class_audit_multi, not hidden).
    _claude_cfg = config.get('claude', {}) or {}
    if 'class_audit_temperature' in _claude_cfg:
        audit_temperature = _claude_cfg.get('class_audit_temperature')
    else:
        audit_temperature = DEFAULT_AUDIT_TEMPERATURE
    if sim._model_accepts_temperature(audit_model):
        audit_temperature_sent = audit_temperature
    else:
        audit_temperature_sent = None

    if real_db is None:
        real_db = Database()
    real_db_path = str(real_db.db_path)
    state_before = sim._state_tables_digest(real_db_path)

    max_emails = max(1, min(int(max_emails or MAX_EMAILS_PER_RUN),
                            MAX_EMAILS_HARD_CEILING))

    if shadow_dir is None:
        shadow_dir = tempfile.mkdtemp(prefix='classaudit_shadow_')
    shadow_path = os.path.join(shadow_dir, f'shadow_{uuid.uuid4().hex}.db')
    shadow_db, shadow_user_id = sim._seed_shadow_db(
        real_db, user_id, shadow_path)

    need_real_client = (fetch_metadata is None or fetch_full is None)
    if need_real_client:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        creds = get_user_credentials(user_id)
        if not creds:
            raise ValueError(
                f'No OAuth credentials for user {user_id} (re-auth needed)')
        gmail_client = _build_gmail_client_from_creds(creds)
    else:
        class _StubClient:
            service = None
        gmail_client = _StubClient()

    scanner = SmartScanner(gmail_client=gmail_client, model=model,
                           user_id=shadow_user_id, db=shadow_db)
    query = sim.build_window_query(start_date, end_date,
                                   scanner._build_scan_query)

    if fetch_metadata is None:
        def fetch_metadata(q, cap):
            return sim._live_fetch_metadata(scanner, q, cap)
    meta = fetch_metadata(query, max_emails) or []
    meta = scanner._exclude_own_emails(meta)
    total_in_window = len(meta)
    window_truncated = total_in_window >= max_emails
    meta = meta[:max_emails]

    # --- scanner verdicts (same write-free seam as the sim) ---------------
    if classify_fn is None:
        def classify_fn(sc, metadata):
            auto, remaining = sc._keyword_pre_filter(metadata)
            v = dict(getattr(sc, '_capture_verdicts', None) or {})
            ai = sc._classify_emails(remaining) if remaining else []
            return list(auto), list(ai), v
    auto_ids, ai_ids, _verdicts = classify_fn(scanner, meta)
    captured_ids = sorted(set(list(auto_ids) + list(ai_ids)))
    captured_set = set(captured_ids)

    # --- AI pass 1: tag EVERY in-window email -----------------------------
    if tag_batch is None:
        def tag_batch(entries, mdl):
            return _default_tag_batch(entries, mdl,
                                      temperature=audit_temperature_sent)
    tags_by_id = {}
    tag_failures = 0
    # Emails a FAILED tag batch never asked the model about. Before this the
    # loss was only visible as a batch count at the top of the payload, while
    # every class printed a confident tagged=N underneath it. The anchor run
    # lost 20 emails this way and still published a per-class scorecard.
    tag_unmeasured_ids = set()
    # Diagnosability (2026-07-30): batch failures were print-only, so a
    # 20/20-failed run reported "degraded" with no reachable cause (Render
    # logs are not queryable from the outside). Carry the first few
    # exception strings in the payload itself.
    first_errors = []

    def _note_error(stage, exc):
        if len(first_errors) < 5:
            first_errors.append(f'{stage}: {type(exc).__name__}: {exc}'[:400])

    for i in range(0, len(meta), TAG_BATCH_SIZE):
        chunk = meta[i:i + TAG_BATCH_SIZE]
        try:
            res = tag_batch([{'subject': m.get('subject'),
                              'sender': m.get('sender'),
                              'snippet': m.get('snippet')} for m in chunk],
                            audit_model) or {}
        except Exception as e:
            print(f'[class-audit] tag batch {i // TAG_BATCH_SIZE} '
                  f'failed: {e}')
            _note_error(f'tag_batch_{i // TAG_BATCH_SIZE}', e)
            tag_failures += 1
            tag_unmeasured_ids.update(
                m.get('id') for m in chunk if m.get('id'))
            continue
        rows = {}
        for row in (res.get('emails') or []):
            try:
                rows[int(row.get('email_index'))] = row
            except (TypeError, ValueError):
                continue
        for j, m in enumerate(chunk, 1):
            classes = [c for c in ((rows.get(j) or {}).get('classes') or [])
                       if c in SEPTEMBER_CLASSES]
            if classes:
                tags_by_id[m.get('id')] = classes

    # --- deterministic phase_in FLOOR (CLASS_AUDIT_PHASE_IN_FLOOR) ---------
    # Unioned into the model's tags over ALL in-window mail, so it also
    # recovers emails a FAILED tag batch never asked about. Never removes a
    # model tag — recall only, and precision is carried by
    # phase_in_floor_signals' context + strong/weak structure. Fail-open: a
    # regex explosion leaves the model's tags exactly as they were.
    phase_in_floor = _phase_in_floor_enabled()
    floor_signals_by_id = {}
    floor_added = 0
    if phase_in_floor:
        for m in meta:
            gid = m.get('id')
            if not gid:
                continue
            try:
                sigs = phase_in_floor_signals(m.get('subject'),
                                              m.get('snippet'),
                                              m.get('sender'))
            except Exception as e:
                print(f'[class-audit] phase_in floor failed on {gid}: {e}')
                _note_error('phase_in_floor', e)
                continue
            if not sigs:
                continue
            floor_signals_by_id[gid] = sigs
            existing = list(tags_by_id.get(gid) or [])
            if 'phase_in' not in existing:
                tags_by_id[gid] = existing + ['phase_in']
                floor_added += 1

    tagged_meta = [m for m in meta if m.get('id') in tags_by_id]

    # --- fetch + parse the CAPTURED emails, keeping ALL output keys -------
    if fetch_full is None:
        def fetch_full(sc, ids):
            return sc._fetch_full_emails(ids)
    kid_emails = fetch_full(scanner, captured_ids) or []
    kid_emails = sorted(kid_emails, key=lambda em: em.get('id') or '')

    known_children = [c for c in shadow_db.get_user_children(shadow_user_id)
                      if c.get('name')]
    prefs = shadow_db.get_user_priorities(shadow_user_id) or {}
    real_user = real_db.get_user(user_id) or {}
    user_name = ((real_user.get('display_name') or '').split()[0]
                 if real_user.get('display_name') else None)
    parser = ClaudeParser(
        model=model, user_name=user_name,
        priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
        known_children=known_children,
        user_id=shadow_user_id, db=shadow_db,
        timezone=(real_user.get('timezone') or 'America/New_York'),
    )
    if parse_fn is None:
        def parse_fn(p, chunk):
            return p._parse_batch(chunk) or {}
    bsize = getattr(parser, 'batch_size', 10) or 10
    parsed = {k: [] for k in ('events', 'action_items', 'schedule_changes',
                              'items_to_bring', 'kid_profile_signals')}
    window_max_date = None
    for i in range(0, len(kid_emails), bsize):
        chunk = kid_emails[i:i + bsize]
        # Replay clock (same as sim_september): anchor the parser's TODAY to
        # the batch's newest send date so 2025 relative dates resolve in-era.
        batch_dates = [parser._email_date_to_iso(e.get('date', ''))
                       for e in chunk]
        batch_dates = [d for d in batch_dates if d]
        parser.as_of_date = max(batch_dates) if batch_dates else None
        if parser.as_of_date:
            window_max_date = max(window_max_date or '', parser.as_of_date)
        try:
            b = parse_fn(parser, chunk) or {}
        except Exception as e:
            print(f'[class-audit] parse batch {i // bsize} failed: {e}')
            _note_error(f'parse_batch_{i // bsize}', e)
            continue
        _stamp_ids_all(b, chunk)
        for k in parsed:
            parsed[k].extend(b.get(k) or [])

    # --- the SHARED post-extraction pipeline (2026-07-30 instrument fix) --
    # Production's parse_emails runs a long post-extraction pipeline after
    # raw batch extraction (completeness pass, party/camp/FIRST-SESSION
    # backstops, routing, validators, dedup). This audit used to score raw
    # _parse_batch output, so every one of those passes was INVISIBLE to it
    # — first_session measured 0% while the marking pass was live. Run the
    # exact shared method production runs, anchored to the window's newest
    # send date so the in-era past-date filter behaves like a send on that
    # day would have. Deliberately NOT wrapped in try/except: a pipeline
    # crash must fail the run loudly, not quietly regress the scorecard
    # back to raw-extraction numbers.
    parser.as_of_date = window_max_date
    parsed = parser.run_post_extraction_pipeline(parsed, kid_emails)

    # --- duplicate census over the FINAL output (guard flip-condition) ----
    # Deterministic, read-only. Computed AFTER the shared pipeline so it
    # measures what actually survives to the digest; see compute_dup_metrics
    # for the buckets and why cross_date_pairs is the number the
    # DEDUP_CROSS_DATE_GUARD flip must not silently inflate.
    try:
        dup_metrics = compute_dup_metrics(parsed.get('events'))
    except Exception as e:
        print(f'[class-audit] dup metrics failed (reported null): {e}')
        dup_metrics = None

    # --- AI pass 2: demands for tagged + captured emails ------------------
    # Exonerate-dropped mode (CLASS_AUDIT_EXONERATE_DROPPED, default OFF):
    # also fetch bodies for tagged-but-DROPPED emails and run the same demand
    # pass on them, so a snippet-tagged marketing blast the scanner correctly
    # rejected scores DROPPED_NO_DEMANDS instead of a permanent
    # FAILED_CAPTURE. Fail-conservative: any fetch failure leaves demands
    # None and the email counts FAILED_CAPTURE exactly as before.
    exonerate_dropped = _exonerate_dropped_enabled()
    if demand_batch is None:
        def demand_batch(entries, mdl):
            return _default_demand_batch(entries, mdl,
                                         temperature=audit_temperature_sent)
    full_by_id = {em.get('id'): em for em in kid_emails}
    if exonerate_dropped:
        dropped_tagged_ids = sorted(
            m.get('id') for m in tagged_meta
            if m.get('id') and m.get('id') not in captured_set)
        if dropped_tagged_ids:
            try:
                for em in (fetch_full(scanner, dropped_tagged_ids) or []):
                    full_by_id.setdefault(em.get('id'), em)
            except Exception as e:
                print(f'[class-audit] dropped-body fetch failed '
                      f'(emails stay FAILED_CAPTURE): {e}')
    demand_targets = [m for m in tagged_meta
                      if (m.get('id') in captured_set or exonerate_dropped)
                      and m.get('id') in full_by_id]
    demands_by_id = {}
    demand_failures = 0
    for i in range(0, len(demand_targets), DEMAND_BATCH_SIZE):
        chunk = demand_targets[i:i + DEMAND_BATCH_SIZE]
        entries = []
        for m in chunk:
            em = full_by_id[m.get('id')]
            entries.append({'subject': em.get('subject'),
                            'sender': em.get('sender'),
                            'body': em.get('body'),
                            'date': em.get('date')})
        try:
            res = demand_batch(entries, audit_model) or {}
        except Exception as e:
            print(f'[class-audit] demand batch {i // DEMAND_BATCH_SIZE} '
                  f'failed: {e}')
            _note_error(f'demand_batch_{i // DEMAND_BATCH_SIZE}', e)
            demand_failures += 1
            continue
        rows = {}
        for row in (res.get('emails') or []):
            try:
                rows[int(row.get('email_index'))] = row
            except (TypeError, ValueError):
                continue
        for j, m in enumerate(chunk, 1):
            demands_by_id[m.get('id')] = rows.get(j)  # may be None

    # --- deterministic scoring --------------------------------------------
    # Same resolver the parser uses for unknown-kid profile signals, reading
    # the REAL db (read-only: two SELECTs per signal). It must NOT read the
    # shadow: _seed_shadow_db copies children/watched_senders/priorities but
    # never sender_kid_bindings or learned_senders, so a shadow-backed
    # resolver structurally abstains on its two binding paths and the audit
    # under-reports the live write gate (2026-07-30 finding: this is why the
    # fixture-proven GAP 1a fix showed a zero here). Production resolution
    # consults the customer's real stores, so scoring against real_db is the
    # honest measurement. Flag-gated exactly like production.
    def _resolve_signal_kid(sig):
        from attribution_rules import (profile_signal_resolution_enabled,
                                       resolve_profile_signal_kid_with_db)
        if not profile_signal_resolution_enabled():
            return None
        return resolve_profile_signal_kid_with_db(
            real_db, user_id, sig.get('source_sender') or '',
            known_children)[0]

    email_rows = []
    for m in tagged_meta:
        gid = m.get('id')
        captured = gid in captured_set
        extracted = _extracted_for_email(parsed, gid) if captured else {}
        demands = (demands_by_id.get(gid)
                   if (captured or exonerate_dropped) else None)
        results = {}
        for cls in tags_by_id.get(gid) or []:
            results[cls] = score_email_class(cls, demands, extracted,
                                             captured,
                                             resolve_kid=_resolve_signal_kid)
        row = {
            'id': gid, 'subject': m.get('subject'),
            'sender': m.get('sender'),
            'captured': captured,
            'classes': tags_by_id.get(gid) or [],
            'results': results,
        }
        # Which deterministic signals put this email in phase_in, so a floor
        # tag is always eyeball-checkable ("was that really a phase-in?")
        # rather than an unexplained row in the denominator.
        if floor_signals_by_id.get(gid):
            row['phase_in_floor_signals'] = floor_signals_by_id[gid]
        email_rows.append(row)

    scorecard = build_scorecard(email_rows)

    state_after = sim._state_tables_digest(real_db_path)
    state_untouched = bool(state_before) and state_before == state_after

    return {
        'user_id': user_id,
        'window': {'start': start_date, 'end_exclusive': end_date},
        'model': model,
        'audit_model': audit_model,
        # Float actually sent to the tag/demand passes, or None when omitted
        # (config null / Opus-class audit model). The replayed scanner+parser
        # run at production temperature by design — see the determinism block
        # at the top of this module.
        'audit_temperature_sent': audit_temperature_sent,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'window_truncated': window_truncated,
        'counts': {
            'in_window': total_in_window,
            'considered': len(meta),
            'captured': len(captured_ids),
            'tagged': len(tagged_meta),
            'tag_batch_failures': tag_failures,
            # Emails a failed tag batch never asked the model about. A
            # per-class tagged=0 next to a positive number here is UNMEASURED,
            # not a clean zero (the anchor 2026-07 run: 20).
            'tag_unmeasured_emails': len(tag_unmeasured_ids),
            # Emails the deterministic floor added to phase_in that the model
            # did not tag (0 when CLASS_AUDIT_PHASE_IN_FLOOR is off).
            'phase_in_floor_added': floor_added,
            'demand_batch_failures': demand_failures,
            'extracted_events': len(parsed['events']),
            'extracted_actions': len(parsed['action_items']),
            'extracted_schedule_changes': len(parsed['schedule_changes']),
            'extracted_kid_profile_signals':
                len(parsed['kid_profile_signals']),
            'max_emails_cap': max_emails,
            # First few batch-failure exceptions (tag/parse/demand), so a
            # degraded run carries its own cause. [] on a clean run.
            'first_errors': first_errors,
        },
        # A failed tag/demand batch means UNMEASURED emails, never zeros.
        'audit_status': ('degraded' if (tag_failures or demand_failures)
                         else 'ok'),
        # Which gates this run measured. Every flag that changes what an
        # audit number MEANS gets echoed here, so a scorecard is never read
        # against the wrong prompt/gate (the 2026-07-30 post-fix run had to
        # be attributed from /admin/flags by hand — never again).
        'flags': {
            'profile_signal_kid_resolution': _profile_resolution_flag_state(),
            # Where the scorer's resolver read its binding stores. 'real_db'
            # = the customer's actual sender_kid_bindings + learned_senders
            # (read-only), matching production. Runs before 2026-07-30 read
            # the shadow DB, which never holds those tables — their
            # welcome_back rows under-report and are not comparable.
            'profile_resolver_reads': 'real_db',
            'youth_sport_classifier_fix': _flag_state(
                'smart_scanner', '_youth_sport_classifier_fix_enabled'),
            'season_start_extraction': _flag_state(
                'claude_parser', '_season_start_extraction_enabled'),
            'class_audit_exonerate_dropped': exonerate_dropped,
            # Which TAGGER produced this scorecard. A phase_in number from a
            # run with this off measured the narrow two-phrase prompt and no
            # floor; it is not comparable to one with it on.
            'class_audit_phase_in_floor': phase_in_floor,
            # The dup_metrics block is this flag's flip condition — a
            # scorecard's duplicate counts are meaningless without knowing
            # which dedup behavior produced them.
            'dedup_cross_date_guard': _flag_state(
                'claude_parser', '_dedup_cross_date_guard_enabled'),
        },
        # Instrument provenance (2026-07-30): this run scored the SHARED
        # production post-extraction pipeline, not raw _parse_batch output.
        # Scorecards from runs before this field existed are NOT comparable
        # (they measured extraction only).
        'pipeline': {
            'post_extraction': 'production',
            'as_of_date': (window_max_date or '')[:10] or None,
        },
        # Same-email duplicate census over the final events (null only if
        # the census itself crashed — never silently absent).
        'dup_metrics': dup_metrics,
        'scorecard': scorecard,
        'emails': email_rows,
        'safety': {
            'real_db_path': real_db_path,
            'state_untouched': state_untouched,
            'shadow_db_path': shadow_path,
        },
    }


# ----------------------------------------------------------------------------
# Median-of-N (the sim's aggregate_multi_run pattern, applied per class).
# The replayed scanner + parser run at production temperature, so a SINGLE
# audit run is a coin flip on the stochastic margins; the governance number is
# the per-class MEDIAN full_rate across N runs, published WITH the min-max
# band and the raw per-run counts so variance is visible in every result.
# ----------------------------------------------------------------------------

def aggregate_class_audit_multi(run_results):
    """Roll N single-run class-audit results (from run_class_audit) into a
    per-class median+band summary. Pure math over already-computed scorecards
    — triggers NO audit runs itself.

    Per class: median/min/max full_rate across runs, the raw per-run
    full_rate values, and each run's verdict counts. Runs whose full_rate is
    None (nothing measurable) are excluded from the median/band but still
    visible in the values list. A degraded run (failed tag/demand batches)
    degrades the whole aggregate — a partly-unmeasured band must never read
    as a clean N-run number (same loudness rule as the sim's
    grading_failures)."""
    import sim_september as sim
    run_results = list(run_results or [])
    classes = {}
    for cls in SEPTEMBER_CLASSES:
        cards = [((r.get('scorecard') or {}).get(cls) or {})
                 for r in run_results]
        vals = [c.get('full_rate') for c in cards]
        present = [v for v in vals if v is not None]
        classes[cls] = {
            'full_rate_median': sim._median(present),
            'full_rate_min': (min(present) if present else None),
            'full_rate_max': (max(present) if present else None),
            'full_rate_values': vals,
            'per_run_counts': [c.get('counts') for c in cards],
            'per_run_measurable': [c.get('measurable') for c in cards],
        }
    degraded_runs = sum(1 for r in run_results
                        if r.get('audit_status') != 'ok')
    return {
        'runs': len(run_results),
        'degraded_runs': degraded_runs,
        'audit_status': ('degraded' if degraded_runs else 'ok'),
        'classes': classes,
        'per_run': [{'run': i,
                     'audit_status': r.get('audit_status'),
                     'audit_temperature_sent': r.get('audit_temperature_sent'),
                     'counts': r.get('counts')}
                    for i, r in enumerate(run_results, 1)],
        # Full first run kept for per-email drill-down (same shape the
        # single-run consumers already read).
        'first_run': (run_results[0] if run_results else None),
    }


def run_class_audit_multi(user_id, start_date, end_date,
                          runs=MULTI_RUN_DEFAULT, **kwargs):
    """Run the full class audit `runs` times and aggregate into a per-class
    median+band summary (aggregate_class_audit_multi). `runs` is clamped to
    [1, MULTI_RUN_MAX]. All other kwargs pass through to run_class_audit
    (injectable seams included, so this is testable offline). Each run is a
    fresh shadow DB; nothing accumulates across runs."""
    runs = max(1, min(int(runs or MULTI_RUN_DEFAULT), MULTI_RUN_MAX))
    results = []
    for _ in range(runs):
        results.append(run_class_audit(user_id, start_date, end_date,
                                       **kwargs))
    agg = aggregate_class_audit_multi(results)
    agg['user_id'] = user_id
    agg['window'] = {'start': start_date, 'end_exclusive': end_date}
    agg['generated_at'] = datetime.now(timezone.utc).isoformat()
    return agg
