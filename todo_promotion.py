"""Surface important dated to-dos as events.

Founder direction (2026-06-07): "we don't currently show to-dos, I want to
prioritize important things as events." The v2 digest renders EVENTS, not action
items, so an important dated to-do ("Return the Take-Home Folder by Monday") is
invisible. This pass adds a matching EVENT on the to-do's deadline date so it
shows in This Week / Coming Up — while leaving optional/undated to-dos alone.

The original action_item is left in place (it's invisible in today's layout); the
event is what surfaces. Deduped against existing events. Carries kid attribution
and source metadata, and the original item's `_extracted_via` so the verifier's
truncated date-check skip still applies (a resolved deadline like Monday->6/8 is
not verbatim in the body and would otherwise be dropped).

TODO_SURFACE (2026-06-30): the v2 renderer IS now wired to show dated to-dos as
proper "To do" rows (the existing action-row path, "Due <date>" framing), so the
mint-a-fake-event hack is no longer needed for non-camp items. When the
TODO_SURFACE gate is ON for a user, this pass STOPS promoting dated to-dos into
standalone events — they render via the To-do surface instead — with ONE
exception: a camp-prep dated to-do that shares its source email (or same-date +
same camp sender) with an existing camp/first-day EVENT is STILL promoted, so the
existing render-time camp fold (_v2_fold_camp_firstday_cross_bin) keeps it folded
UNDER the camp card rather than floating it in the To-do section. Gate OFF
(default) -> promote everything exactly as before (byte-identical).
"""
import os
import re


# Single source of truth for the parent_actionable decision rule. Used by BOTH
# the parse-time extractor prompt (claude_parser.py) and the founder backfill
# classifier (web_server.py:_todo_actionable_classify_batch) so the two can't
# drift. Neutral =1/=0 framing; each caller wraps it with its own I/O contract.
PARENT_ACTIONABLE_RUBRIC = (
    "parent_actionable=1 ONLY when the recipient PARENT is the actor AND it is "
    "a concrete task the parent must actually do (register, pay, RSVP, submit "
    "or return a form, set up an account/portal, confirm with the camp/school, "
    "arrange a ride, sign up).\n"
    "parent_actionable=0 for: FYIs and notes the parent only reads (view a "
    "video, note that pickup times are approximate, save someone's contact, log "
    "in to review a statement/report); shopping or promo prompts (browse and "
    "purchase merchandise); and tasks whose actor is a teacher, staff member, "
    "or another named person rather than the parent (collect student "
    "signatures, reprint thank-you cards, 'Marissa needs to confirm with "
    "camp').\n"
    "Decide on the ACTOR and whether it is a CONCRETE task, not on keywords. "
    "When unsure, use 0."
)


# Tightening addendum (2026-07-23). Grounded in the 07-21 scoreboard's real
# extra_item over-extractions. Appended to the base rubric ONLY when
# PARENT_ACTIONABLE_TIGHTEN_ENABLED is set (default OFF -> base rubric verbatim,
# byte-identical). Three explicit DROP rules + one KEEP/DROP discriminator so
# the model doesn't overcorrect and start dropping legitimate dated asks. The
# discriminator is NOT "volunteer asks are bad" — it is scope + actor + whether
# a concrete deadline or tied dated event exists.
_PARENT_ACTIONABLE_TIGHTEN_ADDENDUM = (
    "\n\nADDITIONAL DROP RULES (set parent_actionable=0 — these are the "
    "over-extractions we most want to stop):\n"
    "(a) OUT OF SCOPE. This is a school/kids'-activity inbox assistant. Drop "
    "tasks that belong to a MEDICAL provider, a commercial/retail sender, or "
    "any non-school, non-kids'-activity context. Example DROP: 'Check the "
    "Elliston Pediatrics portal for visit notes' (a pediatric-office "
    "notification, not school).\n"
    "(b) INTERNAL STAFF/TEACHER COORDINATION. Drop tasks where the actor is a "
    "teacher, room parent, or organizer coordinating amongst staff/class "
    "parents rather than a task THIS parent must personally do. Example DROP: "
    "'Confirm Friday Central Park chaperones are secured' (internal "
    "teacher-to-class-parent coordination, not the recipient parent's task).\n"
    "(c) OPEN-ENDED / DATELESS GENERIC VOLUNTEER OR OPTIONAL ASK. Drop "
    "volunteer or optional asks that have NO deadline AND are NOT tied to a "
    "concrete dated event. Example DROP: 'Sign up to provide nut-free treats "
    "for teachers' (generic, dateless, no tied event).\n"
    "KEEP/DROP DISCRIMINATOR (do NOT overcorrect — a volunteer ask is NOT "
    "automatically noise):\n"
    "- KEEP 'Sign up to chaperone the 1S science trip' — a volunteer ask TIED "
    "TO A REAL DATED EVENT (the science trip).\n"
    "- DROP 'Sign up to provide nut-free treats for teachers' — same shape but "
    "DATELESS and tied to no concrete event.\n"
    "The line: KEEP anything with a concrete DEADLINE (a permission slip due by "
    "a date, 'Register for childcare by Oct 7', 'Fill out the P+T survey by "
    "Oct 3') OR tied to a real DATED EVENT, even if optional. DROP only when it "
    "is (a) out of scope, (b) pure internal staff coordination, or (c) an "
    "open-ended volunteer/optional ask with NO deadline AND no tied dated event."
)


