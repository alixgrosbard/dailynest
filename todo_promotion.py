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

    Default OFF. ON when the env var TODO_SURFACE is truthy (fleet ramp) OR the
    user is in TODO_SURFACE_FOUNDER_ALLOWLIST. An explicit off-value
    (0/false/no/off) is the kill switch and wins over the allowlist, so a single
    Render env-var flip rolls the whole feature back (founder included). Read at
    call time so a flip takes effect on the next run with no redeploy. Fail-open:
    on any error returns False = today's promotion behavior (the item still
    shows, as an event)."""
    try:
        v = (os.environ.get('TODO_SURFACE') or '').strip().lower()
        if v in ('0', 'false', 'no', 'off'):
            return False
        if v in ('1', 'true', 'yes', 'on'):
            return True
        return (user_email or '').strip().lower() in TODO_SURFACE_FOUNDER_ALLOWLIST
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
