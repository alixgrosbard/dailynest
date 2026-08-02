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