def parent_actionable_tighten_enabled():
    """Is the parent_actionable rubric tightening ON? Default OFF (returns the
    base rubric verbatim -> byte-identical prompt). Env var
    PARENT_ACTIONABLE_TIGHTEN_ENABLED read at CALL TIME so a Render flip takes
    effect on the next parse with no redeploy. Fail-open -> False (base rubric,
    the looser/keep-more behavior — an over-extraction is recoverable, a missed
    task is not)."""
    try:
        v = (os.environ.get('PARENT_ACTIONABLE_TIGHTEN_ENABLED') or '').strip().lower()
        return v in ('1', 'true', 'yes', 'on')
    except Exception:
        return False


def parent_actionable_rubric():
    """The parent_actionable decision rule text to embed in the classifier
    prompt. Base rubric when the tighten flag is OFF (byte-identical to the
    pre-flag string); base + tightening addendum when ON. Both callers
    (claude_parser main prompt, web_server backfill classifier) go through this
    so the two can't drift and one flag flips both."""
    if parent_actionable_tighten_enabled():
        return PARENT_ACTIONABLE_RUBRIC + _PARENT_ACTIONABLE_TIGHTEN_ADDENDUM
    return PARENT_ACTIONABLE_RUBRIC


# ===========================================================================
# DEADLINE vs OCCURRENCE — the event/task bucket rule (2026-08-02).
#
# THE BUG (founder specimen, her own SMS submission, verified in prod):
#   action_items: task="Save the date for One More Day of Camp at Ramapo",
#                 item_type=action, deadline=2026-10-04
# "One More Day of Camp" is a thing that HAPPENS on Oct 4. There is nothing
# for her to do. It belongs in events.
#
# THE FORK IS THE MODEL'S BUCKET CHOICE, and nothing downstream re-decides it,
# so the fix has to land in the PROMPT — in BOTH prompts, because both got it
# wrong. The shared inbox prompt only ever mentioned a save-the-date inside the
# URGENCY rubric, i.e. it had already assumed one IS an action item and was
# merely grading its priority. The SMS dedicated prompt said nothing at all.
#
# WHY THIS IS NOT A PHRASE LIST (founder: "I don't want another patch"). The
# rule is about what the DATE MEANS, not about which words announced it:
# an occurrence date is when the thing happens; a deadline is when the parent
# must have done something. "Save the date" and "mark your calendar" are
# instances of the occurrence case and are deliberately NOT enumerated here —
# enumerating them would only fix the sentences we happened to think of.
#
# WHY NOT parent_actionable: it is absent from the SMS action_items schema
# entirely (claude_parser._build_user_submitted_prompt), so on the path this
# specimen actually took the signal does not exist. And on the email path it
# is the wrong axis: PARENT_ACTIONABLE_RUBRIC sets 0 for save-the-dates AND
# pure FYIs AND teacher-actor tasks alike, so promoting every dated
# parent_actionable=0 row would float teacher noise onto the family calendar.
# Necessary but not sufficient. It stays a guard (below), never the classifier.
#
# WHY NOT promote_dated_todos_to_events: that pass ADDS an event and KEEPS the
# to-do, so the spurious to-do the founder complained about would survive.
#
# FAIL DIRECTION, which governs every line of this: wrongly turning a real task
# into an event means a parent is never told to DO something — a form goes
# unsubmitted, an RSVP is missed. That is strictly worse than a save-the-date
# sitting on the to-do list. So the rule is ONE-DIRECTIONAL and GATED ON
# ABSENCE: emit an event ONLY when there is no parent act at all AND the date
# is the occurrence of a named happening. Any parent action, or any inability
# to tell the two apart, emits an action item.
#
# Shared between both prompts through event_vs_task_rubric() for the same
# reason PARENT_ACTIONABLE_RUBRIC is shared between the parser and the
# backfill: two copies of a rule drift, one copy cannot.
# ===========================================================================

EVENT_VS_TASK_RUBRIC = (
    "Decide which bucket a dated item belongs in by asking ONE question about "
    "its date: is that date WHEN THE THING HAPPENS, or is it a date BY WHICH "
    "the parent must have done something?\n"
    "- OCCURRENCE (the date is when it happens) -> it is an EVENT. Nobody has "
    "to perform an act; the parent is being told about a day. Examples: 'One "
    "More Day of Camp at Ramapo, Oct 4', 'Last day of camp is Friday', "
    "'School starts Sept 3', 'Picture day is Thursday'. Wording that only "
    "asks the parent to remember, note, or calendar the day adds no task to "
    "it, because remembering is not doing.\n"
    "- DEADLINE (the date is when it is due) -> it is an ACTION ITEM. The "
    "parent must personally perform a discrete act by that date: register, "
    "sign up, pay, RSVP, submit, return, bring, send, sign, order, book, "
    "arrange, confirm, fill out. Examples: 'Buy Disney On Ice presale tickets "
    "starting August 4 at 10 AM ET', 'Open the Punchbowl invitation to RSVP "
    "for the party', 'The medication form is due back Monday'.\n"
    "THIS TEST IS ONE-DIRECTIONAL AND GATED ON ABSENCE. Emit an EVENT only "
    "when there is NO act for the parent to perform AND the date is the "
    "occurrence of a named happening. If the item carries ANY parent action, "
    "or you cannot tell a deadline from an occurrence, emit an ACTION ITEM. "
    "A missed to-do (an unsubmitted form, a missed RSVP) costs the parent far "
    "more than a merely-informational item sitting on her to-do list.\n"
    "When one sentence does BOTH ('the Gala is Nov 2, buy tickets by Oct 20'), "
    "emit BOTH: the event on Nov 2 and the action item due Oct 20.\n"
    "Title an event with the happening itself, stripped of whatever preamble "
    "announced it: 'One More Day of Camp at Ramapo', not the full sentence "
    "that introduced it."
)


def event_vs_task_rule_enabled():
    """Is the deadline-vs-occurrence bucket rule ON? Default OFF, which means
    BOTH prompts are byte-identical to today. Env var DEADLINE_VS_OCCURRENCE_RULE
    read at CALL TIME so a Render flip takes effect on the next parse with no
    redeploy. Fail-open -> False (today's behavior: a save-the-date stays a
    to-do, which is the harmless direction)."""
    try:
        from user_config import env_flag
        return env_flag('DEADLINE_VS_OCCURRENCE_RULE', default_on=False)
    except Exception:
        return False


def event_vs_task_rubric():
    """The deadline-vs-occurrence rule text to embed in a prompt, or '' when
    the flag is OFF. BOTH callers (the shared inbox prompt and the SMS
    dedicated prompt in claude_parser) go through this module so the two
    cannot drift and one flag flips both."""
    if not event_vs_task_rule_enabled():
        return ''
    return EVENT_VS_TASK_RUBRIC


# The SMS dedicated prompt is a deliberately SMALL fork with a hard 3000-char
# budget (test_dedicated_prompt_is_short_and_has_no_curation_language), and
# with the fork's base at ~2920 chars the room for this rule is ~270. This is
# the same rule compressed to fit, NOT a second rule: it keeps the full
# version's three load-bearing clauses — bucket on what the date MEANS;
# asking her to remember a day adds no task; any parent action or any doubt
# emits an action item (the one-directional fail-safe) — and
# tests/test_event_vs_task.py pins each clause against BOTH texts so the two
# variants cannot drift apart in meaning. Everything else (examples, the
# cost rationale, the emit-both sentence) lives only in the full rubric.
EVENT_VS_TASK_RUBRIC_SMS = (
    "Bucket by what the date MEANS. WHEN THE THING HAPPENS (even if she is "
    "only asked to remember it) -> EVENT named for the happening. A date "
    "she must act by (register, pay, RSVP, return, sign) -> action item. "
    "Any parent action or doubt -> action item."
)


def event_vs_task_rubric_sms():
    """The compressed variant for the SMS dedicated prompt, or '' when the
    flag is OFF. Same flag, same module, same rule — shorter words."""
    if not event_vs_task_rule_enabled():
        return ''
    return EVENT_VS_TASK_RUBRIC_SMS


# ---------------------------------------------------------------------------
# The fail-direction guard. A prompt change cannot be unit-tested offline, so
# this deterministic post-parse assertion is the part that CAN be pinned: it
# refuses to let anything carrying a parent action stay in events, no matter
# what the model decided.
#
# ONE-DIRECTIONAL by construction: it only ever moves event -> action_item.
# It can never move an action item into events, so it cannot itself cause the
# failure it exists to prevent.
#
# Leading-imperative match only ("Return the health form"), because a verb in
# the middle of a title is usually descriptive ("Info Session on how to
# register"). Deliberately small — this is a backstop, not the classifier.
#
# KNOWN AND ACCEPTED COST: a real event whose NAME starts with one of these
# verbs ("Bring a Friend Day") is demoted to a dated to-do. It still renders,
# on the wrong surface. That is the cheap direction of the trade and we are
# not adding an exception list to rescue it.
# ---------------------------------------------------------------------------
_PARENT_ACTION_VERB_RE = re.compile(
    r'^\s*(?:please\s+)?(?:re-?)?'
    r'(?:register|sign\s+up|sign|rsvp|pay|submit|return|bring|send|arrange|'
    r'enroll|complete|fill\s+out|order|purchase|buy|book|reserve|renew|'
    r'confirm|drop\s+off)\b',
    re.IGNORECASE,
)


def carries_parent_action(row) -> bool:
    """True when this row plainly asks the PARENT to do something: its title
    opens with a parent-action imperative, or the extractor tagged it
    parent_actionable=1. Deterministic, fail-open -> False."""
    try:
        if not isinstance(row, dict):
            return False
        if str(row.get('parent_actionable')).strip() == '1':
            return True
        title = (row.get('title') or row.get('task') or '').strip()
        return bool(title) and bool(_PARENT_ACTION_VERB_RE.match(title))
    except Exception:
        return False


def demote_action_events(parsed_data) -> int:
    """Move any EVENT that carries a parent action back into action_items.
    Returns the number moved. Mutates parsed_data.

    The belt-and-suspenders half of the deadline-vs-occurrence change: if the
    new prompt rule ever over-fires and calls a real task an occurrence, this
    puts it back on the to-do list rather than letting it become a calendar
    row nobody is asked to act on.

    The demoted row is forced parent_actionable=1 for the same reason
    strip_action_deadline does it (see THE DEADLINE-STRIP INVARIANT above): an
    UNDATED action item only renders when on_your_list_member passes it, and
    that requires parent_actionable == '1'. Without this line, demoting an
    undated event would be a silent delete.

    Fail-open: any error leaves parsed_data untouched and returns 0."""
    try:
        if not isinstance(parsed_data, dict):
            return 0
        events = parsed_data.get('events')
        if not isinstance(events, list) or not events:
            return 0
        keep, demoted = [], []
        for e in events:
            if isinstance(e, dict) and carries_parent_action(e):
                demoted.append(e)
            else:
                keep.append(e)
        if not demoted:
            return 0
        actions = parsed_data.setdefault('action_items', [])
        if not isinstance(actions, list):
            return 0
        for e in demoted:
            a = dict(e)
            a['task'] = (e.get('title') or e.get('task') or '').strip()
            a.pop('title', None)
            a['deadline'] = e.get('date') or e.get('deadline') or None
            a.pop('date', None)
            a.pop('all_day', None)
            a['parent_actionable'] = 1
            a['_demoted_from_event'] = True
            actions.append(a)
        parsed_data['events'] = keep
        return len(demoted)
    except Exception:
        return 0


# Founder-first allowlist. The founder tests TODO_SURFACE on her own account
# before any fleet ramp. Adding to the env var (TODO_SURFACE=1) ramps everyone;
# an off-value (TODO_SURFACE=0) is the one-switch rollback that disables it even
# for the allowlist.
# 2026-07-11: founder opened the test to two friendlies ("no need to wait") —
# with the env var UNSET/EMPTY, exactly these three see the On-your-list
# section while the cleanup + design refresh land.
TODO_SURFACE_FOUNDER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'jpkafenbaum@gmail.com',
    'beckykatzdavis@gmail.com',
})


def todo_surface_enabled(user_email=None):
    """Is the dated-to-do surface ON for this user?

    FLEET-WIDE since 2026-07-19 (founder: "Ramp to do list ... to all users",
    after 18 days as her own canary). TODO_SURFACE is now a KILL SWITCH: an
    explicit off-value (0/false/no/off) rolls the feature back fleet-wide
    (founder included), read at call time, no redeploy. The founder allowlist
    constant stays parked as the documented one-flip rollback to canary-only
    (restore the membership check on the final return). Fail-open on error
    returns False = the item still shows, as an event."""
    try:
        v = (os.environ.get('TODO_SURFACE') or '').strip().lower()
        if v in ('0', 'false', 'no', 'off'):
            return False
        return True
    except Exception:
        return False


# ===========================================================================
# 'On your list' membership — ONE shared test, used everywhere the undated
# to-do surface is assembled or counted (2026-07-12, founder-ordered item 8).
#
# Before this, three call sites open-coded the same rule ("undated AND
# parent_actionable==1"): the digest render filter (digest_sender ~17650), the
# durable re-load filter (main ~2176), and the /done page open_count
# (web_server ~5736). The founder saw '10 open' in the email and '17 still open'
# on the done page because those counts diverged. This helper is the single
# source of truth so the section and every count agree — one list, one number.
#
# It also layers on the ADMIN-RESIDUE VETO: administrative acknowledgments
# ("Review and accept required policies", "Verify parental consent") are noise
# on the undated surface even when the tagger left them parent_actionable=1. A
# wrongly-vetoed row still lives in the timeline (recoverable), so the founder's
# "bias harder toward quiet" holds for this surface only.
# ===========================================================================

# Deterministic admin-residue patterns. Case-insensitive. A task matching ANY
# of these is an administrative acknowledgment, NOT a real parent to-do — UNLESS
# it also carries money (a $ amount / 'fee' / 'balance' / 'pay') or an explicit
# deadline word ('by <date>' / 'due'), in which case it survives (a real
# consequence attaches).
_ADMIN_RESIDUE_PATTERNS = (
    # FYI-LEAD (founder, 2026-07-13: jpkafenbaum's list carried "Note that
    # Camp Central and Central Synagogue Nursery School cannot apply any
    # lotions..." as a to-do). A task that OPENS by telling the parent to
    # take note of something is information, not an action — the AI tagger
    # sometimes marks these pa=1 anyway. Money/deadline escapes below still
    # apply ("Note that the $80 balance is due Friday" survives).
    r'^(?:please\s+)?note\s+that\b',
    r'^(?:fyi|please\s+note|be\s+aware|keep\s+in\s+mind|reminder\s+that)\b',
    r'\b(?:accept|review)\b[^.]*\brequired\s+policies\b',
    r'\breview\b[^.]*\baccept\b[^.]*\bpolic',
    r'\b(?:verify|give|confirm)\b[^.]*\bparental\s+consent\b',
    r'\baccept\b[^.]*\bthe\s+terms\b',
    r'\baccept\s+terms\b',
    r'\backnowledge\b[^.]*\b(?:handbook|policy|policies)\b',
    r'\breview\b[^.]*\b(?:policies|terms|waiver\s+of\s+liability)\b',
)
_ADMIN_RESIDUE_RE = re.compile('|'.join(_ADMIN_RESIDUE_PATTERNS), re.IGNORECASE)

# NAVIGATIONAL-INSTRUCTION VETO (2026-07-14 item 2). "Check Ramapo Camp Portal
# for new message from camp office" is a 'go read something somewhere'
# instruction — log in to a portal/account/app/inbox to READ a message/update/
# announcement — not a concrete task. High-precision shapes only:
#   (a) check|log in to|visit <=40 chars> <portal|account|website|app|inbox>
#       ... <message|update|announcement|news>
#   (b) 'check X for new message(s)' (the founder's exact anchor)
# A DELIVERABLE/DEADLINE guard (below) overrides this: if the title also names
# a concrete thing to produce (form, waiver, pay, sign, submit, upload, bring,
# RSVP, register, deadline, due, $), it's a real task and survives.
_NAV_INSTRUCTION_PATTERNS = (
    r'^(?:please\s+)?(?:check|log\s?in\s+to|visit)\s+.{0,40}?'
    r'\b(?:portal|account|website|app|inbox)\b.*?'
    r'\b(?:message|messages|update|updates|announcement|announcements|news)\b',
    r'\bcheck\b.*?\bfor\s+(?:a\s+)?new\s+messages?\b',
)
_NAV_INSTRUCTION_RE = re.compile(
    '|'.join(_NAV_INSTRUCTION_PATTERNS), re.IGNORECASE)

# Concrete deliverable/deadline tokens — their presence means the parent has a
# real thing to DO, so the navigational veto must NOT fire (precision guard).
# 'Check SchoolDoc account to update health forms' and 'Log in to portal to
# sign the waiver' both survive because of this.
_NAV_DELIVERABLE_RE = re.compile(
    r'\b(?:form|forms|waiver|pay|payment|register|registration|sign|submit|'
    r'upload|bring|rsvp|deadline|due|complete|fill\s+out|permission\s+slip|'
    r'health\s+forms?)\b|\$',
    re.IGNORECASE,
)

# Money / consequence escapes: if any of these appear the task is a real
# obligation and is NOT vetoed. '$' amount, the words fee/balance/pay, or an
# explicit deadline ('by <something>' / 'due').
_ADMIN_MONEY_RE = re.compile(
    r'\$\s?\d|\bfee\b|\bbalance\b|\bpay\b|\bpayment\b|\bowe\b|\bcost\b',
    re.IGNORECASE,
)
_ADMIN_DEADLINE_RE = re.compile(
    r'\bby\s+(?:\w)|\bdue\b|\bdeadline\b|\bbefore\s+\w', re.IGNORECASE)


def admin_residue_veto(task_text) -> bool:
    """True when `task_text` is noise on the undated 'On your list' surface —
    an administrative acknowledgment (item 8) OR a navigational 'go read
    something somewhere' instruction (item 2, 2026-07-14). Purely deterministic
    + fail-open (any error -> False = keep the row). A money amount or an
    explicit deadline word overrides the acknowledgment veto; a concrete
    deliverable/deadline token overrides the navigational veto: those carry a
    real task, so the row survives even if it also mentions policies or a
    portal."""
    try:
        t = (task_text or '').strip()
        if not t:
            return False
        # Navigational-instruction veto (item 2): 'go read something somewhere'.
        # Fires only when NO concrete deliverable/deadline token is present.
        if _NAV_INSTRUCTION_RE.search(t) and not _NAV_DELIVERABLE_RE.search(t):
            return True
        if not _ADMIN_RESIDUE_RE.search(t):
            return False
        # Escapes: a real consequence (money or a deadline) keeps the row.
        if _ADMIN_MONEY_RE.search(t) or _ADMIN_DEADLINE_RE.search(t):
            return False
        return True
    except Exception:
        return False


def on_your_list_member(row) -> bool:
    """The SINGLE 'On your list' membership test. A stored/parsed action_item row
    (dict) belongs on the undated to-do surface iff:
      - it has NO deadline (undated; dated rows render in their dated sections), AND
      - the parser tagged it parent_actionable == 1 (parent is the actor + a
        concrete task; NULL/0 are not shown — fail toward quiet), AND
      - it is not vetoed as admin residue (item 8).
    Call this from the render filter, the durable re-load, and the done-page
    count so all three agree. Fail-open on a malformed row -> False (excluded)."""
    try:
        if not isinstance(row, dict):
            return False
        if (row.get('deadline') or '').strip():
            return False
        if str(row.get('parent_actionable')).strip() != '1':
            return False
        if admin_residue_veto(row.get('task') or row.get('title') or ''):
            return False
        return True
    except Exception:
        return False


# ===========================================================================
# THE DEADLINE-STRIP INVARIANT (2026-08-02, third instance of the same bug).
#
# THE ASYMMETRY, stated once so nobody has to re-derive it:
#   A DATED action item renders in the digest's dated sections REGARDLESS of
#   its parent_actionable value (digest_sender._generate_html_v2 buckets it by
#   deadline and never consults the column).
#   An UNDATED action item renders ONLY if on_your_list_member above passes it,
#   and that requires parent_actionable == '1'.
#
# THEREFORE: any pass that nulls an action item's deadline WITHOUT also forcing
# parent_actionable = 1 SILENTLY DELETES every parent_actionable != 1 row it
# touches. The row is not hidden, does not reach the recoverable Hidden footer,
# and does not appear in any count. It simply stops rendering. That is the
# cardinal error in this product, and it has now been introduced three separate
# times by three different passes, each of which was individually reasonable.
#
# THE RULE: a deadline strip on an action item is TWO operations, never one, and
# they are only ever performed together. There are exactly TWO places in the
# codebase allowed to perform them:
#   * IN-MEMORY (parsed rows, pre-persist): this function. Its callers are
#     claude_parser.apply_availability_deadline_guard and
#     family_filters.apply_conditional_policy_demotion.
#   * DURABLE (stored rows): database.demote_action_dateless / its
#     database_pg twin, which do both in a single UPDATE statement. Its callers
#     are radar_critic_sweep's DEMOTE_DATELESS verdict and
#     /admin/repair-availability-deadlines.
# tests/test_deadline_strip_invariant.py scans the repo and FAILS the moment an
# unsanctioned third site appears. If you need to strip a deadline somewhere
# new, call one of the two above; do not open-code it. The scan covers SQL as
# well as Python on purpose: the durable instance nulled the column in an UPDATE
# statement, which a Python-only or AST-adjacency check would have missed.
#
# WHY FORCING pa=1 IS THE SAFE DIRECTION: every strip site's own semantics are
# "this row is real, its DATE is not" (an availability window, an ungrounded
# guess, a critic DEMOTE_DATELESS verdict). A row we just affirmed is real must
# keep rendering. admin_residue_veto still applies to the surface, and an
# over-kept row is one extra low-value to-do; an under-kept one is gone.
# ===========================================================================

def strip_action_deadline(item, reason=None) -> bool:
    """Strip an in-memory action item's deadline AND force parent_actionable=1,
    atomically. The ONLY sanctioned way to remove a parsed action item's
    deadline. Returns True when a deadline was actually removed.

    The parent_actionable write is load bearing, not cosmetic — see the block
    comment above. Without it this is a silent delete for every pa != 1 row.

    Stashes the previous deadline on ``_deadline_stripped_from`` and the caller's
    ``reason`` on ``_deadline_strip_reason`` for logging/audit (both transient —
    action_items has no column for either, so they do not persist).

    Fail-open: a malformed row or any error leaves ``item`` untouched and
    returns False (the row keeps its date, which still renders)."""
    try:
        if not isinstance(item, dict):
            return False
        prev = str(item.get('deadline') or '').strip()
        if not prev:
            return False
        item['_deadline_stripped_from'] = prev
        if reason:
            item['_deadline_strip_reason'] = str(reason)
        item['deadline'] = None
        # See the block comment: an UNDATED action renders only when
        # on_your_list_member passes it, which requires parent_actionable == 1.
        item['parent_actionable'] = 1
        return True
    except Exception:
        return False


# ===========================================================================
# THE UNDATED-MINT INVARIANT (2026-08-03) — the OTHER half of the block above.
#
# The strip invariant closed the case where a row ARRIVES dated and a pass
# removes its date. It never covered the case where a row is MINTED undated in
# the first place, and that half is much larger. Measured against prod on
# 2026-08-03: 969 action_items rows were undated, not done, not dismissed, NOT
# hidden, and parent_actionable != 1 (948 NULL, 21 an explicit 0) across 45
# customers. on_your_list_member requires parent_actionable == '1', so every one
# of them rendered NOWHERE: no digest row, no Hidden footer, no hidden_reason,
# no count, and /api/history passes exclude_undated_actions=True so they are off
# the family timeline too. Roughly HALF of every undated to-do the system
# produces. 41% of a sampled 100 were real parent obligations (school health-form
# portals, 2026-27 enrollment, camp balances); 88% of sampled customers had at
# least one.
#
# WHY THE ROW HAS NO TAG. parent_actionable is the MODEL's field. The shared
# inbox prompt asks for it, and the model simply omits it on a large minority of
# items (948 of the 969 were NULL, only 21 a deliberate 0). The SMS dedicated
# prompt (claude_parser._build_user_submitted_prompt) does not carry the field in
# its action_items schema at ALL, so every undated to-do a parent TEXTS US is
# born untagged. items_to_bring has no such field by construction.
#
# ABSENCE IS NOT A VERDICT, and that distinction is the whole rule:
#   parent_actionable = 1    -> the tagger said the parent is the actor. Renders.
#   parent_actionable = 0    -> the tagger said she is NOT. A real decision; the
#                               rubric sets 0 for FYIs, teacher-actor tasks and
#                               save-the-dates, and overriding it would float
#                               teacher noise onto the to-do surface.
#   parent_actionable = NULL -> NOBODY DECIDED. The renderer nevertheless treats
#                               it exactly like a 0. That is the defect.
# So this helper fills the ABSENCE only and never overwrites a 0 — the same line
# database.repair_availability_actionable already draws ("never overwrite a
# deliberate 0"). It covers 948 of the 969 rows.
#
# NOT A SILVER BULLET, stated plainly because the founder has to weigh it: the
# junk in this pile has ALREADY passed every parse-time filter, so turning the
# rows on does not hand them to those filters a second time. Measured on the 62
# JUNK specimens: attribution_rules.is_marketing_sender caught 0, and
# family_filters.is_promotional_content caught 10 (16% combined, and zero false
# positives on 100 real rows). The judge cannot backstop it either while
# JUDGE_RENDER_SHADOW is on. Steady state, per user per day: ~0.29 real
# obligations recovered against ~0.15 uncaught junk surfaced.
#
# ONE CHOKEPOINT, TWO ENDS, mirroring the strip invariant exactly:
#   * IN-MEMORY (parsed rows, pre-persist): this function, called once at the
#     end of claude_parser.run_post_extraction_pipeline — the SHARED pass list
#     production and the september_class_audit replay instrument both run, so
#     the instrument keeps measuring what ships. The in-memory dict is what the
#     CURRENT digest renders, so a durable-only fix would delay every row by a
#     day and leave the stored row disagreeing with the sent email.
#   * DURABLE (stored rows): database.add_action_item / its database_pg twin
#     apply the same rule inside the INSERT, which is what covers the producers
#     that never go through parse_emails — the items_to_bring persist loops, the
#     forward-in/SMS ingest, the initial scan, the reparse endpoint.
# tests/test_deadline_strip_invariant.py scans the repo for both halves.
# ===========================================================================

def undated_mint_invariant_enabled():
    """Is the undated-mint invariant ON? UNDATED_ACTION_MINT_INVARIANT, default
    OFF, read at CALL TIME so a Render flip takes effect on the next parse with
    no redeploy. OFF = byte-identical to today. Fail-open -> False (today's
    behavior)."""
    try:
        from user_config import env_flag
        return env_flag('UNDATED_ACTION_MINT_INVARIANT', default_on=False)
    except Exception:
        return False


def mint_undated_actionable(item) -> bool:
    """Stamp parent_actionable=1 on an action item that is being MINTED UNDATED
    with no parent_actionable decision on it. Returns True when the stamp was
    actually applied.

    Fills an ABSENCE only. A row that already carries 1 or 0 (in any of the
    shapes the pipeline uses: int, str, bool-ish) is left exactly as it is — a 0
    is the tagger's real verdict and this is not the place to overturn it.
    A row that carries a deadline is left alone: dated rows render regardless of
    this column, so widening them would buy nothing and change bytes.

    Gate-checked inside (UNDATED_ACTION_MINT_INVARIANT), so every caller is a
    one-line call and the flag has exactly one reader. Fully fail-open: a
    malformed row, or any error, leaves ``item`` untouched and returns False."""
    try:
        if not isinstance(item, dict):
            return False
        if not undated_mint_invariant_enabled():
            return False
        if str(item.get('deadline') or '').strip():
            return False
        pa = item.get('parent_actionable')
        if pa is not None and str(pa).strip() != '':
            return False
        item['parent_actionable'] = 1
        # Transient marker (no column, never persisted). It exists so a future
        # render-side policy can treat "reachable because we stamped it" as a
        # distinct, tighter class from "reachable because the model said so" —
        # the founder's 2026-08-03 direction is that to-dos should be filtered
        # TIGHTER than events, and this flag's job is to make rows filterable,
        # not to make them survive.
        item['_undated_mint_stamped'] = True
        return True
    except Exception:
        return False


def resolve_minted_parent_actionable(deadline, parent_actionable):
    """The DURABLE end of the mint invariant, as a pure function so both
    database backends share one rule and tests can pin it without a DB.

    Returns the parent_actionable value to STORE. When the row is being written
    UNDATED with no decision on the column (None / '' / an unrecognized value),
    returns 1; otherwise returns ``parent_actionable`` unchanged, so an explicit
    0 and every dated row are byte-identical to today.

    Gate-checked inside. Fail-open: any error returns ``parent_actionable``."""
    try:
        if str(deadline or '').strip():
            return parent_actionable
        if parent_actionable is not None and \
                str(parent_actionable).strip() != '':
            return parent_actionable
        if not undated_mint_invariant_enabled():
            return parent_actionable
        return 1
    except Exception:
        return parent_actionable


def _norm(s):
    return re.sub(r'\s+', ' ', (s or '').strip().lower())


def _camp_key(row):
    """Per-camp sender key for a row (event or action), or None. Reuses the
    render-stage camp-sender truth so the camp-fold-vs-To-do split keys on the
    SAME signal the renderer does. Fail-open to None (treat as non-camp)."""
    try:
        from digest_sender import _camp_sender_key
        return _camp_sender_key(row)
    except Exception:
        return None


def _camp_event_anchors(events):
    """Build the camp-anchor sets from the existing events: the set of source
    emails carried by camp-sender events, and the set of (camp_key, date) pairs.
    A dated to-do that matches either is treated as camp-prep and stays promoted
    so it folds under the camp card."""
    srcs = set()
    sender_dates = set()
    for e in events or []:
        if not isinstance(e, dict):
            continue
        key = _camp_key(e)
        if key is None:
            continue
        src = (e.get('gmail_id') or e.get('source_email_id') or '').strip()
        if src:
            srcs.add(src)
        d = (e.get('date') or '')[:10]
        if d:
            sender_dates.add((key, d))
    return srcs, sender_dates


def _todo_is_camp_tied(a, camp_srcs, camp_sender_dates):
    """True when this dated to-do belongs to a camp first-day/prep email already
    represented by a camp EVENT: it shares that email's source id, OR its own
    sender is a camp sender on a date that camp also has an event on."""
    src = (a.get('gmail_id') or a.get('source_email_id') or '').strip()
    if src and src in camp_srcs:
        return True
    key = _camp_key(a)
    if key is not None:
        d = (a.get('deadline') or '')[:10]
        if d and (key, d) in camp_sender_dates:
            return True
    return False


def promote_dated_todos_to_events(parsed_data, user_email=None):
    """For each action_item with a deadline that isn't low-urgency, add an event
    on that date (deduped on title+date against existing events). Returns the
    count promoted. Mutates parsed_data['events'].

    When todo_surface_enabled(user_email) is True, only CAMP-PREP dated to-dos
    (tied to an existing camp event by source email or same-date camp sender) are
    promoted — everything else renders via the To-do surface. Gate OFF: promote
    every dated, non-low-urgency to-do (byte-identical to the pre-flag path)."""
    if not isinstance(parsed_data, dict):
        return 0
    actions = parsed_data.get('action_items') or []
    if not actions:
        return 0
    events = parsed_data.setdefault('events', [])
    seen = {(_norm(e.get('title')), (e.get('date') or '')[:10]) for e in events}

    surface_on = todo_surface_enabled(user_email)
    camp_srcs, camp_sender_dates = (set(), set())
    if surface_on:
        camp_srcs, camp_sender_dates = _camp_event_anchors(events)

    promoted = 0
    for a in actions:
        if not isinstance(a, dict):
            continue
        deadline = (a.get('deadline') or '').strip()
        if not deadline:
            continue                                   # nowhere to place it
        # TODO_SURFACE: a dated to-do shows as a proper "To do" row, so don't
        # mint a fake event for it — UNLESS it's camp-prep tied to a camp event,
        # in which case keep promoting it so the render-time camp fold keeps it
        # under the camp card (not floating in the To-do section).
        if surface_on and not _todo_is_camp_tied(a, camp_srcs, camp_sender_dates):
            continue
        urgency = (a.get('urgency') or '').strip().lower()
        # Surface broadly (founder choice 2026-06-07): a DATED to-do is worth
        # showing unless it's explicitly optional (urgency=low). The
        # completeness/main prompts mark optional items low, so this keeps the
        # truly-skippable ones out while surfacing everything else with a date.
        if urgency == 'low':
            continue
        task = (a.get('task') or '').strip()
        if not task:
            continue
        key = (_norm(task), deadline[:10])
        if key in seen:
            continue                                   # already an event
        seen.add(key)
        events.append({
            'title': task,
            'date': deadline,
            'all_day': True,
            # events carry the kid in 'child' (main.py persists child_name=event['child'])
            'child': a.get('child') or a.get('child_name') or 'Family',
            'gmail_id': a.get('gmail_id', ''),
            'source_subject': a.get('source_subject', ''),
            'source_subject_full': a.get('source_subject_full') or a.get('source_subject', ''),
            'source_sender': a.get('source_sender', ''),
            'thread_id': a.get('thread_id', ''),
            'priority': urgency == 'high',
            # carry verifier-skip provenance; default tag for main-pass to-dos
            '_extracted_via': a.get('_extracted_via') or 'todo_promotion',
            '_promoted_from_todo': True,
        })
        promoted += 1
    return promoted
