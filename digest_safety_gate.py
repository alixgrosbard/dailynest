"""Pre-send digest safety gate — graduation of the Digest Spot-Check
deterministic checks from post-send reporter to pre-send gate.

Founder-authorized 2026-06-11 after customers saw broken digests. The
"reporter now, gate later" seam in digest_qa_checks (pure check fns,
severity + can_pre_send) is what this module cashes in.

House rules, enforced by construction:
  - DETERMINISTIC ONLY on the daily path. Strict firewall: nothing on a
    regular send calls Anthropic, ever. The single gunicorn worker can't
    afford it and a flaky AI verdict must never decide whether a parent
    gets her digest. ONE scoped exception (founder directive 2026-08-04):
    a user's actual FIRST digest may additionally get one bounded AI
    quality-review call (check_first_digest_ai_review — flag-gated by
    FIRST_DIGEST_AI_REVIEW_ENABLED default OFF, one call, max_retries=0,
    total fail-open to zero findings, findings clamped to the existing
    MAJOR tier). First digests are rare (new signups only) and the
    founder asked for exactly this extra layer before the first touch.
  - MILLISECONDS. Pure regex/string work over ~100KB of HTML, with a soft
    200ms deadline — if the budget is blown, remaining checks are skipped
    and the digest sends (fail-open).
  - FAIL-OPEN EVERYWHERE. Any exception in any check, or in the gate
    itself, resolves to "send". A held digest is a big deal; a crashed
    gate must cost nothing.
  - CATASTROPHIC is deliberately NARROW (delivery > delivery-perfect).
    Only the render-defect classes that are strictly worse than no digest
    hold: visible raw entities across rows, the unfolded row explosion,
    a Gmail-clipped email, a hero cut mid-word, a render that swallowed
    all content. Everything else sends + alerts.
  - The founder's own + PREVIEW_ALLOWLIST accounts are the TEST BED.
    They are never held — they get send + alert so testing keeps flowing.

Kill switch: DIGEST_SAFETY_GATE_ENABLED, read at CALL time so a Render
env-var flip takes effect on the next digest run, no redeploy. Values
0/false/no/off disable the gate entirely (checks still run for logging).
Default ON when unset.

Greppable logs: every verdict prints a '[safety-gate]' line.
"""

from __future__ import annotations

import hashlib
import hmac
import html as html_mod
import json
import os
import re
import threading
import time

from digest_qa_checks import (   # the graduation seam's shared shape
    FINAL_BYTE_BUDGET,
    GMAIL_CLIP_HTML_BYTES,
    HARD_FIT_CEILING,
    Finding,
    check_camp_coverage,
)

# ---------------------------------------------------------------- thresholds

# What these two tiers actually measure: the RENDERER's own contract, not
# Gmail. MAJOR = the final byte-budget pass didn't land the render under its
# own budget. CATASTROPHIC = tier-5 hard-fit didn't land it under its own
# ceiling either, i.e. the whole never-clip ladder ran out of moves.
#
# Repointed to the shared constants 2026-08-04 (they were hardcoded 102_000 /
# 95_000 here). That repoint measured zero behavioral delta against the
# 95_000/100_000 values then in force (largest of 283 real digests observed
# was 94,518 bytes). 2026-08-06: HARD_FIT_CEILING/FINAL_BYTE_BUDGET moved
# again (100_000/95_000 -> 71_608/61_608 -- the render-side trim ladder was
# still using the OLD, unit-mismatched ceiling and never engaged for digests
# that clip Gmail but stay under 95_000, e.g. a real 86,009-byte digest).
# The "94,518 fits everywhere" claim above no longer holds at these lower
# values -- a render that size now correctly reads as MAJOR/CATASTROPHIC
# through this gate, which is the fix working, not a regression.
CATASTROPHIC_BYTES = HARD_FIT_CEILING
MAJOR_BYTES = FINAL_BYTE_BUDGET

# Same normalized title, same date, same section:
TITLE_EXPLOSION_MIN = 3     # catastrophic (the unfolded-explosion class)
TITLE_REPEAT_MIN = 2        # major

# Structured rows from one source email on one day that didn't fold:
UNFOLDED_SOURCE_MIN = 6     # major

# The render-swallowed check needs at least this many structured items
# before "none of them rendered" is meaningful.
SWALLOWED_MIN_ITEMS = 3

# Soft wall-clock budget for the whole check run.
CHECK_DEADLINE_SECONDS = 0.2

# Stale-hold sweep: one fresh re-render attempt after this age; a hold this
# old that survived its re-run attempt is expired (the digest day has
# passed — tomorrow's run gets a clean slate).
HOLD_RERUN_AFTER_HOURS = 2
HOLD_EXPIRE_AFTER_HOURS = 48
# A rerun attempted within this window may still be finishing (threaded), so the
# STILL-HELD reminder is DEFERRED to the next pass — it must not lose a race with
# its own fix (heather.n.soffer hold 91: reminder 14:02, auto-released 14:06).
HOLD_RERUN_INFLIGHT_MIN = 10
# A hold that releases within this window AFTER its reminder gets one short
# 'Resolved itself' founder follow-up.
HOLD_RESOLVED_FOLLOWUP_MIN = 30

FOUNDER_EMAIL = 'alixgrosbard@gmail.com'


def _exempt_emails() -> frozenset:
    """Accounts that are never held: the founder + the preview test bed.

    radar_preview.PREVIEW_ALLOWLIST is the live definition of "friendly
    test-bed account"; import is guarded so a refactor there can't break
    the gate (worst case the exemption shrinks to the founder, which only
    risks holding a friendly — never a customer send).
    """
    emails = {FOUNDER_EMAIL}
    try:
        from preview_allowlist import PREVIEW_ALLOWLIST
        emails |= set(PREVIEW_ALLOWLIST)
    except Exception:
        pass
    return frozenset(e.lower().strip() for e in emails)


def is_exempt(user_email) -> bool:
    return (user_email or '').lower().strip() in _exempt_emails()


# Wall-of-rows hold (2026-06-15). A same-source over-extraction pile
# (unfolded_source: many rows from ONE email that failed to fold — the
# mark.anfang / jen.k.himmel / jfasbender camp-season incidents) must NEVER
# SEND. Founder directive ("test then expand to all users"): HOLD it for ALL
# non-exempt accounts (held + founder-alerted + releasable), even in the
# loosened win-back window where a MAJOR normally sends. is_exempt
# (founder/preview) still never holds. Kill switch UNFOLDED_SOURCE_HOLD=0
# reverts to send+alert fleet-wide.
#
# BANDAID — REMOVE_WHEN_PARSER_NESTS_CONTEXT. This hold is a backstop for the
# parser shredding one email into many rows, not the cure. When the parser /
# Understand emits one thing with its context nested as details, there are no
# walls to hold and this escalation should be deleted (the kill switch can stay
# as generic insurance). Same removal discipline as the FOLD_PATCH markers in
# digest_sender.py — grep REMOVE_WHEN_PARSER_NESTS_CONTEXT for every band-aid.
_WALL_HOLD_CHECKS = frozenset({'unfolded_source'})

# AI is the reviewer (Betty 2026-08-17): title_explosion + size_warn
# parked her send and emailed the founder. Look-and-fix is supposed to
# fold extras; a parse miss left three copies and the gate held. These
# are not a broken letter — they are a leftover the founder does not
# work. When AI_REVIEW_REPLACES_HOLD is on, SEND (no founder ding).
# A truly broken letter (clipped, truncated hero, empty, unfolded wall)
# still holds. Flag OFF = byte-identical.
_AI_REVIEWER_SEND_THROUGH = frozenset({
    'title_explosion', 'title_repeat', 'size_warn',
})


def _wall_hold_enabled() -> bool:
    """Hold (don't send) a same-source over-extraction wall for every
    non-exempt account. Default ON (founder directive 2026-06-15, after three
    camp-season incidents shipped walls to customers). Kill switch:
    UNFOLDED_SOURCE_HOLD=0/false/no/off reverts to send+alert. Read at call
    time so a Render flip takes effect on the next digest with no redeploy."""
    v = (os.environ.get('UNFOLDED_SOURCE_HOLD') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _alerts_to_trend_enabled() -> bool:
    """Alert redesign (presend-quality system, 2026-06-19): fold the per-incident
    SEND+ALERT founder emails into the daily 'digest health' trend instead of
    paging on every flagged-but-sent digest. Default OFF (keeps the existing
    per-incident emails until the founder turns it on — founder-facing, no
    cohort). The real-time founder PAGE on a real-customer catastrophic HOLD is
    unaffected. Read at call time. PRESEND_ALERTS_TO_TREND=1/true/on."""
    return (os.environ.get('PRESEND_ALERTS_TO_TREND') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def running_commit() -> str:
    """The running build's commit, read the same way /health surfaces it
    (Render injects RENDER_GIT_COMMIT; 'unknown' locally). Stored on a hold
    when its auto-rerun is attempted, so the sweep can re-arm ONE more
    rerun after a new deploy — loop-safe per commit."""
    return (os.environ.get('RENDER_GIT_COMMIT') or 'unknown')[:12]


def gate_enabled() -> bool:
    """Kill switch, read at call time. Default ON when unset."""
    v = (os.environ.get('DIGEST_SAFETY_GATE_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    return True


def strict_mode_enabled() -> bool:
    """STRICT GATE MODE (founder directive 2026-06-12: "pause all the emails
    until we are 100% sure of the quality"). Read at call time; default ON
    when unset. In strict mode ANY finding — MAJOR or CATASTROPHIC — on a
    non-test-bed account HOLDS the digest (same held_digests flow: founder
    alert with signed release link, 2h auto-rerun, deploy re-arm, 48h
    expiry). Test-bed accounts keep send+alert; digests passing ALL checks
    send normally.

    WIN-BACK WINDOW (founder directive 2026-06-13: open rate down 15%,
    "loosen to send-with-flag" so delivery stays high while we re-engage):
    DEFAULT FLIPPED to OFF (catastrophic-only). Minor (MAJOR) flaws now SEND
    with a founder alert instead of being held; only CATASTROPHIC issues are
    held. Set DIGEST_GATE_STRICT=1 (or true/yes/on) to restore full strict
    mode when the win-back window closes."""
    v = (os.environ.get('DIGEST_GATE_STRICT') or '').strip().lower()
    if v in ('1', 'true', 'yes', 'on'):
        return True
    return False


def first_digest_coverage_gate_enabled() -> bool:
    """Kill switch for the first-digest camp/school coverage check (founder
    directive 2026-08-03, after a hand audit caught real attribution bugs
    on two brand-new signups: a wrong-kid theater performance + an
    unattributed camp on andrea.mana2, and beckygorlin under audit the same
    night). Default OFF (ships dark, per this project's convention for
    anything that can change send timing/behavior for a real customer).
    Read at call time so a Render flip takes effect on the next first
    digest, no redeploy. FIRST_DIGEST_COVERAGE_GATE_ENABLED=1/true/yes/on."""
    v = (os.environ.get('FIRST_DIGEST_COVERAGE_GATE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def first_digest_ai_review_enabled() -> bool:
    """Kill switch for the first-digest AI quality review (founder
    directive 2026-08-04: "an extra layer of AI quality check before the
    first Digest goes out - this will set a good foundation"). Runs
    digest_spotcheck.review_first_digest — the nightly reviewer's machinery
    with a first-impression rubric (kid coverage vs profile, sibling/school
    mix-ups, embarrassing first touch) — inside the pre-send gate, ONLY on
    a user's actual first digest (same FIRST_DIGEST_SENTINEL scope as the
    deterministic coverage check; the two flags are fully independent).
    Findings map to the gate's existing MAJOR tier — hold under strict
    mode, send+alert otherwise; never a new tier. Default OFF (ships dark,
    per the convention for anything that can change send behavior for a
    real customer). Read at call time so a Render flip takes effect on the
    next first digest, no redeploy; rollback = unset this one env var.
    FIRST_DIGEST_AI_REVIEW_ENABLED=1/true/yes/on."""
    v = (os.environ.get('FIRST_DIGEST_AI_REVIEW_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def first_digest_ai_autofix_enabled() -> bool:
    """Sub-flag for the first-digest AI review's AUTO-FIX step (founder
    directive 2026-08-04, expanded the same night: "I cannot review every
    single one ... a list of things to look for and fix"). When BOTH this
    and FIRST_DIGEST_AI_REVIEW_ENABLED are on (the runner in main.py gates
    on both; /admin/flags registers this one CHAINED to the review flag),
    the review runs BEFORE the final render (via the sender's documented
    dry-run render) and its allowed dispositions are APPLIED so the
    customer's first digest renders post-fix:
      - hide            -> the recoverable hide (hidden_at +
                           hidden_reason='first_digest_ai_review' — shows in
                           the Hidden footer, un-hidable, never deleted)
      - reattribute     -> child_name set to 'Family', '' (blank), or a
                           SPECIFIC KID only when the model's cited
                           evidence passes every mechanical check in
                           _fd_verify_kid_evidence; any failure downgrades
                           to Family (never-guess, enforced in the prompt,
                           the parser, and the applier).
    Findings whose fix was applied are logged (quality events,
    kind='auto_fixed') instead of flowing to the gate; flag_only /
    unappliable findings still flow as MAJORs. Review on + autofix off =
    findings flow as majors/alerts only, ZERO mutations. Default OFF; read
    at call time; rollback = unset this one env var."""
    v = (os.environ.get('FIRST_DIGEST_AI_AUTOFIX_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def first_digest_brownout_floor_enabled() -> bool:
    """FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED — BROWNOUT = NEVER PASS
    (2026-08-14, after the 2026-08-12 Anthropic spend-cap outage). The
    first-digest AI review FAILS OPEN by design, but its failure was
    indistinguishable from "ran clean, 0 findings", so an outage was
    counted as PASS and embarrassing digests shipped to brand-new
    customers. When ON and the review's usage dict carries call_failed
    OR parse_failed (digest_spotcheck.review_first_digest sets them on
    the fail-open paths — call error, unreadable reply, max_tokens
    truncation; the parse_failed arm added 2026-08-17 after prod hit
    daily unparseable replies with no fallback),
    the deterministic provenance floor (provenance_floor.py, no AI) is
    applied in ENFORCE mode as the fallback quality layer: unproven items
    are hidden RECOVERABLY (reason 'unproven' -> Hidden footer), never
    deleted, and the send is NEVER blocked. Default OFF (ships dark); read
    at call time; rollback = unset this one env var. SUNSET: retire once
    the one-shot digest architecture ships with its own no-AI admission
    contract. FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED=1/true/yes/on."""
    v = (os.environ.get('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED')
         or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def ai_review_all_digests_enabled() -> bool:
    """AI_REVIEW_ALL_DIGESTS_ENABLED — run the pre-render review+autofix
    pass for EVERY digest send, not just the one carrying the first-digest
    sentinel (2026-08-14, same incident: the brownout junk reached
    non-first digests too, and only first digests had the AI review layer).
    The existing flags stay PREREQUISITES: main.py's runner (via
    should_run_pre_render_review) requires FIRST_DIGEST_AI_REVIEW_ENABLED
    AND FIRST_DIGEST_AI_AUTOFIX_ENABLED AND (first-digest sentinel OR this
    flag) — so with this OFF, first-digest behavior is byte-identical to
    before. COST: one model call per digest send
    (digest_spotcheck.review_first_digest, bounded, max_retries=0, total
    fail-open). Default OFF; read at call time; rollback = unset this one
    env var. SUNSET: retire once the one-shot digest architecture ships
    and the pre-send review is part of the single generation pass.
    AI_REVIEW_ALL_DIGESTS_ENABLED=1/true/yes/on."""
    v = (os.environ.get('AI_REVIEW_ALL_DIGESTS_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def ai_review_replaces_hold_enabled() -> bool:
    """AI_REVIEW_REPLACES_HOLD — look AND fix; the founder is not in the
    loop (2026-08-16: "I don't review. Cut holds from the process.").
    When ON: numbered inventory so the helper can hide #7; a calm
    opening over due-today money is stripped and sent; the
    SEND_HOLD_FOR_REVIEW waiting room is skipped (a hold waits 45
    minutes and ships the same letter). Leftover findings are consumed
    quietly — no founder ding. Duplicate-row and slightly-fat
    safety-gate findings (title_explosion / title_repeat / size_warn)
    SEND instead of holding (Betty 2026-08-17). Flag OFF = the old
    waiting room (byte-identical) for 1.0. Digest 2.0 live-path
    accounts get the Betty send-through and skip the waiting room
    even with this flag off — holding Betty for a fat letter was
    the defect. Rollback = unset. Sunset: retire with
    SEND_HOLD_FOR_REVIEW when 2.0 is the only path.
    AI_REVIEW_REPLACES_HOLD=1/true/yes/on."""
    v = (os.environ.get('AI_REVIEW_REPLACES_HOLD') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _user_on_oneshot_live(user_email=None) -> bool:
    """True when this account's morning send is Digest 2.0. Fail-open
    to False so a 2.0 import error never widens a send-through."""
    try:
        from oneshot_digest import user_on_live_path
        return bool(user_on_live_path(user_email or ''))
    except Exception:
        return False


def betty_class_sends_for(user_email=None) -> bool:
    """Duplicate-row / slightly-fat findings SEND instead of holding.
    True when AI_REVIEW_REPLACES_HOLD is on (fleet look-and-fix) OR
    this account is on the 2.0 live path (Betty 2026-08-17 / 2026-08-19)."""
    return (ai_review_replaces_hold_enabled()
            or _user_on_oneshot_live(user_email))


def oneshot_never_holds(user_email=None) -> bool:
    """Digest 2.0: fix what we can and SEND. Never park for a founder
    tap. Quality OS SOP: 2.0 never waits. 1.0 still holds a truly
    broken letter."""
    return _user_on_oneshot_live(user_email)


def skip_manual_review_park(user_email=None) -> bool:
    """Cut the SEND_HOLD_FOR_REVIEW waiting room for this send."""
    return (ai_review_replaces_hold_enabled()
            or _user_on_oneshot_live(user_email))


def presend_review_model():
    """Model for the pre-send digest AI review (both the pre-render
    review+autofix pass and the gate's own first-digest call). Env
    PRESEND_REVIEW_MODEL overrides; default is digest_spotcheck's
    REVIEW_MODEL (claude-sonnet-4-6). Founder 2026-08-16: "reviewed with
    the same intelligence as we use here" — set PRESEND_REVIEW_MODEL to
    claude-opus-4-7 (the Chief of Staff model) in Render to upgrade the
    reviewer without touching the nightly QA reviewer, which keeps using
    REVIEW_MODEL directly. Opus-class models are safe here:
    digest_spotcheck.review_first_digest already routes temperature
    through _model_accepts_temperature. A typo'd model id fails the call
    -> call_failed -> no reviewed marker. The waiting room is already
    cut while this flag is on, so the digest still sends. Read at call
    time."""
    v = (os.environ.get('PRESEND_REVIEW_MODEL') or '').strip()
    if v:
        return v
    from digest_spotcheck import REVIEW_MODEL
    return REVIEW_MODEL


def should_run_pre_render_review(trigger_source) -> bool:
    """The main.py pre-render review+autofix predicate, in one place so the
    gating logic is testable: the send is a FIRST digest (trigger_source ==
    FIRST_DIGEST_SENTINEL) OR AI_REVIEW_ALL_DIGESTS_ENABLED is on, AND both
    FIRST_DIGEST_AI_REVIEW_ENABLED and FIRST_DIGEST_AI_AUTOFIX_ENABLED are
    on. All three flags read at call time."""
    return ((trigger_source == FIRST_DIGEST_SENTINEL
             or ai_review_all_digests_enabled())
            and first_digest_ai_review_enabled()
            and first_digest_ai_autofix_enabled())


def _apply_brownout_floor(db, user_id, user_email, parsed_data):
    """BROWNOUT fallback: the AI review could not run (call_failed) and
    FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED is on — enforce the deterministic
    provenance floor instead. Only ever HIDES RECOVERABLY
    (provenance_floor.apply_floor: mark_event_hidden/mark_action_hidden,
    reason 'unproven'; missing id / False / exception = KEEP) and never
    blocks the send. Fully fail-open; never raises."""
    try:
        if not isinstance(parsed_data, dict):
            return
        import provenance_floor as _pf
        n = _pf.apply_floor(db, user_id, user_email, parsed_data,
                            enforce=True, reason='unproven')
        print(f'[first-digest-review] BROWNOUT: AI unavailable, '
              f'deterministic floor enforced ({n} hidden) for '
              f'{user_email or user_id}')
    except Exception as e:
        print(f'[first-digest-review] brownout floor failed open: {e}')


def first_digest_on_schedule_enabled() -> bool:
    """FIRST_DIGEST_ON_SCHEDULE_ENABLED — the first-touch redesign (founder
    directive 2026-08-04, after a new customer's first-ever email was a thin
    "Your day's clear" digest sent by a watchdog retry race). When ON:
    - _fire_first_digest_async (web_server.py) runs ONLY the signup backfill (May 1, 120-day floor)
      (one initial_scan job, its own identity) — no instant digest send, no
      per-source digest_jobs row that a watchdog retry could orphan.
    - The first REAL digest is the next regularly scheduled one, gated in
      main.run_digest_for_household on backfill completion ('running' only —
      a FAILED backfill never holds a send).
    - scheduler.py's catch-up delivered-check stops counting non-sending jobs
      (initial_scan, gate-skips) as delivered, so the post-backfill catch-up
      actually fires.
    - The signup confirmation email names when the first briefing arrives
      instead of promising "within the hour".
    Default OFF = byte-identical instant-send flow. Read at call time so a
    Render flip needs no redeploy; rollback = unset this one env var.
    This helper is the single definition — every consumer (web_server, main,
    scheduler, missed_digest_watchdog, email_service) lazy-imports it."""
    v = (os.environ.get('FIRST_DIGEST_ON_SCHEDULE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# Sentinel main.run_digest_for_user threads into the pre-send gate (via the
# sender's _first_digest_gate_trigger_source attribute) when THIS SEND is the
# user's first: no prior digest_history row exists (one indexed EXISTS query).
# Replaced the FIRST_DIGEST_TRIGGER_SOURCES frozenset (2026-08-04): under the
# first-digest-on-schedule flow the first real send arrives as scheduled/
# catch_up, so a trigger-source proxy would silently never fire; the true
# predicate covers both worlds with one definition. The old five-source list
# survives only as database.py's SLOW_TRIGGERS mirror (stale-job thresholds).
# Known accepted wrinkle: a quiet start writes no digest_history, so the
# digest after a quiet start gets one extra coverage check — safe direction.
FIRST_DIGEST_SENTINEL = 'first_digest'


def check_first_digest_camp_coverage(db, user_id, parsed_data, children=None):
    """MAJOR: on a user's FIRST digest ONLY, a kid who HAS a camp/school on
    file but shows ZERO matching ingested content this run.

    ``children``: optionally the already-fetched children rows, so
    evaluate_and_act's first-digest branch reads the DB once for both this
    check and the AI review. None (every older caller) = fetch here.

    Graduates digest_qa_checks.check_camp_coverage — the check itself is not
    reinvented here, only wired into the pre-send gate for the one scenario
    this directive is scoped to. check_camp_coverage already:
      - filters ingested items down to camp-candidate events internally, so
        an unrelated event can't falsely "cover" a real gap;
      - matches on token overlap, so word-order variants match ("Camp
        Ramapo" vs "Ramapo Country Day Camp");
      - skips any kid with NO camp/school on file entirely (nothing to
        check coverage against) — count_kids_without_camp is the separate,
        non-blocking signal for that case, and is not used here.

    GATING bias is the opposite of the check's own ("when unsure, flag
    missing"): fail OPEN. Any error reading children, calling
    check_camp_coverage, or reading parsed_data returns [] so a bug in this
    new check can never cost a real customer her first digest.
    """
    try:
        if children is None:
            children = db.get_user_children(user_id) or []
        if not children:
            return []
        pd = parsed_data or {}
        events = list(pd.get('events') or []) + list(pd.get('action_items') or [])
        raw = check_camp_coverage(children, events)
        findings = []
        for f in raw:
            if f.check_id not in ('camp_coverage_missing', 'camp_extraction_gap'):
                continue
            findings.append(Finding(
                check_id='first_digest_' + f.check_id, layer='pre_send',
                severity='major', message=f.message, can_pre_send=True))
        return findings
    except Exception as e:
        print(f'[safety-gate] first-digest coverage check failed open: {e}')
        return []


def _build_first_digest_review_client():
    """Anthropic client for the first-digest AI review, or None (no key /
    no SDK importable — the check then resolves to zero findings and the
    send proceeds). max_retries=0: the gate gets exactly ONE model call per
    first digest, never in-line retries; the timeout bounds how long a hung
    API can delay one first send (and only a first send — regular sends
    never reach this). Tests monkeypatch this builder to inject a fake."""
    # VENDOR FAILOVER (2026-08-30). Was a direct anthropic.Anthropic on
    # ANTHROPIC_API_KEY, which went dead with the disabled org and took
    # the first-digest review with it. Gate on the ACTIVE vendor's key
    # and let llm_client pick the client; OFF = byte-identical.
    import llm_client
    if not llm_client.active_vendor_key_present():
        return None
    return llm_client.make_client(timeout=60.0, max_retries=0)


# In-process hand-off between the PRE-RENDER review+autofix pass (main.py,
# run_first_digest_review_with_autofix — only when BOTH AI flags are on) and
# the gate's first-digest branch. The pre-render pass makes THE one model
# call, applies fixes, and stashes its LEFTOVER findings here; the gate then
# consumes the stash instead of making a second call. Single gunicorn
# worker + single process, so a module dict is sufficient; TTL guards a
# crashed run's stale entry. An ABSENT stash means no pre-render pass ran
# (autofix off, or it failed before stashing) — the gate then makes its own
# single call, keeping the hard cap at <=2 calls even in the crash case.
_FIRST_DIGEST_AI_STASH = {}
_FIRST_DIGEST_AI_STASH_LOCK = threading.Lock()
_FIRST_DIGEST_AI_STASH_TTL_SECONDS = 3600.0


def stash_first_digest_ai_findings(user_id, findings):
    """Record the pre-render pass's leftover findings (possibly []) for
    this user's imminent gate evaluation. Never raises. Returns True when
    the stash landed. The reviewed marker still requires it (telemetry);
    the waiting room is already cut while AI_REVIEW_REPLACES_HOLD is on."""
    try:
        with _FIRST_DIGEST_AI_STASH_LOCK:
            _FIRST_DIGEST_AI_STASH[user_id] = (time.time(),
                                               list(findings or []))
        return True
    except Exception as e:
        print(f'[first-digest-ai] stash failed (non-fatal): {e}')
        return False


def consume_first_digest_ai_findings(user_id):
    """Pop this user's stashed findings. Returns the list ([] counts — it
    means the pre-render pass ran and found/fixed everything) or None when
    no fresh stash exists (the gate should make its own call)."""
    try:
        with _FIRST_DIGEST_AI_STASH_LOCK:
            entry = _FIRST_DIGEST_AI_STASH.pop(user_id, None)
        if not entry:
            return None
        ts, findings = entry
        if time.time() - ts > _FIRST_DIGEST_AI_STASH_TTL_SECONDS:
            return None
        return findings
    except Exception:
        return None


def check_first_digest_ai_review(db, user_id, digest_text, children,
                                 user_email='', parsed_data=None):
    """MAJOR: AI first-impression review of a user's FIRST digest ONLY
    (founder directive 2026-08-04). Delegates the model work to
    digest_spotcheck.review_first_digest (the nightly reviewer's machinery,
    the Morgan-anchored first-impression rubric); findings come back
    gate-ready — severity 'major', check_id 'first_digest_ai_review' (the
    'first_digest_' namespace, so a hold rides the existing new-signup
    alert wording).

    When the pre-render review+autofix pass already ran (both AI flags on,
    see run_first_digest_review_with_autofix), its stashed LEFTOVER
    findings are consumed here and NO second model call is made. Verdict
    dispositions are ignored in this path — the gate never mutates
    anything; auto-fixing happens only in the pre-render pass.

    TOTAL fail-open, by construction: no digest text, no API key, SDK
    import failure, timeout, malformed JSON, any exception — every path
    resolves to [] and a logged line, never a blocked send. At most one
    model call from here (client is built with max_retries=0). Usage is
    recorded to claude_calls (caller='first_digest_ai_review'), fail-soft.

    Belt-and-braces: severities are re-clamped to 'major' here even though
    review_first_digest already emits only 'major' — an AI opinion alone
    must never be able to escalate to 'catastrophic'."""
    try:
        pre = consume_first_digest_ai_findings(user_id)
        if pre is not None:
            # Leftovers from look-and-fix. With AI_REVIEW_REPLACES_HOLD
            # on, leftovers are consumed quietly — nobody works a
            # leftover hold. Flag OFF = all leftovers still flow as
            # majors (byte-identical).
            if ai_review_replaces_hold_enabled():
                findings = []
                print(f'[safety-gate] first-digest AI review: consumed '
                      f'{len(pre or [])} leftover(s) for '
                      f'{user_email or user_id} — sending (nobody works '
                      'a leftover hold; no second model call)')
            else:
                findings = pre
                print(f'[safety-gate] first-digest AI review: consuming '
                      f'{len(findings)} pre-computed finding(s) for '
                      f'{user_email or user_id} (no second model call)')
        else:
            text = (digest_text or '').strip()
            if not text:
                print('[safety-gate] first-digest AI review skipped: '
                      'no digest text')
                return []
            client = _build_first_digest_review_client()
            if client is None:
                print('[safety-gate] first-digest AI review skipped: '
                      'no API key / client')
                return []
            from datetime import datetime as _fd_dt
            from digest_spotcheck import review_first_digest
            try:
                today_iso = _fd_dt.now().strftime('%Y-%m-%d')
            except Exception:
                today_iso = None
            _review_model = presend_review_model()
            findings, _verdicts, usage = review_first_digest(
                client, text, children, parsed_data=parsed_data,
                user=user_email, model=_review_model, today=today_iso)
            try:
                if db is not None and (usage.get('input_tokens')
                                       or usage.get('output_tokens')):
                    db.record_claude_call(
                        'first_digest_ai_review', _review_model,
                        usage.get('input_tokens', 0),
                        usage.get('output_tokens', 0), user_id=user_id)
            except Exception:
                pass
            # BROWNOUT = NEVER PASS (2026-08-14). call_failed means the
            # review COULD NOT RUN (spend cap, network, SDK) — not "ran
            # clean". With the flag on, enforce the deterministic floor:
            # recoverable hides only (the render for THIS send already
            # happened, so the value here is the persisted hide — the item
            # lands in the Hidden footer and never recurs), never a held
            # send. Flag OFF = the old fail-open, byte-identical.
            # parse_failed added 2026-08-17: an unreadable or truncated
            # reply is the same outage shape — the model's verdict never
            # reached us — and prod was hitting it daily with NO fallback
            # while only call_failed engaged the floor.
            if ((usage.get('call_failed') or usage.get('parse_failed'))
                    and first_digest_brownout_floor_enabled()):
                _apply_brownout_floor(db, user_id, user_email, parsed_data)
        out = []
        for f in (findings or []):
            if f.severity != 'major':
                f = Finding(check_id=f.check_id, layer=f.layer,
                            severity='major', message=f.message,
                            user=f.user, bucket=f.bucket,
                            can_pre_send=f.can_pre_send)
            out.append(f)
        if out:
            print(f'[safety-gate] first-digest AI review flagged '
                  f'{len(out)} finding(s) for {user_email or user_id}')
        return out
    except Exception as e:
        print(f'[safety-gate] first-digest AI review failed open: {e}')
        return []


def check_presend_ai_review_leftovers(user_id, user_email='',
                                      leftovers=None):
    """MAJOR: leftover (unfixable) findings from the pre-render AI review
    of a NON-first digest (AI_REVIEW_REPLACES_HOLD, 2026-08-16). CONSUME-
    ONLY — never makes a model call: with AI_REVIEW_ALL_DIGESTS_ENABLED
    the pre-render pass already made THE one call and stashed what it
    could not auto-fix; before this, those findings expired silently in
    the stash on every non-first send (the gate branch only consumed them
    under FIRST_DIGEST_SENTINEL). A regular send with no stash simply has
    no AI findings — the send proceeds on the deterministic checks alone.

    leftovers: THIS run's findings carried on the sender object
    (_presend_ai_leftovers, threaded through evaluate_and_act) — preferred
    over the module stash, which is keyed by user_id only and so could
    cross wires between two same-user runs racing (Claude review of PR 39,
    finding 4). When the kwarg is provided the stash entry is still popped
    (best-effort) so a stale copy cannot alert a second time later; when
    it is None (direct evaluate_and_act callers) the stash is the source.

    leftover findings are consumed quietly (nobody works a leftover
    hold). Fail-open: any error resolves to [] and a logged line, never
    a blocked send."""
    try:
        if leftovers is not None:
            consume_first_digest_ai_findings(user_id)   # drop the stale copy
            pre = list(leftovers)
        else:
            pre = consume_first_digest_ai_findings(user_id)
        if pre is None:
            return []
        n = len(pre or [])
        print(f'[safety-gate] pre-send AI review: consumed {n} leftover(s) '
              f'for {user_email or user_id} — sending (nobody works a '
              'leftover hold)')
        return []
    except Exception as e:
        print(f'[safety-gate] pre-send AI leftovers failed open: {e}')
        return []


# ---------------------------------------------- first-digest AI auto-fix

# The recoverable-hide reason. Shows in the digest's Hidden footer (the
# get_hidden_items_for_user_since surface excludes only 'marketing_sender'),
# so an AI hide is visible and un-hidable — never a silent delete.
FIRST_DIGEST_HIDE_REASON = 'first_digest_ai_review'

_FD_FIX_ACTIONS = ('hide', 'reattribute')
_FD_REATTRIBUTE_TO = ('Family', '')


def _fd_norm_title(s):
    return ' '.join(re.sub(r'[^a-z0-9 ]+', ' ', (s or '').lower()).split())


def _fd_find_item(parsed_data, kind, title, date=None, kid=None):
    """Locate ONE in-memory digest item by kind + normalized title. Returns
    (list, index, persisted_id) or (None, None, None) on no match OR ON
    AMBIGUITY. The persisted id is the pending_events.event_id /
    action_items.item_id main.py wrote back into parsed_data — without one
    there is no recoverable row to act on, so the caller downgrades to
    flag_only.

    AMBIGUITY IS A FAIL, NOT A FIRST-MATCH-WINS (dn-redteam, 2026-08-05): a
    recurring activity ("Piano Recital") can legitimately appear twice —
    once today, correctly attributed, once weeks out in `coming_up`,
    genuinely ambiguous. The original title-only match returned the FIRST
    hit across pools, so a fix proposed for the ambiguous one could land
    on and corrupt the correct one instead, while the actually-wrong item
    stayed untouched — worse than doing nothing. Now: collect every
    candidate at a match tier (exact title, then containment); if more
    than one, narrow using `date`/`kid` (the verdict's own cited date and
    the item's kid label at proposal time, both already in the model's
    inventory) ONLY if that narrows to exactly one; otherwise return no
    match at all — the caller's flag_only leftover path is the safe
    degrade, never a guess between two real rows."""
    pd = parsed_data or {}
    if kind == 'event':
        pools = (('events', 'title', 'event_id', 'date'),
                 ('coming_up', 'title', 'event_id', 'date'))
    else:
        pools = (('action_items', 'task', '_action_id', 'deadline'),
                 ('items_to_bring', 'item', '_action_id', 'date_needed'))
    want = _fd_norm_title(title)
    if len(want) < 4:
        return None, None, None
    want_date = _fd_norm_title(date) if date else ''
    want_kid = (kid or '').strip().lower()
    for exact in (True, False):
        candidates = []   # (list, index, persisted_id, item_dict)
        for key, field, idfield, datefield in pools:
            for i, it in enumerate(pd.get(key) or []):
                if not isinstance(it, dict):
                    continue
                have = _fd_norm_title(it.get(field))
                if not have:
                    continue
                hit = (have == want) if exact else (want in have
                                                   or have in want)
                if hit:
                    candidates.append((pd.get(key), i, (it.get(idfield) or ''),
                                      it, datefield))
        if not candidates:
            continue
        if len(candidates) == 1:
            lst, idx, pid, _it, _df = candidates[0]
            return lst, idx, pid
        # Ambiguous at this tier: narrow by date, then by kid label.
        # coming_up rows carry their date as 'start_time', not 'date'
        # (dn-redteam, 2026-08-05 — same schema fact digest_sender.py's own
        # `it.get('date') or it.get('start_time')` fallback exists for),
        # so the lookup checks both rather than only the pool's nominal
        # datefield.
        narrowed = candidates
        if want_date:
            by_date = [c for c in narrowed
                      if _fd_norm_title(
                          c[3].get(c[4]) or c[3].get('start_time'))
                      == want_date]
            if by_date:
                narrowed = by_date
        if len(narrowed) > 1 and want_kid:
            by_kid = [c for c in narrowed
                     if (c[3].get('child') or '').strip().lower() == want_kid]
            if by_kid:
                narrowed = by_kid
        if len(narrowed) == 1:
            lst, idx, pid, _it, _df = narrowed[0]
            return lst, idx, pid
        return None, None, None   # still ambiguous -> fail safe, no guess
    return None, None, None


def _fd_row_title(it, kind):
    """Title/task/item text used to group twins for the last-copy guard."""
    if not isinstance(it, dict):
        return ''
    if kind == 'action':
        return (it.get('task') or it.get('item') or it.get('title') or '')
    return (it.get('title') or it.get('task') or '')


_FD_SCHOOL_INITIAL_STOP = frozenset({
    'of', 'the', 'and', 'at', 'for', 'in', 'a', 'an', 'de', 'la',
})


def _fd_school_initials(school):
    """Gray Middle School -> GMS. Empty when there aren't two real words."""
    words = re.findall(r'[A-Za-z]+', school or '')
    parts = [w[0] for w in words if w.lower() not in _FD_SCHOOL_INITIAL_STOP]
    if len(parts) < 2:
        return ''
    return ''.join(parts).upper()


def _fd_school_logistics_class(item, children, kind='action'):
    """Keep-class for a first-digest school form, or None.

    Returns (key, dedupe). dedupe True means keep the first copy of this
    class and allow later hides (sports physical / attendance). dedupe
    False means skip every hide (measles, first day of art, a form that
    names a school on file). Marketing never matches."""
    title = _fd_row_title(item, kind)
    text = (title or '').lower()
    if not text.strip():
        return None
    if 'sports physical' in text or re.search(r'\bphysical to\b', text):
        return ('sports_physical', True)
    if 'attendance policy' in text:
        return ('attendance_policy', True)
    if 'permission slip' in text:
        return ('permission_slip', True)
    if 'measles' in text or 'exposure alert' in text:
        return ('measles', False)
    if (re.search(r'\bfirst day of\b', text)
            and re.search(r'\b(art|school|camp|class|pre-?k|kindergarten)\b',
                          text)):
        return ('first_day', False)
    for c in children or []:
        try:
            school = ((c or {}).get('school') or '').strip()
        except Exception:
            continue
        if len(school) >= 3 and school.lower() in text:
            return ('school_named', False)
        initials = _fd_school_initials(school)
        if len(initials) >= 2 and re.search(
                r'\b' + re.escape(initials) + r'\b', title or '', re.I):
            return ('school_named', False)
    return None


def _fd_find_by_line(parsed_data, line):
    """Locate the in-memory item stamped `_fd_line=N` during the
    numbered inventory. Returns (list, index, persisted_id, kind) or
    (None, None, None, None). One line, one row — this is how hide
    can take out one of two same-title twins. Does not guess."""
    try:
        want = int(line)
    except (TypeError, ValueError):
        return None, None, None, None
    if want < 1:
        return None, None, None, None
    pd = parsed_data or {}
    pools = (
        ('events', 'event_id', 'event'),
        ('coming_up', 'event_id', 'event'),
        ('action_items', '_action_id', 'action'),
        ('items_to_bring', '_action_id', 'action'),
    )
    try:
        for key, idfield, kind in pools:
            lst = pd.get(key) or []
            for i, it in enumerate(lst):
                if isinstance(it, dict) and it.get('_fd_line') == want:
                    return lst, i, (it.get(idfield) or ''), kind
    except Exception:
        return None, None, None, None
    return None, None, None, None


_CALM_LEDE_RE = re.compile(
    r"quiet one|lighter day|nothing pressing|enjoy the downtime|"
    r"day'?s clear|nothing else pressing|\brelax\b|"
    r"enjoy (the )?(rest|weekend|downtime|quiet)|"
    r"no major items|"
    r"no school emails found|"
    r"no action items or events found",
    re.I)
_MONEY_ITEM_RE = re.compile(
    r'\$\s*\d|cancellation fee|\bno refunds\b|balance due|'
    r'\bfee \$\d|\bdeadline\b',
    re.I)


_LEDE_HOLD_HINT_RE = re.compile(
    r'\b(opening|lede|downtime|relax|quiet one|nothing pressing)\b',
    re.I)


def _finding_is_lede_hold(f):
    """True when a leftover finding is the calm-opening case — a
    sentence we can strip, not a serious hold."""
    msg = getattr(f, 'message', None) or ''
    return bool(_CALM_LEDE_RE.search(msg) or _LEDE_HOLD_HINT_RE.search(msg))


def _mark_leftover(f, *, park, action=None):
    """Stamp a leftover finding so the gate can tell hide-miss from hold.
    Finding is a frozen dataclass — use object.__setattr__."""
    try:
        object.__setattr__(f, '_park_for_review', bool(park))
    except Exception:
        pass
    if action is not None:
        try:
            object.__setattr__(f, 'action', action)
        except Exception:
            pass
    return f


def _leftover_parks_for_review(f):
    """True when a leftover still needs a human: a real hold (wrong
    family / systemic) or a failed calm-lede strip. Hide/flag_only
    leftovers send — look-and-fix already ran; parking them just
    emails the founder."""
    if f is None:
        return False
    try:
        if bool(getattr(f, '_park_for_review', False)):
            return True
        action = (getattr(f, 'action', None) or '').strip().lower()
        if action == 'hold' and not _finding_is_lede_hold(f):
            return True
        msg = getattr(f, 'message', None) or ''
        if 'could not be removed' in msg.lower():
            return True
        return False
    except Exception:
        return False


def strip_calm_lede(parsed_data, force=False):
    """Take calm sentences out of parsed_data['summary'] so the real
    render does not say "enjoy the downtime" over a due-today money
    row. Returns True when the remaining summary does not claim quiet
    (empty is fine — the v2 fallback writes a factual line). Flag-
    gated unless force=True (2.0 janitor). Never raises. The Betty
    fix: strip and send, do not park."""
    if not force and not ai_review_replaces_hold_enabled():
        return False
    try:
        if not isinstance(parsed_data, dict):
            return False
        raw = parsed_data.get('summary')
        if not isinstance(raw, str):
            return False
        raw = raw.strip()
        if not raw or not _CALM_LEDE_RE.search(raw):
            return True
        from description_hygiene import split_sentences
        kept = [p for p in split_sentences(raw)
                if not _CALM_LEDE_RE.search(p)]
        new = ' '.join(kept).strip()
        parsed_data['summary'] = new
        return not bool(_CALM_LEDE_RE.search(new))
    except Exception as e:
        print(f'[first-digest-ai] lede strip failed open: {e}')
        return False


def lede_contradicts_urgent(digest_text, parsed_data, today=None, force=False):
    """True when the opening says the day is quiet AND a remaining
    row exists. Money or due today/tomorrow still short-circuit, and
    any leftover Coming Up / event / action row is enough (Cavanaugh
    2026-08-25: canned "Enjoy the quiet" over tonight's open house).
    Flag-gated (AI_REVIEW_REPLACES_HOLD) unless force=True (2.0
    janitor). Never raises. Caller strips; a failed strip still sends."""
    if not force and not ai_review_replaces_hold_enabled():
        return False
    try:
        opening = ((digest_text or '')[:1000]
                   + ' '
                   + str((parsed_data or {}).get('summary') or ''))
        if not _CALM_LEDE_RE.search(opening):
            return False
        today_s = (today or '')[:10]
        soon = {today_s} if len(today_s) == 10 else set()
        if len(today_s) == 10:
            try:
                from datetime import datetime as _dt, timedelta as _td
                d0 = _dt.strptime(today_s, '%Y-%m-%d').date()
                soon.add((d0 + _td(days=1)).isoformat())
            except Exception:
                pass
        pd = parsed_data or {}
        has_rows = False
        for key in ('events', 'coming_up', 'action_items', 'items_to_bring'):
            for it in (pd.get(key) or []):
                if not isinstance(it, dict):
                    continue
                has_rows = True
                blob = ' '.join(str(it.get(k) or '') for k in (
                    'title', 'task', 'item', 'description'))
                money = bool(_MONEY_ITEM_RE.search(blob))
                due = False
                for k in ('date', 'deadline', 'start_time', 'date_needed'):
                    day = str(it.get(k) or '')[:10]
                    if day in soon:
                        due = True
                        break
                if money or due:
                    return True
        # A calm canned opener over any remaining row is still a lie
        # (Cavanaugh 2026-08-25: "Enjoy the quiet" over tonight in Coming Up).
        return has_rows
    except Exception:
        return False


_FD_GENERIC_SCHOOL_WORDS = {
    'school', 'schools', 'academy', 'elementary', 'middle', 'primary',
    'intermediate', 'junior', 'senior', 'high', 'prep', 'preparatory',
    'day', 'county', 'city', 'isd', 'district', 'community', 'public',
    'charter', 'the', 'of', 'and', 'for', 'center', 'centre',
}


def _fd_verify_kid_evidence(item, children, evidence, to):
    """Mechanically verify a specific-kid reattribution proposal. Returns
    the kid's CANONICAL roster name when ALL THREE checks pass, else None:

      (a) the cited evidence string literally appears (case-insensitive)
          in the matched item's own text — title/task/item, description,
          source_subject(_full), source_sender. The model can only cite
          what is actually there.
      (b) the evidence maps to exactly ONE kid on the roster: it matches a
          kid's school field on a DISTINCTIVE (non-generic) shared word —
          "Johnson Elementary" matches a school on file as "Johnson
          Elementary School" because both share "johnson", not because
          they share the generic word "elementary" — or a kid's own
          name/nickname (exact, case-insensitive). Two siblings at the same
          school = ambiguous = fail. Nobody = fail.
      (c) that one kid IS the kid the model proposed ('to' matches the
          mapped kid's name or a nickname, case-insensitive) — evidence
          for kid A can never relabel to kid B.

    Anchor case (founder, 2026-08-04): "Load cash into MySchoolBucks lunch
    account for Johnson Elementary" labelled Harrison; Cash is the only
    Johnson Elementary kid on file -> evidence 'Johnson Elementary'
    verifies (shared distinctive word "johnson") and the item moves to
    Cash. Note the kid named 'Cash' vs the word 'cash' in the title: check
    (b) matches the SCHOOL, not the word, and check (c) only compares 'to'
    against the roster — a name that is also an English word can't be
    inferred from the title alone.

    WORD-BOUNDARY, NOT SUBSTRING (dn-principal review, 2026-08-05): the
    original check did raw `in` containment on the whole normalized
    string, so a generic word shared by many schools ("elementary" alone
    verifying against ANY elementary school) or an accidental character
    substring ("art" inside "Martin") could pass with zero real evidence.
    Both are reproduced in tests/test_first_digest_ai_review.py. Fixed by
    requiring the evidence and the school name to share at least one
    token that is NOT in _FD_GENERIC_SCHOOL_WORDS — "johnson" is
    distinctive, "elementary"/"school"/"middle" are not, and "art" is
    simply not a token of "martin" once matching is word-level. A
    residual, accepted risk: a spoofed sender domain engineered to embed
    a genuinely distinctive word (e.g. a real school's own name) could
    still pass check (a); that is a much narrower attack than the generic-
    word gap this closes and is not addressed here.

    Never raises; any error returns None (caller downgrades to Family)."""
    try:
        ev = (evidence or '').strip()
        want = (to or '').strip()
        if not ev or not want:
            return None
        # (a) evidence literally present in the item/source text.
        hay = ' '.join(str((item or {}).get(k) or '') for k in (
            'title', 'task', 'item', 'description', 'source_subject',
            'source_subject_full', 'source_sender'))
        if ev.lower() not in hay.lower():
            return None
        # (b) evidence -> exactly one roster kid, on a DISTINCTIVE shared word.
        ev_norm = _fd_norm_title(ev)
        if not ev_norm:
            return None
        ev_tokens = set(ev_norm.split())
        matched = []
        for c in (children or []):
            if not isinstance(c, dict):
                continue
            name = (c.get('name') or '').strip()
            if not name:
                continue
            school_norm = _fd_norm_title(c.get('school'))
            school_tokens = set(school_norm.split()) if school_norm else set()
            nicknames = [str(n).strip().lower()
                         for n in (c.get('nicknames') or [])
                         if str(n or '').strip()]
            distinctive_overlap = (
                (ev_tokens & school_tokens) - _FD_GENERIC_SCHOOL_WORDS)
            school_hit = bool(school_tokens) and bool(distinctive_overlap)
            name_hit = (ev.strip().lower() == name.lower()
                        or ev.strip().lower() in nicknames)
            if school_hit or name_hit:
                matched.append(c)
        if len(matched) != 1:
            return None
        # (c) the mapped kid is the proposed kid.
        kid = matched[0]
        kid_name = (kid.get('name') or '').strip()
        kid_nicks = [str(n).strip().lower()
                     for n in (kid.get('nicknames') or [])
                     if str(n or '').strip()]
        if (want.lower() == kid_name.lower()
                or want.lower() in kid_nicks):
            return kid_name
        return None
    except Exception as e:
        print(f'[first-digest-ai] evidence verification failed open: {e}')
        return None


def _fd_relabel_twin_copies(db, user_id, parsed_data, kind, src_item, src_pid,
                            to):
    """Propagate a verified reattribution to every OTHER in-memory copy of
    the same claim: same normalized title AND same current kid label as the
    matched row (a same-titled row with a DIFFERENT kid is a different claim
    and is never touched). Also updates each copy's own persisted row when it
    carries an id, so the DB agrees with the letter. Never raises."""
    try:
        want_title = _fd_norm_title(_fd_row_title(src_item, kind))
        if not want_title:
            return 0
        want_kid = ((src_item or {}).get('child')
                    or (src_item or {}).get('child_name') or '').strip().lower()
        if kind == 'event':
            pools = (('events', 'event_id', 'pending_events', 'event_id'),
                     ('coming_up', 'event_id', 'pending_events', 'event_id'))
        else:
            pools = (('action_items', '_action_id', 'action_items', 'item_id'),
                     ('items_to_bring', '_action_id', 'action_items',
                      'item_id'))
        changed = 0
        for key, idfield, table, idcol in pools:
            for it in ((parsed_data or {}).get(key) or []):
                if not isinstance(it, dict) or it is src_item:
                    continue
                if _fd_norm_title(_fd_row_title(it, kind)) != want_title:
                    continue
                have_kid = (it.get('child') or it.get('child_name')
                            or '').strip().lower()
                if have_kid != want_kid:
                    continue
                it['child'] = to
                if 'child_name' in it:
                    it['child_name'] = to
                twin_pid = (it.get(idfield) or '').strip() if isinstance(
                    it.get(idfield), str) else (it.get(idfield) or '')
                if twin_pid and twin_pid != src_pid:
                    try:
                        with db._connection() as conn:
                            conn.execute(
                                f'UPDATE {table} SET child_name = ? '
                                f'WHERE {idcol} = ? AND user_id = ?',
                                (to, twin_pid, user_id))
                            conn.commit()
                    except Exception as _tw_e:
                        print(f'[first-digest-ai] twin DB relabel failed '
                              f'(non-fatal): {_tw_e}')
                changed += 1
        if changed:
            print(f'[first-digest-ai] relabel propagated to {changed} '
                  f'same-title twin copy(ies) of {want_title[:40]!r}')
        return changed
    except Exception as e:
        print(f'[first-digest-ai] twin relabel skipped (non-fatal): {e}')
        return 0


def apply_first_digest_fixes(db, user_id, findings, verdicts, parsed_data,
                             children=None, user_email=''):
    """Apply the ALLOWED dispositions from a first-digest review to the
    persisted rows AND the in-memory parsed_data mirror (so the real render
    that follows is post-fix). Returns (applied_records, leftover_findings).

    Allowed, all recoverable:
      hide          -> mark_event_hidden / mark_action_hidden with
                       reason FIRST_DIGEST_HIDE_REASON (Hidden-footer
                       surface, un-hidable) + drop from parsed_data.
                       Last-copy guard: a second hide of the same
                       normalized title in this run is refused and
                       logged, never leftover — the event must not
                       disappear.
      reattribute   -> child_name via the same UPDATE the customer
                       edit-item path uses, + parsed_data mirror. Targets:
                       'Family', '' (blank), or a SPECIFIC KID — the last
                       only when _fd_verify_kid_evidence passes all three
                       mechanical checks against the matched item and the
                       roster; any verification failure DOWNGRADES the
                       target to 'Family' (the model still concluded the
                       current label is wrong) and logs the downgrade.
    Everything else — flag_only, an unmatched title, a missing persisted
    id, a failed DB write — lands in leftover_findings. Hide/flag_only
    leftovers send without a founder ping. A real hold leftover still
    parks. Per-verdict try/except: one bad verdict never blocks the rest,
    and this function never raises."""
    applied, leftover = [], []
    look = ai_review_replaces_hold_enabled()
    hidden_titles = set()
    kept_logistics = set()
    for f, v in zip(findings or [], verdicts or []):
        try:
            action = (v or {}).get('action')
            kind = (v or {}).get('kind')
            to = (v or {}).get('to') or ''
            if action == 'hold':
                leftover.append(_mark_leftover(
                    f, park=not _finding_is_lede_hold(f), action='hold'))
                continue
            if action not in _FD_FIX_ACTIONS or kind not in ('event',
                                                            'action'):
                leftover.append(_mark_leftover(
                    f, park=False, action=action))
                continue
            lst, idx, pid = None, None, None
            if look and action == 'hide' and (v or {}).get('line'):
                lst, idx, pid, line_kind = _fd_find_by_line(
                    parsed_data, v.get('line'))
                if line_kind:
                    kind = line_kind
            if lst is None:
                lst, idx, pid = _fd_find_item(
                    parsed_data, kind, v.get('title'),
                    date=v.get('date'), kid=v.get('kid'))
            if lst is None or not pid:
                print(f'[first-digest-ai] no matching persisted item for '
                      f'{v.get("title")!r} ({kind}) — flag only')
                leftover.append(_mark_leftover(
                    f, park=False, action=action))
                continue
            if action == 'reattribute' and to not in _FD_REATTRIBUTE_TO:
                # Specific-kid target: allowed ONLY with verified evidence
                # (never-guess, the applier's mechanical layer). Verified
                # against the MATCHED item's own text + the roster; any
                # failure downgrades to Family, never to the proposed kid.
                verified = _fd_verify_kid_evidence(
                    lst[idx], children, (v or {}).get('evidence'), to)
                if verified:
                    to = verified   # canonical roster capitalization
                else:
                    print(f'[first-digest-ai] never-guess: evidence for '
                          f'reattribution to {to!r} did not verify '
                          f'(evidence={ (v or {}).get("evidence")!r}) — '
                          f'downgraded to Family')
                    to = 'Family'
            if action == 'hide':
                row_title = _fd_norm_title(_fd_row_title(lst[idx], kind))
                if row_title and row_title in hidden_titles:
                    print(f'[first-digest-ai] hide skipped — would remove '
                          f'the last copy of {row_title!r}')
                    continue
                klass = _fd_school_logistics_class(
                    lst[idx], children, kind=kind)
                if klass:
                    key, dedupe = klass
                    if (not dedupe) or (key not in kept_logistics):
                        if dedupe:
                            kept_logistics.add(key)
                        print('[first-digest-ai] hide skipped — school '
                              f'logistics keep ({key})')
                        continue
                ok = (db.mark_event_hidden(user_id, pid,
                                           FIRST_DIGEST_HIDE_REASON)
                      if kind == 'event'
                      else db.mark_action_hidden(user_id, pid,
                                                 FIRST_DIGEST_HIDE_REASON))
                if not ok:
                    leftover.append(_mark_leftover(
                        f, park=False, action=action))
                    continue
                lst.pop(idx)
                if row_title:
                    hidden_titles.add(row_title)
            else:
                table, idcol = (('pending_events', 'event_id')
                                if kind == 'event'
                                else ('action_items', 'item_id'))
                with db._connection() as conn:
                    conn.execute(
                        f'UPDATE {table} SET child_name = ? '
                        f'WHERE {idcol} = ? AND user_id = ?',
                        (to, pid, user_id))
                    conn.commit()
                # A FIX MUST STICK (Sat 2026-08-22 QA): the same real-world
                # row can sit in TWO in-memory pools (a model 'events' copy
                # and a store-loaded 'coming_up' copy). Relabeling only the
                # matched copy let the render's dedup pick the UNFIXED twin
                # as survivor, and the letter shipped with the exact wrong
                # kids the review had already corrected. Land the relabel on
                # every same-title copy that carries the SAME kid label (the
                # same claim) — a same-titled row with a different kid is a
                # different claim and is never touched.
                _fd_relabel_twin_copies(db, user_id, parsed_data, kind,
                                        lst[idx], pid, to)
                lst[idx]['child'] = to
            applied.append({
                'action': (action if action == 'hide'
                           else ('reattribute_kid' if to not in
                                 _FD_REATTRIBUTE_TO
                                 else f"reattribute_"
                                      f"{'family' if to else 'blank'}")),
                'kind': kind, 'title': v.get('title') or '', 'to': to,
                'message': v.get('message') or '',
            })
        except Exception as e:
            print(f'[first-digest-ai] fix failed open '
                  f'({(v or {}).get("action")}): {e}')
            leftover.append(_mark_leftover(
                f, park=False, action=(v or {}).get('action')))
    return applied, leftover


def run_first_digest_review_with_autofix(db, user_id, sender, parsed_data,
                                         email_count, user_email=''):
    """PRE-RENDER first-digest AI review + auto-fix. Called by
    main.run_digest_for_user ONLY when BOTH FIRST_DIGEST_AI_REVIEW_ENABLED
    and FIRST_DIGEST_AI_AUTOFIX_ENABLED are on AND this send carries the
    first-digest sentinel. Steps, all fail-open:

      1. render-only preview via the sender's documented dry-run path (no
         send, no digest_history write) — the model reviews what the
         customer would actually read;
      2. THE one model call (digest_spotcheck.review_first_digest) over the
         rendered text + kid profiles + per-item sources;
      3. apply_first_digest_fixes mutates the DB rows (recoverably) and the
         in-memory parsed_data, so the REAL generate_and_send that follows
         re-renders post-fix (the rerender is the normal render);
      4. stash the leftover findings for the gate's first-digest branch —
         it consumes them WITHOUT a second model call.

    Hard cap: this path makes exactly ONE model call; only if this function
    crashes before stashing does the gate fall back to its own single call
    (worst case 2, the documented ceiling). Any error leaves parsed_data
    untouched and stashes nothing. Never raises."""
    try:
        preview = sender.generate_and_send(
            ['first-digest-review@dry-run.internal'], parsed_data,
            email_count, dry_run=True)
        text = ((preview or {}).get('text') or '').strip()
        if not text:
            print('[first-digest-ai] empty preview text — skipping '
                  'pre-render review')
            return
        children = []
        try:
            children = db.get_user_children(user_id) or []
        except Exception as ce:
            print(f'[first-digest-ai] children read failed open: {ce}')
        client = _build_first_digest_review_client()
        if client is None:
            print('[first-digest-ai] no API key / client — skipping '
                  'pre-render review')
            return
        from datetime import datetime as _fd_dt
        from digest_spotcheck import review_first_digest
        try:
            today_iso = _fd_dt.now().strftime('%Y-%m-%d')
        except Exception:
            today_iso = None
        _review_model = presend_review_model()
        findings, verdicts, usage = review_first_digest(
            client, text, children, parsed_data=parsed_data,
            user=user_email, model=_review_model, today=today_iso)
        try:
            if usage.get('input_tokens') or usage.get('output_tokens'):
                db.record_claude_call(
                    'first_digest_ai_review', _review_model,
                    usage.get('input_tokens', 0),
                    usage.get('output_tokens', 0), user_id=user_id)
        except Exception:
            pass
        # BROWNOUT = NEVER PASS (2026-08-14 spend-cap incident): call_failed
        # means the review COULD NOT RUN — during the outage this fail-open
        # was read as "0 findings -> PASS" and embarrassing first digests
        # shipped. With FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED on, enforce the
        # deterministic provenance floor on parsed_data instead (recoverable
        # hides only, reason 'unproven'; the real render below then renders
        # post-floor). Never blocks the send; flag OFF = old behavior.
        # parse_failed added 2026-08-17: an unreadable or truncated reply is
        # the same outage shape — the verdict never reached us — and prod hit
        # it daily (JSON cut mid-array) with NO fallback floor.
        if ((usage.get('call_failed') or usage.get('parse_failed'))
                and first_digest_brownout_floor_enabled()):
            _apply_brownout_floor(db, user_id, user_email, parsed_data)
        applied, leftover = apply_first_digest_fixes(
            db, user_id, findings, verdicts, parsed_data,
            children=children, user_email=user_email)
        leftover = list(leftover or [])
        # LEDE FLOOR (look-and-fix): after hides land, if the opening
        # still says "enjoy the downtime" over a remaining money /
        # due-today row, STRIP the calm sentence and send. A hold just
        # waits 45 minutes and ships the same letter — nobody works the
        # park. Hold only if the strip fails.
        if lede_contradicts_urgent(text, parsed_data, today=today_iso):
            if strip_calm_lede(parsed_data):
                leftover = [f for f in leftover
                            if not _finding_is_lede_hold(f)]
                print(f'[first-digest-ai] lede floor STRIP for '
                      f'{user_email or user_id} — calm opening removed, '
                      'sending')
                try:
                    applied.append({
                        'action': 'strip_lede', 'kind': 'summary',
                        'title': '', 'to': '',
                        'message': 'Removed a calm opening over a '
                                   'due-soon money item.',
                    })
                except Exception:
                    pass
            else:
                from digest_qa_checks import Finding as _LedeFinding
                leftover.append(_mark_leftover(_LedeFinding(
                    check_id='first_digest_ai_review',
                    layer='pre_send',
                    severity='major',
                    message=('The opening says the day is quiet over a '
                             'due-soon money item, and the sentence '
                             'could not be removed.'),
                    user=user_email,
                    bucket='novel',
                    can_pre_send=True,
                ), park=True, action='hold'))
                print(f'[first-digest-ai] lede floor HOLD for '
                      f'{user_email or user_id} — strip failed')
        for rec in applied:
            try:
                db.log_quality_event(
                    user_id=user_id, user_email=user_email,
                    kind='auto_fixed',
                    detail=f"first_digest_ai_{rec['action']}")
            except Exception:
                pass
        if applied:
            print(f'[first-digest-ai] applied {len(applied)} fix(es) for '
                  f'{user_email or user_id}: '
                  + ', '.join(f"{r['action']}:{(r['title'] or '')[:40]}"
                              for r in applied))
        _stash_ok = stash_first_digest_ai_findings(user_id, leftover)
        _review_readable = (not usage.get('call_failed')
                            and not usage.get('parse_failed'))
        # SENDER-CARRIED LEFTOVERS (Claude review of PR 39, finding 4): the
        # module stash is keyed by user_id only, so two same-user runs
        # (scheduled + catch-up racing) could consume each other's
        # findings. The sender object is per-run, so the gate reads THIS
        # run's leftovers from it (evaluate_and_act kwarg); the stash stays
        # as the first-digest branch's hand-off and the fallback.
        if _review_readable:
            try:
                sender._presend_ai_leftovers = list(leftover or [])
            except Exception:
                pass
        # AI-REVIEWED MARKER (AI_REVIEW_REPLACES_HOLD, 2026-08-16):
        # positive evidence THIS send's review RAN. The model call
        # succeeded (not call_failed), its verdict was readable (not
        # parse_failed), and the stash landed. Hide/flag_only leftovers
        # still stamp it. A leftover HOLD / failed lede strip leaves no
        # marker (telemetry only — the waiting room is already cut, so
        # this does not park). Stamped LAST so a crash above leaves no
        # marker. Keying on evidence-the-review-RAN is the respec of
        # PR 26's dropped SEND_HOLD_CHECK_GATE, which read a 2.0-only
        # field whose emptiness looked like "clean".
        _park_leftovers = [f for f in leftover
                           if _leftover_parks_for_review(f)]
        if _review_readable and _stash_ok and not _park_leftovers:
            try:
                sender._presend_ai_review_completed = True
                if leftover:
                    print(f'[first-digest-ai] review completed for '
                          f'{user_email or user_id} with '
                          f'{len(leftover)} hide/flag leftover(s) — '
                          'sending (look-and-fix already ran)')
                else:
                    print(f'[first-digest-ai] review completed clean for '
                          f'{user_email or user_id} (model={_review_model}, '
                          f'{len(findings)} finding(s), {len(applied)} '
                          'fixed, 0 unresolved)')
            except Exception:
                pass
        elif _review_readable and leftover:
            print(f'[first-digest-ai] review completed with '
                  f'{len(_park_leftovers)} hold leftover(s) for '
                  f'{user_email or user_id} — no reviewed marker; '
                  'sending anyway (waiting room is cut)')
    except Exception as e:
        print(f'[first-digest-ai] pre-render review failed open: {e}')


def digests_paused() -> bool:
    """Literal full-pause switch (same 2026-06-12 directive). Read at call
    time; default OFF when unset. When on, main.run_digest_for_user returns
    early BEFORE scanning/sending for every non-test-bed account (job marked
    'paused'); founder/test-bed accounts keep running so the quality loop
    stays observable. Digests ONLY — drips and transactional email are
    untouched."""
    v = (os.environ.get('DIGESTS_PAUSED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ============================================================ HTML utilities

_COMMENT_RE = re.compile(r'<!--.*?-->', re.S)
_STYLE_RE = re.compile(r'<style\b.*?</style>', re.S | re.I)
_SCRIPT_RE = re.compile(r'<script\b.*?</script>', re.S | re.I)
_DISPLAY_NONE_CONTAINER_RE = re.compile(
    r'<(?P<tag>[a-z][\w:-]*)\b(?=[^>]*\bstyle\s*=\s*["\'][^"\']*'
    r'display\s*:\s*none\b)[^>]*>.*?</(?P=tag)\s*>',
    re.S | re.I)
_TAG_RE = re.compile(r'<[^>]+>')

# An entity-looking token in DECODED text = the reader literally sees it.
_ENTITY_RE = re.compile(r'&(?:#\d{2,7}|#x[0-9a-fA-F]{2,6}|[a-zA-Z][a-zA-Z0-9]{1,30});')

# The section eyebrow div (Nunito 12/800/uppercase/2.4px tracking) — the
# stable marker between digest sections (Today / This Week / Coming Up...).
_EYEBROW_SPLIT_RE = re.compile(
    r'<div[^>]*letter-spacing:2\.4px;text-transform:uppercase[^>]*>', re.I)

# A row's date label ("SAT, JUN 13") — scopes title-repeat keys so a
# recurring weekly class on three different dates never reads as an
# explosion.
#
# Two live shapes: the prod variant's standalone <div> (_v2_date_eyebrow) and
# the new variant's <span> inside the date+chip top line (_v2_new_item_top).
# Only the div carries the `margin:0 0 6px 0` clause, so anchoring on that
# clause — as this did until 2026-08-04 — saw nothing at all under
# DIGEST_NEW_LAYOUT. `letter-spacing:1.6px` is what both shapes share and is
# what distinguishes them from the 2.4px section eyebrow (_EYEBROW_SPLIT_RE).
_DATE_LABEL_RE = re.compile(
    r"<(?:div|span)[^>]*letter-spacing:1\.6px;text-transform:uppercase[^>]*>"
    r"([^<]*)</(?:div|span)>",
    re.I)

# A row title: the Fraunces row-title div (kid pill spans stripped before
# normalizing). The hero subtitle is a <p> at the same size, so <div anchors
# keep this row-specific.
#
# Three live row-title treatments, all of which this must see:
#   prod variant                           17px / 1.4  / weight 400 / ls -0.1px
#   new variant, DIGEST_LAYOUT_REFRESH off 18px / 1.3  / weight 400 / ls 0
#   new variant, DIGEST_LAYOUT_REFRESH on  17px / 1.35 / weight 500 / ls 0
#
# BOTH sizes are live at once and neither is retiring: 17px is prod TODAY, and
# 17px is also where the refresh lands. So `1[78]px` is not transitional
# scaffolding to be tidied away when the refresh ramps — narrowing it to 18px
# blinds the selector on prod, narrowing it to 17px blinds it on the current
# fleet default. Pinning 17px alone is exactly how it went blind on every
# new-variant render for three weeks (repinned 2026-08-04, a19980f).
#
# Deliberately NOT also pinning font-weight. The refresh renders rows at
# weight 500, which is also what the notable-announcements markup uses, so a
# weight clause can neither include all three treatments nor exclude that
# block; it was measured to change nothing anyway, since that block
# hard-returns empty and has been paused since 2026-05-13. Every extra
# ordered token in this pattern is another thing a style-attribute reshuffle
# can silently break, which is the failure this repin exists to undo.
_ROW_TITLE_RE = re.compile(
    r"<div style=\"font-family:'Fraunces[^\"]*font-size:1[78]px[^\"]*\">(.*?)</div>",
    re.S)

_HERO_RE = re.compile(
    r'<h1 class="dn-headline"[^>]*>(.*?)</h1>(?:\s*<p[^>]*>(.*?)</p>)?', re.S)

# The schedule-change red-flag banner row (_v2_render_schedule_changes_block).
# Distinct markup from _ROW_TITLE_RE (16px + font-weight:500, not 17px) — QA
# anchor 2026-07-16: 4 users' banners shipped cut mid-sentence ("...make sure
# you", "...camp today due") and NEITHER _HERO_RE nor _ROW_TITLE_RE could see
# this render path at all.
_SCHEDULE_CHANGE_RE = re.compile(
    r"<div style=\"font-family:'Fraunces[^\"]*font-size:16px[^\"]*"
    r"font-weight:500;\">(.*?)</div>", re.S)

# A comma directly joining two name-shaped words with NO space
# ("Charlie,louie") — the multi-kid name-jam render failure. Constrained to a
# Capitalized first word + comma + an immediate letter so it never fires on
# "Cambridge, MA" (space after the comma) or "1,000" (digits). Both sides need
# >=2 letters; the second side's tail must be lowercase, so all-caps date
# labels ("MON,JUN") and initialisms don't match.
_NAME_JAM_RE = re.compile(r'\b[A-Z][a-z]+,[A-Za-z][a-z]+\b')

# The subject's "+N more" claim. Compared to the body-true operational row
# count so a future cache-coherence regression in the subject is caught.
_SUBJECT_MORE_RE = re.compile(r'\+\s*(\d+)\s+more\b')


def _strip_invisible(html: str) -> str:
    """Drop the parts the reader never sees: comments (incl. the founder-only
    coherence comment), <style>, <script>."""
    s = _COMMENT_RE.sub(' ', html or '')
    s = _STYLE_RE.sub(' ', s)
    return _SCRIPT_RE.sub(' ', s)


def _visible_text(html: str) -> str:
    """What the reader sees: tags stripped, entities decoded once (the email
    client's single decode)."""
    return html_mod.unescape(_TAG_RE.sub(' ', _strip_invisible(html)))


def _has_visible_entity(text: str) -> bool:
    """True when decoded text still carries something entity-shaped that
    would decode further — i.e. the reader sees '&rarr;' / '&#x27;' as
    literal characters (the double-escape defect class)."""
    for m in _ENTITY_RE.finditer(text):
        token = m.group(0)
        if html_mod.unescape(token) != token:
            return True
    return False


def _normalize_title(inner_html: str) -> str:
    """Row-title inner HTML -> comparable key. Kid pills (spans) stripped so
    'Jack Soccer Practice' and 'Maya Soccer Practice' don't false-collide on
    pill text, then lowercase alphanumerics only."""
    no_spans = re.sub(r'<span\b[^>]*>.*?</span>', ' ', inner_html or '', flags=re.S)
    text = html_mod.unescape(_TAG_RE.sub(' ', no_spans))
    return ' '.join(re.sub(r'[^a-z0-9 ]+', ' ', text.lower()).split())


# ================================================================== checks
# Every check is a pure function (html, parsed_data) -> list[Finding] and is
# individually wrapped in try/except by run_checks (fail-open per check).

def check_visible_entities(html, parsed_data=None):
    """(a) CATASTROPHIC: raw HTML entities visible as text in >=2 distinct
    rows. One row could be a one-off in source copy; two means a systemic
    escaping bug across the digest."""
    cleaned = _strip_invisible(html)
    rows_hit = 0
    for chunk in re.split(r'<tr\b', cleaned):
        if _has_visible_entity(html_mod.unescape(_TAG_RE.sub(' ', chunk))):
            rows_hit += 1
            if rows_hit >= 2:
                return [Finding(
                    check_id='visible_entities', layer='pre_send',
                    severity='catastrophic',
                    message=('Raw HTML entities (like &rarr; or &#x27;) are '
                             'visible as text in 2+ rows — the reader sees '
                             'markup instead of words.'),
                    can_pre_send=True)]
    return []


def _section_title_counts(html):
    """{(section_idx, date_label, normalized_title): count} over the render."""
    cleaned = _strip_invisible(html)
    counts = {}
    for sec_idx, section in enumerate(_EYEBROW_SPLIT_RE.split(cleaned)):
        # Walk date labels + titles in document order so each title keys on
        # the nearest preceding date label inside its section.
        events = []
        for m in _DATE_LABEL_RE.finditer(section):
            events.append((m.start(), 'date', m.group(1).strip().lower()))
        for m in _ROW_TITLE_RE.finditer(section):
            events.append((m.start(), 'title', m.group(1)))
        events.sort(key=lambda t: t[0])
        current_date = ''
        for _pos, kind, payload in events:
            if kind == 'date':
                current_date = payload
                continue
            norm = _normalize_title(payload)
            if not norm:
                continue
            key = (sec_idx, current_date, norm)
            counts[key] = counts.get(key, 0) + 1
    return counts


def check_title_repeats(html, parsed_data=None):
    """(b) CATASTROPHIC at >=3, MAJOR at 2: the same normalized row title on
    the same date within one section — the unfolded-explosion class (Benny's
    party rendered five Today rows). Keys include the row's date label so a
    recurring weekly class on different dates never fires.

    KNOWN LIMITATION — SIBLING SHARED TASKS FALSE-POSITIVE. This check CANNOT
    distinguish "one item duplicated" from "one item legitimately rendered
    once per kid." A household with two kids and a shared task ("Complete
    Imagine Swimming registration" for Sam and for Caroline) renders two rows
    with identical titles on the same date in the same section, and this fires
    `title_repeat` on it. Measured 2026-08-04 against 283 real digests once
    _ROW_TITLE_RE was repinned to see both render variants: 8 hits (2.8%), all
    8 of them this false positive, zero true duplicates.

    Why it can't see the difference: the kid-attribution chip lives in a
    SEPARATE <td> outside the title div _ROW_TITLE_RE captures, and
    _normalize_title strips span markup anyway (deliberately — so an inline
    pill can't make two genuinely identical rows look distinct). The kid
    context is discarded before the comparison ever happens.

    Consequence, and the reason this is written out at length rather than left
    as a TODO: today DIGEST_GATE_STRICT is OFF, so those 8 are 8 harmless
    alerts. Flipping DIGEST_GATE_STRICT ON without first teaching this check to
    read kid attribution would HOLD every multi-kid household's digest with a
    shared-task item, indefinitely and silently — PREVIEW_ALLOWLIST is empty,
    so the founder is the only exemption. DO NOT flip that flag until this is
    fixed. The fix is to give the check the kid context, NOT to weaken the
    duplicate detection; test_title_repeat_sibling_false_positive pins the
    current behavior so a weakening "fix" fails loudly.
    """
    findings = []
    worst = 0
    worst_title = ''
    for (_sec, _date, title), n in _section_title_counts(html).items():
        if n > worst:
            worst, worst_title = n, title
    if worst >= TITLE_EXPLOSION_MIN:
        findings.append(Finding(
            check_id='title_explosion', layer='pre_send',
            severity='catastrophic',
            message=(f'The row "{worst_title[:80]}" appears {worst} times in '
                     'one section on the same date — an unfolded duplicate '
                     'explosion.'),
            can_pre_send=True))
    elif worst >= TITLE_REPEAT_MIN:
        findings.append(Finding(
            check_id='title_repeat', layer='pre_send', severity='major',
            message=(f'The row "{worst_title[:80]}" appears twice in one '
                     'section on the same date — a duplicate slipped through '
                     'the folds.'),
            can_pre_send=True))
    return findings


def check_size(html, parsed_data=None):
    """(c) The renderer's never-clip ladder failed to hit its own targets.

    CATASTROPHIC past HARD_FIT_CEILING: tier-5 hard-fit is supposed to
    GUARANTEE a render under that ceiling, so past it the whole ladder ran out
    of moves. MAJOR past FINAL_BYTE_BUDGET: the final byte-budget trim pass
    didn't land.

    NOT a Gmail-clip test, despite what these messages said until 2026-08-04.
    Both tiers compare RAW HTML bytes, while Gmail's ~102KB limit applies to
    the ENCODED message — raw HTML clips for the reader around
    GMAIL_CLIP_HTML_BYTES (~74KB), well below either tier here. A digest can
    pass this check cleanly and still arrive cut off. Sizing the reader's
    actual experience is check_clip_size's job, in digest_qa_checks.
    """
    size = len((html or '').encode('utf-8'))
    if size > CATASTROPHIC_BYTES:
        return [Finding(
            check_id='gmail_clip', layer='pre_send', severity='catastrophic',
            message=(f'Final HTML is {size:,} bytes — past the hard-fit '
                     f'ceiling of {CATASTROPHIC_BYTES:,} that the re-render '
                     'is supposed to guarantee. The never-clip ladder failed.'),
            can_pre_send=True)]
    if size > MAJOR_BYTES:
        return [Finding(
            check_id='size_warn', layer='pre_send', severity='major',
            message=(f'Final HTML is {size:,} bytes — past the renderer\'s '
                     f'own {MAJOR_BYTES:,}-byte budget, so the final trim '
                     'pass did not land.'),
            can_pre_send=True)]
    return []


def check_hero_truncation(html, parsed_data=None):
    """(d) CATASTROPHIC: the opening hero/summary ends mid-word. Reuses the
    Spot-Check truncation detector (eval/text_quality.looks_truncated)."""
    try:
        from eval.text_quality import looks_truncated
    except Exception:
        return []
    m = _HERO_RE.search(_strip_invisible(html))
    if not m:
        return []
    for part in (m.group(1), m.group(2)):
        if not part:
            continue
        text = ' '.join(html_mod.unescape(_TAG_RE.sub(' ', part)).split())
        if text and looks_truncated(text):
            return [Finding(
                check_id='hero_truncated', layer='pre_send',
                severity='catastrophic',
                message=(f'The opening line ends mid-thought: "{text[-80:]}" '
                         '— reads as a broken email.'),
                can_pre_send=True)]
    return []


def _structured_items(parsed_data):
    pd = parsed_data or {}
    items = []
    for key, field in (('events', 'title'), ('action_items', 'task'),
                       ('schedule_changes', 'change')):
        for it in (pd.get(key) or []):
            if not isinstance(it, dict):
                continue
            text = it.get(field) or it.get('title') or it.get('task') or ''
            if str(text).strip():
                items.append(str(text))
    return items


# A row always leaves one of these behind, on both the 1.0 and the 2.0
# renderers. Cheap and renderer-agnostic on purpose: this check must not
# depend on parsed_data, because the case it exists for is parsed_data
# being EMPTY.
_ROW_MARKERS = ('<!--dn-row-->', 'dn-row-cell', 'data-dn-one-brain-row',
                'dn-row-title', 'dn-row-date', 'dn-section-heading')

# The fixed chrome every letter carries whether or not it has content:
# brand, date eyebrow, hero, footer links. Anything BEYOND this is the
# letter actually saying something.
_LETTER_CHROME_RE = re.compile(
    r'(?i)(dailynest|your daily briefing|open dashboard|digest settings|'
    r'unsubscribe|cancel anytime|manage or stop these emails|'
    r'see something wrong|just reply|reply and tell us|'
    r"hide anything that isn't yours|dailynest\.io|"
    r'(?:mon|tues|wednes|thurs|fri|satur|sun)day|'
    r'\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|'
    r'jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|'
    r'oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|'
    r'\d+|[^a-z0-9])')

# NEVER_CLAIM_DAY_CLEAR deliberately removes any claim that the day is
# empty. On a real quiet day this honest receipt can therefore be the whole
# explanation. It is proof of work, not fixed chrome and not a clear-day
# claim, so the blank-letter guard must recognize it explicitly instead of
# relying on an arbitrary prose-length threshold.
_QUIET_EMAIL_RECEIPT_RE = re.compile(
    r'\bwe read\s+[1-9]\d*\s+(?:school\s+)?emails?'
    r'(?:\s+since yesterday)?\b',
    re.IGNORECASE)

# Below this many characters of non-chrome prose, a letter with no rows
# is not explaining itself.
EMPTY_LETTER_MIN_PROSE = 40


def check_empty_letter(html, parsed_data=None):
    """(f) CATASTROPHIC: the letter has no rows AND says nothing.

    felicia.me3's 2.0 shadow on 2026-08-30 shipped a logo, a date, the
    words "Your daily briefing." and a footer. No rows, no to-dos, no
    sentence. That family's 1.0 digest the same morning carried three
    things, and the writer's own preheader said the pass "did not
    include Edgemont, CTE, or appointment notices" -- so it knew.

    Nothing caught it. `check_render_swallowed` is the closest check and
    it cannot fire here: it needs `parsed_data` to hold >= 3 items
    before it looks at anything, and the whole defect is that
    parsed_data was EMPTY. A letter that loses its rows in the renderer
    was guarded; a letter that never had any was not.

    Scoped to a letter with NO structured rows either: rows that exist
    but failed to render are `check_render_swallowed`'s defect, not this
    one. A letter the engine PROVED empty by re-searching back to May
    (`_empty_proven`) still has to render its explanation. Parsed metadata
    alone cannot excuse a blank customer surface.

    A genuinely quiet day is NOT this and must still send. Those letters
    explain themselves -- "Your digest is light because no kids are set
    up yet", "We read 76 school emails since yesterday", "All quiet
    today" -- so prose beyond the fixed chrome is the discriminator, not
    the row count alone. Fails open on anything unexpected: a letter is
    only called broken when it demonstrably has neither."""
    if not html:
        return []
    try:
        # Rows EXIST but did not render is a different defect with its own
        # check (`check_render_swallowed`). This one is only about a letter
        # that never had anything to show -- felicia's parsed_data was
        # empty. Staying out of the other check's lane also keeps this from
        # second-guessing a renderer it does not model.
        # Three or more swallowed items belong to check_render_swallowed.
        # Keep one or two in this check because the older detector deliberately
        # starts at SWALLOWED_MIN_ITEMS and would otherwise leave a blank hole.
        if len(_structured_items(parsed_data)) >= SWALLOWED_MIN_ITEMS:
            return []
        # The existing 2.0 renderer intentionally prints no receipt when the
        # gather found exactly zero emails. A present integer count of zero is
        # direct input proof, not forged empty-render metadata. Keep that
        # legitimate flag-off quiet morning out of this fleet-wide guard;
        # Felicia's broken letter had mail in its window and still falls
        # through to the visible-surface check below.
        email_count = ((parsed_data or {}).get('_email_count')
                       if isinstance(parsed_data, dict) else None)
        if type(email_count) is int and email_count == 0:
            return []
        if any(marker in html for marker in _ROW_MARKERS):
            return []
        # The 1.0 renderer marks a row title by inline style, not a class.
        # Reuse the gate's own detector rather than a second copy of it.
        if _ROW_TITLE_RE.search(html) or _SCHEDULE_CHANGE_RE.search(html):
            return []
        # Inbox-preview copy is intentionally hidden in the rendered letter.
        # It may describe real rows even when a renderer bug swallows them, so
        # it cannot count as the reader-visible explanation required here.
        reader_html = _DISPLAY_NONE_CONTAINER_RE.sub(' ', html)
        visible = _visible_text(reader_html).lower()
        if _QUIET_EMAIL_RECEIPT_RE.search(visible):
            return []
        prose = _LETTER_CHROME_RE.sub(' ', visible)
        if len(''.join(prose.split())) >= EMPTY_LETTER_MIN_PROSE:
            return []
    except Exception:
        return []
    return [Finding(
        check_id='empty_letter', layer='pre_send', severity='catastrophic',
        message=('The letter has no rows and no explanation — the reader '
                 'gets a logo, a date and a footer.'),
        can_pre_send=True)]


def check_render_swallowed(html, parsed_data=None):
    """(e) CATASTROPHIC: the structured data carried >=3 items but NONE of
    their titles appear in the visible text — the render swallowed the
    content. Token match is generous (any 4+ letter word from the title)
    so title massaging (kid-prefix strip, camp-name prefix, trailing-date
    strip) can't false-fire; the check only catches total loss."""
    titles = _structured_items(parsed_data)
    countable = []
    for t in titles:
        tokens = re.findall(r'[a-z]{4,}', t.lower())
        if tokens:
            countable.append(tokens)
    if len(countable) < SWALLOWED_MIN_ITEMS:
        return []
    # Exact-word matching (not substring): 'sign' must not count as rendered
    # because the footer says 'signed up'. Word-level is still generous —
    # one surviving word from a title marks the whole item as rendered.
    words = set(re.findall(r'[a-z]{4,}', _visible_text(html).lower()))
    matched = sum(1 for tokens in countable if any(tok in words for tok in tokens))
    if matched == 0:
        return [Finding(
            check_id='render_swallowed', layer='pre_send',
            severity='catastrophic',
            message=(f'{len(countable)} structured items went into the render '
                     'but none of them appear in the output — the renderer '
                     'swallowed the content.'),
            can_pre_send=True)]
    return []


def check_em_dash(html, parsed_data=None):
    """MAJOR: an em-dash reached customer-visible copy (house rule: the
    audience reads them as AI; _soften_dashes should have rewritten it,
    including digit ranges which become plain hyphens)."""
    if '—' in _visible_text(html):
        return [Finding(
            check_id='em_dash', layer='pre_send', severity='major',
            message='Em-dash reached customer-visible copy (house rule: none, ever).',
            can_pre_send=True)]
    return []


def _fold_marker(src, date) -> str:
    """Import-free mirror of digest_sender.fold_source_marker (the gate stays
    dependency-light). The render-time folds stamp this token as a
    data-dn-fold attribute on a folded parent's sub-line block; finding it in
    the HTML proves the same-source same-day pile rendered FOLDED. Drift is
    guarded by tests/test_same_source_day_fold.py."""
    return ('dn-fold:'
            + hashlib.sha1(str(src or '').encode('utf-8')).hexdigest()[:12]
            + ':' + str(date or '')[:10])


def _row_src_token(src, date) -> str:
    """Import-free mirror of digest_sender.row_src_token — the per-ROW
    ``data-dn-src`` tag every rendered row carries (leak path c). Counting these
    in the HTML tells us how many rows of a pile ACTUALLY rendered, vs how many
    were in the data. A pile that consolidated into one row (e.g. 13 Magnus
    health forms folded into one "Forms Due" row with the rest in its
    description) without stamping a fold MARKER must not be mistaken for a wall
    (the alixgrosbard false-positive, 2026-06-16). DISTINCT 'dn-src:' namespace
    from the 'dn-fold:' marker on purpose."""
    return ('dn-src:'
            + hashlib.sha1(str(src or '').encode('utf-8')).hexdigest()[:12]
            + ':' + str(date or '')[:10])


def source_identity(item) -> str:
    """THE source-identity keyer — ONE function, shared by this gate's
    check_unfolded_source AND digest_sender's same-source fold + General
    School pile grouping (imported from here, so the two sides can never
    disagree about which rows came from one email). 2026-06-12: the gate
    and the fold each carried their own keying; jpkafenbaum's 17-row pile
    was keyed by the gate but rendered through a path the fold never saw.
    Returns the id string (gmail_id / source_email_id), the exact
    subject|sender fallback when ids are missing, or '' when the row has
    no provable source (never fold / never count)."""
    if not isinstance(item, dict):
        return ''
    src = item.get('gmail_id') or item.get('source_email_id') or ''
    if src:
        return str(src)
    subj = (item.get('source_subject_full')
            or item.get('source_subject') or '').strip().lower()
    sender = (item.get('source_sender') or '').strip().lower()
    if subj and sender:
        return subj + '|' + sender
    return ''


def source_day(item, kind) -> str:
    """The day a row buckets on — events read `date` OR the durable store's
    `start_time`; actions read `deadline`. Shared by the gate's keying and
    digest_sender's fold bucketing (same drift guarantee as
    source_identity)."""
    if not isinstance(item, dict):
        return ''
    val = ((item.get('date') or item.get('start_time'))
           if kind == 'event' else item.get('deadline'))
    return str(val or '')[:10]


def check_unfolded_source(html, parsed_data=None, render_horizon_date=None,
                          final_trim_dates=None):
    """MAJOR: >=6 rows from the SAME source email on the SAME day that didn't
    fold — the scheduling-thread / camp-guide over-extraction signature.
    A group whose fold marker appears in the rendered HTML DID fold/group
    (the general same-source fold rendered it either as one collapsed
    parent + sub-lines, OR as a source banner with N full member rows
    under it — the banner carries the same marker; the honoree/camp folds
    and the General School pile grouping stamp it too) and is exempt.
    Keying is shared with the fold via source_identity/source_day.

    The rendered==0 fallback has FIVE exemptions before a zero-rendered pile
    counts as an un-instrumented explosion (each is a legitimate reason the
    rows left no rendered trace for THIS (src, date), so the raw data count
    would be a false wall):
      (a) the same source's rows carry a data-dn-src tag under some OTHER date
          — consolidation-into-span keyed them elsewhere (heather's hold 91);
      (b) the pile rendered FOLDED under some date (fold marker present);
      (c) the pipeline HID the rows (an hidden_at record explains the empty
          render);
      (d) the group's DATE is BEYOND render_horizon_date — the digest's
          Coming-Up cutoff (DIGEST_RENDER_HORIZON_DAYS out). Rows dated past
          the horizon are NEVER candidates to render, so zero rendered is
          EXPECTED, not a wall (hold 92, beckykatzdavis 2026-07-09: a new
          welcome-packet minted 7 rows dated ~5 weeks out; the whole pile is
          beyond horizon so NOTHING of that source rendered under any date,
          and exemptions (a)/(b)/(c) found no trace). A genuine explosion
          beyond horizon becomes holdable when its date enters the horizon AND
          it actually renders a wall — the visible-wall path (rendered >=
          threshold) still guards that day;
      (e) the group's DATE is in final_trim_dates — the adaptive 2.0 render
          (ADAPTIVE_COMING_UP_ENABLED) DELIBERATELY trimmed rows on that day
          (tier-1 whale trim behind the dn-final-trim signpost, or the
          quiet-walk 61-90d peel). The rows live on in the durable store and
          re-enter as their dates approach; an intentional, signposted trim
          must not park the whole send (plan hide-invariant #2). Only the
          adaptive 2.0 path ever populates this set, so 1.0 holds are
          unchanged."""
    pd = parsed_data or {}
    groups = {}
    for key, kind in (('events', 'event'), ('action_items', 'action')):
        for it in (pd.get(key) or []):
            if not isinstance(it, dict):
                continue
            src = source_identity(it)
            date = source_day(it, kind)
            if not src or not date:
                continue
            groups.setdefault((src, date), []).append(it)
    worst = 0
    for (src, date), rows in groups.items():
        n = len(rows)
        if n < UNFOLDED_SOURCE_MIN:
            continue
        if html and _fold_marker(src, date) in html:
            continue                      # rendered folded (marked) — exempt
        # Count what ACTUALLY rendered for this pile. Every rendered row carries
        # a data-dn-src tag; if FEWER than the threshold rendered, the pile was
        # consolidated into one/few rows (e.g. 13 forms folded into one "Forms
        # Due" row with the rest in its description) even though no fold MARKER
        # was stamped — that is NOT a wall. Only a render where the rows ARE a
        # wall (>= threshold actually rendered) flags.
        if html:
            rendered = html.count(f'data-dn-src="{_row_src_token(src, date)}"')
            if rendered:
                if rendered < UNFOLDED_SOURCE_MIN:
                    continue              # consolidated into few rows — not a wall
                worst = max(worst, rendered)
                continue
            # rendered == 0 for THIS (src,date). Before treating it as an
            # un-instrumented explosion, look for evidence the source
            # legitimately went through the render under a DIFFERENT shape:
            #   (a) consolidation-into-span keyed the rows under OTHER dates, so
            #       the SAME src's rows carry a data-dn-src tag for some other
            #       date (heather's hold 91: 12 same-day rows became one row each
            #       for Jul 6/7/8/10 — a perfect render the old fallback held);
            #   (b) the pile rendered FOLDED under some date (fold marker present).
            # Both are keyed by the src hash alone (date-independent) so any date
            # of that src counts.
            _sh = hashlib.sha1(str(src or '').encode('utf-8')).hexdigest()[:12]
            if f'dn-src:{_sh}:' in html or f'dn-fold:{_sh}:' in html:
                continue                  # legit render/fold under other dates
        # Exemption (d) — BEYOND RENDER HORIZON (hold 92, beckykatzdavis
        # 2026-07-09). Rows whose date is past the digest's Coming-Up cutoff
        # (render_horizon_date = today + DIGEST_RENDER_HORIZON_DAYS) are dropped
        # by the renderer before they can render, so zero rendered rows is
        # EXPECTED for this group, not a wall — the raw data count would be a
        # false hold. `date` is the group's day (source_day). Guard: only when a
        # horizon was supplied; a well-formed date strictly greater than the
        # cutoff is exempt. A date == cutoff (boundary day) still renders, so it
        # is NOT exempt here and stays subject to the fallback below.
        if render_horizon_date and date and date > render_horizon_date:
            continue
        # Exemption (e) — DELIBERATE SIGNPOSTED TRIM (adaptive 2.0). The
        # render removed this day's rows on purpose (recoverable, and the
        # tier-1 path signposted them); zero rendered is the trim working,
        # not a wall.
        if final_trim_dates and date in final_trim_dates:
            continue
        # No rendered trace at all (or no html). A pile the pipeline HID leaves a
        # hide record on its rows (hidden_at) — that explains the empty render and
        # is not a wall either. Only a source with NO rendered/fold trace, no hide
        # record, AND a date within the render horizon is the genuine
        # un-instrumented explosion the fallback exists for.
        if any(isinstance(r, dict) and r.get('hidden_at') for r in rows):
            continue
        worst = max(worst, n)
    if worst:
        return [Finding(
            check_id='unfolded_source', layer='pre_send', severity='major',
            message=(f'{worst} same-day rows from one source email did not '
                     'fold — likely an over-extraction or failed consolidation.'),
            can_pre_send=True)]
    return []


# =================================================== embarrassment-net checks
# ALERT tier (2026-06-14, harm-reduction soak): high-precision, deterministic,
# sub-millisecond checks that catch the long tail of render garble + future
# regressions. ALERT severity NEVER holds (not even in strict mode) — it is
# send + one throttled founder alert. A net, not a point fix: it can only make
# the digest's monitoring better, never the digest worse.

def check_row_truncation(html, parsed_data=None):
    """ALERT: a rendered ROW TITLE ends mid-thought. Reuses the SAME
    conservative looks_truncated detector the hero check uses (trailing dash,
    dangling function word, unresolved '-- frag' tail), now applied per row —
    so "class for Fi -" garble is caught in any row, not just the hero. The
    kid-pill span is stripped first (it leads the title; truncation is a tail
    signal). Alert-only: the row is still readable enough to deliver."""
    try:
        from eval.text_quality import looks_truncated
    except Exception:
        return []
    cleaned = _strip_invisible(html)
    for m in _ROW_TITLE_RE.finditer(cleaned):
        inner = re.sub(r'<span\b[^>]*>.*?</span>', ' ', m.group(1), flags=re.S)
        text = ' '.join(html_mod.unescape(_TAG_RE.sub(' ', inner)).split())
        if text and looks_truncated(text):
            return [Finding(
                check_id='row_truncated', layer='pre_send', severity='alert',
                message=(f'A row title ends mid-thought: "{text[-80:]}" — '
                         'reads as a cut-off row.'),
                can_pre_send=True)]
    return []


def check_schedule_change_truncation(html, parsed_data=None):
    """ALERT: the schedule-change red-flag banner ends mid-sentence. Uses
    looks_truncated_narrative (wider than the row/hero looks_truncated —
    this banner is LLM-written prose expected to read as a complete
    sentence, not a short title) so QA visibility isn't blind to this
    render path the way it was before 2026-07-16. Alert-only: never holds,
    matches the embarrassment-net convention above."""
    try:
        from eval.text_quality import looks_truncated_narrative
    except Exception:
        return []
    cleaned = _strip_invisible(html)
    for m in _SCHEDULE_CHANGE_RE.finditer(cleaned):
        inner = re.sub(r'<span\b[^>]*>.*?</span>', ' ', m.group(1), flags=re.S)
        text = ' '.join(html_mod.unescape(_TAG_RE.sub(' ', inner)).split())
        text = text.replace('\xa0', ' ').strip()
        if text and looks_truncated_narrative(text):
            return [Finding(
                check_id='schedule_change_truncated', layer='pre_send',
                severity='alert',
                message=(f'The schedule-change banner ends mid-thought: '
                         f'"{text[-80:]}" — reads as a cut-off alert.'),
                can_pre_send=True)]
    return []


def check_comma_jammed_names(html, parsed_data=None):
    """ALERT: a comma directly joining two name-shaped words with no space
    ("Charlie,louie") in visible text — the multi-kid name-jam render failure.
    Constrained (see _NAME_JAM_RE) so "Cambridge, MA" and "1,000" never fire."""
    m = _NAME_JAM_RE.search(_visible_text(html))
    if m:
        return [Finding(
            check_id='comma_jammed_names', layer='pre_send', severity='alert',
            message=(f'Visible text contains a comma-jammed name "{m.group(0)}"'
                     ' — likely a multi-kid name failed to render with a space.'),
            can_pre_send=True)]
    return []


def check_subject_count_mismatch(subject, rendered_count, rendered_available):
    """ALERT: the subject's "+N more" claim disagrees with the body-true
    operational row count. Both are derived from the SAME recorded count
    (digest_sender records it post-fold/post-trim and the subject consumes it),
    so this can only fire on a future cache-coherence regression — e.g. a
    revert to bucket-derived subject counts. Deterministic integers on both
    sides, so it cannot false-fire. No-op when the count wasn't recorded
    (rendered_available False) or the subject carries no "+N more". Not in
    _ALL_CHECKS (which is html/parsed only) — evaluate_and_act calls it with
    the subject + recorded count it already holds."""
    if not rendered_available or not subject:
        return []
    m = _SUBJECT_MORE_RE.search(subject)
    if not m:
        return []                       # no claim to reconcile
    claimed = int(m.group(1))
    expected = max(0, int(rendered_count or 0) - 1)
    if claimed != expected:
        return [Finding(
            check_id='subject_count_mismatch', layer='pre_send',
            severity='alert',
            message=(f'Subject claims "+{claimed} more" but the body has '
                     f'{expected} more than the lead — a subject/body count '
                     'mismatch (cache-coherence regression).'),
            can_pre_send=True)]
    return []


_ALL_CHECKS = (
    check_size,                # cheapest first
    check_visible_entities,
    check_title_repeats,
    check_hero_truncation,
    check_empty_letter,
    check_render_swallowed,
    check_em_dash,
    check_unfolded_source,
    check_row_truncation,      # embarrassment-net ALERT tier
    check_schedule_change_truncation,  # embarrassment-net ALERT tier
    check_comma_jammed_names,
)


def run_checks(html, parsed_data, render_horizon_date=None,
               final_trim_dates=None):
    """Run every deterministic check against the final rendered HTML + the
    structured row data. Each check fails open individually; the whole run
    is timeboxed to ~200ms (remaining checks skipped past the deadline).

    render_horizon_date (today + the cutoff the render ACTUALLY used, from
    the caller) is forwarded only to check_unfolded_source, which needs it
    for exemption (d) — a beyond-horizon pile renders zero rows by design.
    final_trim_dates (adaptive 2.0 only) likewise feeds only that check's
    exemption (e) — a deliberately trimmed pile is not a wall."""
    findings = []
    t0 = time.monotonic()
    for check in _ALL_CHECKS:
        if time.monotonic() - t0 > CHECK_DEADLINE_SECONDS:
            print(f'[safety-gate] deadline hit after {check.__name__ } — '
                  'remaining checks skipped (fail-open)')
            break
        try:
            if check is check_unfolded_source:
                findings.extend(check(
                    html, parsed_data,
                    render_horizon_date=render_horizon_date,
                    final_trim_dates=final_trim_dates) or [])
            else:
                findings.extend(check(html, parsed_data) or [])
        except Exception as e:
            print(f'[safety-gate] check {check.__name__} failed open: {e}')
    return findings


# ============================================================ alert plumbing

def signed_release_url(base_url: str, hold_id, user_id: str) -> str:
    """Build a tamper-proof one-click RELEASE link for the founder alert
    email. Same HMAC idiom as digest_sender.signed_email_url (SECRET_KEY,
    sha256 hexdigest[:32]) — the email must carry NO credential: the
    ADMIN_KEY was previously compromised via chat exposure and an inbox is
    not a safe place for it. The token binds (hold_id, user_id) so a leaked
    link can only release THIS hold; no expiry needed beyond the hold's own
    48h lifecycle (expired holds refuse release anyway)."""
    if not hold_id or not user_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"gate_release:{hold_id}:{user_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/digest-gate/release/{hold_id}?t={sig}"


def verify_release_token(hold_id, user_id: str, token: str) -> bool:
    """Counterpart used by GET /digest-gate/release/<hold_id>. Constant-time
    compare; False on any missing piece (fail closed)."""
    if not hold_id or not user_id or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"gate_release:{hold_id}:{user_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def _reason_lines(findings):
    return [f'- [{f.severity.upper()}] {f.check_id}: {f.message}' for f in findings]


def _send_founder_alert(subject, body):
    """Via notifications.send_alert_email (Resend lives on the web service).
    Import inside the fn so tests can patch notifications.send_alert_email
    and so an import problem can't take the gate down."""
    try:
        import notifications
        notifications.send_alert_email(subject, body)
        return True
    except Exception as e:
        print(f'[safety-gate] founder alert failed (non-fatal): {e}')
        return False


def _is_first_digest_hold(findings) -> bool:
    """True iff any of these findings came from
    check_first_digest_camp_coverage (its check_ids are prefixed
    'first_digest_' — a namespace no other check in this module uses).
    Drives the alert wording branch below: a first-digest hold reads as
    "review this new signup," never as "something broke.\""""
    return any((f.check_id or '').startswith('first_digest_')
               for f in (findings or []))


def _hold_alert_body(user_email, findings, hold_id, user_id, base_url,
                     is_first_digest=False):
    # Deliberately credential-free: the RELEASE link is HMAC-signed (binds
    # this hold only) and the RE-RUN path is described in words. The
    # ADMIN_KEY must never sit in an inbox.
    release = signed_release_url(base_url, hold_id, user_id)
    if is_first_digest:
        opening = [
            f'This is a brand-new customer\'s FIRST digest for {user_email}, '
            'and it looks like something is missing:',
            '',
            *_reason_lines(findings),
            '',
            'This is a new-signup quality check, not a system failure — '
            'take a look before it goes out.',
        ]
    else:
        opening = [
            f'DailyNest held a digest for {user_email} instead of sending it.',
            '',
            'Why:',
            *_reason_lines(findings),
        ]
    lines = opening + [
        '',
        f'RELEASE (send the held email as-is): {release}',
        f'RE-RUN (fresh scan + render): trigger a send for {user_email} '
        'from /admin.',
        '',
        f'If nothing happens, the gate retries one fresh render automatically '
        f'after {HOLD_RERUN_AFTER_HOURS} hours.',
        '',
        'All holds: see /admin/digest-gate/held (open it from /admin).',
    ]
    return '\n'.join(lines)


def record_pause_skip(db, user_id, user_email):
    """Called by main.run_digest_for_user AFTER it marks a job 'paused'
    under DIGESTS_PAUSED. Sends ONE founder alert the FIRST time the pause
    skips anyone in a day ("DailyNest digests are PAUSED — N skipped
    today"), never per-user spam. The daily marker is a lightweight
    held_digests row (status='pause_alert', no html) so it survives worker
    restarts. Never raises."""
    try:
        if db.pause_alert_sent_today():
            return
        try:
            n = db.count_paused_digest_jobs_today()
        except Exception:
            n = 1
        db.record_pause_alert()
        _send_founder_alert(
            f'DailyNest digests are PAUSED — {n} skipped today',
            '\n'.join([
                'DIGESTS_PAUSED is on: scheduled digests are being skipped '
                'for every non-test-bed account.',
                '',
                f'First skip today: {user_email or user_id}. '
                f'{n} skipped so far; every further skip today is logged '
                "('[digests-paused]' lines) but not emailed.",
                '',
                'Founder/test-bed digests still send so quality can be '
                'verified. To resume everyone: unset DIGESTS_PAUSED in the '
                'Render env vars (read at call time, no redeploy needed).',
            ]))
    except Exception as e:
        print(f'[digests-paused] pause alert failed (non-fatal): {e}')


# ========================================================== the gate itself

def evaluate_and_act(db=None, user_id=None, html=None, text_body=None,
                     subject=None, parsed_data=None, recipients=None,
                     base_url='https://dailynest.io',
                     rendered_op_row_count=None, rendered_count_available=False,
                     render_horizon_date=None, trigger_source=None,
                     presend_ai_leftovers=None, final_trim_dates=None,
                     never_hold=False):
    """Single entry point, called by digest_sender.generate_and_send right
    before the send loop. Returns {'action': 'send'|'hold', ...}. NEVER
    raises — any internal failure resolves to {'action': 'send'}.

    trigger_source: FIRST_DIGEST_SENTINEL when this send is the user's
    actual first digest (main.run_digest_for_user sets it from a no-prior-
    digest_history EXISTS query, only when a first-digest flag is on).
    Used ONLY to scope the first-digest checks (see
    check_first_digest_camp_coverage + check_first_digest_ai_review) —
    every other check/severity/hold path in this function is unaffected by
    it and unchanged for a regular daily send. None (the default, and what
    every other existing caller passes) never runs those checks. The
    parameter keeps its historical name so no caller signature moves; it
    no longer carries raw digest_jobs trigger-source values.

    never_hold: run the deterministic checks and record their findings, but
    never create a held_digests row or pause delivery. Used by the one-brain
    architecture, where safety remains visible but nobody reviews a queue.

    Verdicts (all logged with the greppable '[safety-gate]' prefix):
      - PASS            -> send; auto-release any stale open hold (a fresh
                           good render supersedes it: released_auto).
      - MAJOR only      -> STRICT MODE (default, see strict_mode_enabled):
                           hold, exactly like a catastrophic.
                           Non-strict (DIGEST_GATE_STRICT=0): send + one
                           batched founder alert, <=1 alert/user/day.
      - CATASTROPHIC    -> hold: persist held_digests row, alert the founder
                           with one-click RELEASE + RE-RUN links. Never for
                           founder/preview accounts (they get send + alert).
      - gate disabled   -> send (checks still run, log-only).
    """
    result = {'action': 'send', 'findings': []}
    try:
        user_email = ''
        try:
            user = db.get_user(user_id) if (db and user_id) else None
            user_email = ((user or {}).get('email') or '').lower().strip()
        except Exception:
            pass

        # Call run_checks with the horizon kwarg; tolerate a stubbed/older
        # 2-arg run_checks (tests monkeypatch it with `lambda html, pd`) by
        # falling back to the positional form — the horizon only feeds
        # check_unfolded_source's exemption (d), never a hold decision.
        # final_trim_dates (2026-08-16, adaptive 2.0): dates the render
        # DELIBERATELY trimmed (tier-1 whale trim / quiet-walk peel) —
        # feeds only check_unfolded_source's exemption (e). None from 1.0
        # and every flag-off render.
        try:
            findings = run_checks(html, parsed_data,
                                  render_horizon_date=render_horizon_date,
                                  final_trim_dates=final_trim_dates)
        except TypeError:
            findings = run_checks(html, parsed_data)
        # Subject-aware ALERT check (the subject + body-true count live here,
        # not in run_checks' html/parsed-only signature). Fail-open.
        try:
            findings.extend(check_subject_count_mismatch(
                subject, rendered_op_row_count, rendered_count_available) or [])
        except Exception as e:
            print(f'[safety-gate] check check_subject_count_mismatch '
                  f'failed open: {e}')
        # FIRST-DIGEST CHECKS — scoped by FIRST_DIGEST_SENTINEL to a user's
        # actual FIRST digest, never a nightly gate on a regular send. Two
        # INDEPENDENT flags share the scope and one children read:
        #   - FIRST_DIGEST_COVERAGE_GATE_ENABLED (2026-08-03): deterministic
        #     camp/school coverage (check_first_digest_camp_coverage).
        #   - FIRST_DIGEST_AI_REVIEW_ENABLED (2026-08-04): one bounded AI
        #     first-impression review (check_first_digest_ai_review — the
        #     module's single, scoped exception to the no-LLM rule).
        # Both emit only MAJOR findings. Fail-open: any error here never
        # blocks a send.
        try:
            if trigger_source == FIRST_DIGEST_SENTINEL:
                _fd_cov = first_digest_coverage_gate_enabled()
                _fd_ai = first_digest_ai_review_enabled()
                _fd_children = None
                if _fd_cov or _fd_ai:
                    try:
                        _fd_children = db.get_user_children(user_id) or []
                    except Exception as _fd_ce:
                        print(f'[safety-gate] first-digest children read '
                              f'failed open: {_fd_ce}')
                if _fd_cov:
                    findings.extend(check_first_digest_camp_coverage(
                        db, user_id, parsed_data, children=_fd_children))
                if _fd_ai:
                    # The already-rendered text body (what the reader sees);
                    # never a re-render. Fall back to stripping the html.
                    _fd_text = text_body or _visible_text(html or '')
                    findings.extend(check_first_digest_ai_review(
                        db, user_id, _fd_text, _fd_children,
                        user_email=user_email, parsed_data=parsed_data))
            elif skip_manual_review_park(user_email):
                # NON-first sends (AI_REVIEW_REPLACES_HOLD, or 2.0 live):
                # consume leftover findings quietly. Nobody works a
                # leftover hold. Consume-only — NO model call. This
                # run's leftovers ride the sender object (preferred
                # over the shared per-user stash).
                findings.extend(check_presend_ai_review_leftovers(
                    user_id, user_email=user_email,
                    leftovers=presend_ai_leftovers))
        except Exception as e:
            print(f'[safety-gate] first-digest check wiring failed open: {e}')
        result['findings'] = findings
        catastrophic = [f for f in findings if f.severity == 'catastrophic']
        major = [f for f in findings if f.severity == 'major']
        # ALERT tier: send + throttled alert, NEVER held (not even in strict
        # mode). Kept out of hold_findings below by construction.
        alerts = [f for f in findings if f.severity == 'alert']

        # Duplicate / slightly-fat findings SEND (Betty 2026-08-17).
        # 2.0 live-path accounts get this even when AI_REVIEW_REPLACES_HOLD
        # is off — holding Betty for three copies of one to-do was the defect.
        if betty_class_sends_for(user_email):
            dropped = [f for f in findings
                       if f.check_id in _AI_REVIEWER_SEND_THROUGH]
            if dropped:
                print(f'[safety-gate] Betty-class send-through — sending despite '
                      f'{[f.check_id for f in dropped]} for '
                      f'{user_email or user_id} (nobody works a leftover hold)')
                findings = [f for f in findings
                            if f.check_id not in _AI_REVIEWER_SEND_THROUGH]
                result['findings'] = findings
                catastrophic = [f for f in findings
                                if f.severity == 'catastrophic']
                major = [f for f in findings if f.severity == 'major']
                alerts = [f for f in findings if f.severity == 'alert']

        if not gate_enabled():
            print(f'[safety-gate] DISABLED — bypassed for {user_email or user_id} '
                  f'({len(catastrophic)} catastrophic, {len(major)} major, '
                  f'{len(alerts)} alert)')
            return result

        # Opportunistic stale-hold sweep — piggybacks on every digest run.
        # Cheap when there are no holds (one indexed SELECT).
        try:
            process_stale_holds(db)
        except Exception as e:
            print(f'[safety-gate] stale-hold sweep skipped (non-fatal): {e}')

        # In STRICT mode any finding is hold-worthy; otherwise only the
        # narrow catastrophic tier holds. Test-bed accounts are never held.
        hold_findings = list(catastrophic + major if strict_mode_enabled()
                             else catastrophic)
        # Wall-of-rows hold (2026-06-15): a same-source over-extraction pile
        # (unfolded_source) must never SEND — for ANY account, even in the
        # win-back window where a MAJOR normally sends. HOLD it (founder-
        # alerted + releasable). is_exempt (founder/preview) still bypasses the
        # hold below. Kill switch UNFOLDED_SOURCE_HOLD=0. Fail-open: any error
        # here leaves the prior send+alert path.
        try:
            if _wall_hold_enabled():
                for f in findings:
                    if (f.check_id in _WALL_HOLD_CHECKS
                            and f not in hold_findings):
                        hold_findings.append(f)
                        print('[safety-gate] WALL HOLD escalation '
                              f'({f.check_id}) user={user_email or user_id}')
        except Exception as e:
            print(f'[safety-gate] wall-hold escalation failed open: {e}')
        # Quality OS: Digest 2.0 never parks. Hide/fold/strip already
        # ran. Leftover peel already ran. A Today/Tomorrow whale sends
        # oversized. 1.0 still holds a truly broken letter.
        if never_hold or oneshot_never_holds(user_email):
            if hold_findings or catastrophic or major or alerts:
                reason = ('one-brain send-only' if never_hold
                          else '2.0 fix-and-send')
                print(f'[safety-gate] {reason} — sending despite '
                      f'{[f.check_id for f in (hold_findings or findings)]} '
                      f'for {user_email or user_id}')
                try:
                    for f in (hold_findings or findings or []):
                        db.log_quality_event(
                            user_id=user_id, user_email=user_email,
                            kind='flagged', detail=f.check_id,
                            severity=f.severity)
                except Exception:
                    pass
            try:
                open_hold = db.get_open_hold_for_user(user_id) if db else None
                if open_hold:
                    db.update_held_digest_status(
                        open_hold['id'], 'released_auto')
                    print(f'[safety-gate] hold_id={open_hold["id"]} '
                          f'released_auto (2.0 never waits)')
            except Exception as e:
                print(f'[safety-gate] 2.0 hold release skipped: {e}')
            return result
        if hold_findings and not is_exempt(user_email):
            # Trend data (always-on, append-only, founder-invisible): a real-
            # customer HOLD is a 'held' event. The real-time founder PAGE is in
            # _hold (unchanged) — the one alert we keep.
            try:
                for f in hold_findings:
                    db.log_quality_event(user_id=user_id, user_email=user_email,
                                         kind='held', detail=f.check_id,
                                         severity=f.severity)
            except Exception:
                pass
            return _hold(db, user_id, user_email, findings, hold_findings,
                         html, text_body, subject, recipients, base_url,
                         result, strict_major=not catastrophic)

        if catastrophic or major or alerts:
            # Send + alert (exempt-account catastrophics land here too; ALERT
            # tier always lands here — it never holds).
            tag = ('EXEMPT-CATASTROPHIC' if catastrophic
                   else 'MAJOR' if major else 'ALERT')
            print(f'[safety-gate] SEND+ALERT ({tag}) user={user_email or user_id} '
                  f'checks={[f.check_id for f in findings]}')
            # Trend data (always-on): every flagged-but-sent finding is logged
            # for the daily 'digest health' section, by type.
            try:
                for f in findings:
                    db.log_quality_event(user_id=user_id, user_email=user_email,
                                         kind='flagged', detail=f.check_id,
                                         severity=f.severity)
            except Exception:
                pass
            # Alert redesign (flag-gated, default OFF): fold the per-incident
            # founder email into the daily trend instead of paging. Still SENDS.
            if _alerts_to_trend_enabled():
                return result
            try:
                if not db.gate_alert_sent_today(user_id):
                    db.record_gate_alert(
                        user_id, user_email,
                        json.dumps([f.message for f in findings]))
                    subj = (f'DailyNest digest sent with issues: {user_email}'
                            + (' (test-bed account, not held)' if catastrophic else ''))
                    body = '\n'.join([
                        f'The digest for {user_email} was SENT, but the '
                        'pre-send gate flagged:',
                        '',
                        *_reason_lines(findings),
                    ])
                    _send_founder_alert(subj, body)
                else:
                    print(f'[safety-gate] alert throttled (already alerted '
                          f'today) user={user_email or user_id}')
            except Exception as e:
                print(f'[safety-gate] alert path failed (non-fatal): {e}')
            return result

        # Clean pass — a fresh good render supersedes any open hold.
        try:
            open_hold = db.get_open_hold_for_user(user_id)
            if open_hold:
                db.update_held_digest_status(open_hold['id'], 'released_auto')
                print(f"[safety-gate] hold_id={open_hold['id']} released_auto "
                      f'(fresh render passed) user={user_email or user_id}')
        except Exception as e:
            print(f'[safety-gate] auto-release failed (non-fatal): {e}')
        print(f'[safety-gate] PASS user={user_email or user_id}')
        return result
    except Exception as e:
        print(f'[safety-gate] error (fail-open, sending): {e}')
        result['error'] = str(e)
        return result


def _hold(db, user_id, user_email, findings, hold_findings, html, text_body,
          subject, recipients, base_url, result, strict_major=False):
    """Persist the hold + alert the founder. Deduped: while an open hold
    exists for this user, re-runs don't stack rows — they send at most ONE
    reminder, then stay quiet (the per-user-per-day throttle).

    strict_major: this hold exists ONLY because strict mode promoted MAJOR
    findings (no catastrophic present) — the alert subject says so, so the
    founder can tell a would-have-sent-anyway hold from a true catastrophe.
    """
    open_hold = db.get_open_hold_for_user(user_id)
    if open_hold:
        hold_id = open_hold['id']
        # Keep the hold's reasons current with the LATEST failed attempt so
        # the sweep's reminder reports what's wrong NOW (non-fatal).
        try:
            db.update_held_digest_reasons(
                hold_id, json.dumps([f.message for f in hold_findings]))
        except Exception as e:
            print(f'[safety-gate] reasons refresh failed (non-fatal): {e}')
        if not open_hold.get('reminder_sent_at'):
            db.mark_hold_reminder_sent(hold_id)
            _rendered_bytes = len((html or '').encode('utf-8'))
            _send_founder_alert(
                f'DailyNest digest STILL HELD: {user_email} (hold {hold_id})',
                '\n'.join([
                    f'A fresh render for {user_email} failed the gate again — '
                    f'the digest is still held.',
                    '',
                    f'Rendered size of this attempt: {_rendered_bytes:,} bytes '
                    f'(the [digest-bytes] figure; raw HTML over '
                    f'{GMAIL_CLIP_HTML_BYTES:,} arrives clipped).',
                    '',
                    'Why (latest attempt):',
                    *_reason_lines(hold_findings),
                    '',
                    f'RELEASE: {signed_release_url(base_url, hold_id, user_id)}',
                ]))
        print(f'[safety-gate] HOLD (deduped into hold_id={hold_id}) '
              f'user={user_email}')
        result.update(action='hold', hold_id=hold_id)
        return result

    hold_id = db.create_held_digest(
        user_id=user_id, user_email=user_email,
        reasons=json.dumps([f.message for f in hold_findings]),
        html=html, subject=subject, text_body=text_body,
        recipients=json.dumps(list(recipients or [])))
    is_first_digest = _is_first_digest_hold(hold_findings)
    if is_first_digest:
        alert_subject = (f"DailyNest held a NEW CUSTOMER'S FIRST digest: "
                         f'{user_email} — review needed')
    elif strict_major:
        checks = ', '.join(f.check_id for f in hold_findings)
        alert_subject = (f'DailyNest held a digest (strict mode): '
                         f'{user_email} — {checks}')
    else:
        alert_subject = (f'DailyNest HELD a digest: {user_email} — '
                         f'{hold_findings[0].check_id}')
    _send_founder_alert(
        alert_subject,
        _hold_alert_body(user_email, findings, hold_id, user_id, base_url,
                         is_first_digest=is_first_digest))
    print(f'[safety-gate] HOLD{" (strict)" if strict_major else ""} '
          f'user={user_email} hold_id={hold_id} '
          f'checks={[f.check_id for f in hold_findings]}')
    result.update(action='hold', hold_id=hold_id)
    return result


# ======================================================= stale-hold recovery

def _default_rerun(user_id):
    """One fresh scan + render through the normal pipeline. The re-run goes
    through the gate again: pass -> it sends and the open hold is marked
    released_auto by the pass path; fail -> deduped reminder, stays held."""
    from main import run_digest_for_user
    run_digest_for_user(user_id)


def _still_held_reminder_body(h) -> str:
    """STILL-HELD reminder with everything triage needs WITHOUT log access:
    the held render's byte size (the [digest-bytes] figure) and the reasons
    of the last failed attempt (the dedup path refreshes them)."""
    lines = [
        f"The automatic re-render for {h.get('user_email')} did not produce "
        f"a passing digest. Hold {h['id']} needs a manual look.",
        '',
    ]
    try:
        hb = int(h.get('html_bytes') or 0)
        if hb:
            lines.append(f'Held render size: {hb:,} bytes (the [digest-bytes] '
                         f'figure; raw HTML over {GMAIL_CLIP_HTML_BYTES:,} '
                         'arrives clipped).')
            lines.append('')
    except Exception:
        pass
    try:
        reasons = json.loads(h.get('reasons') or '[]')
    except Exception:
        reasons = [str(h.get('reasons') or '')]
    if reasons:
        lines.append("Last attempt's reasons:")
        lines.extend(f'- {r}' for r in reasons if r)
    return '\n'.join(lines)


def _ts_within_minutes(ts, minutes: float) -> bool:
    """True iff the stored UTC timestamp `ts` (CURRENT_TIMESTAMP shape) is within
    the last `minutes`. Fail-safe False (a parse error never DEFERS a reminder,
    so we don't accidentally suppress it forever)."""
    if not ts:
        return False
    try:
        from datetime import datetime as _dt, timedelta as _td
        s = str(ts).strip().replace('T', ' ')
        parsed = None
        for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S',
                    '%Y-%m-%d %H:%M'):
            try:
                parsed = _dt.strptime(s[:26] if '.' in s else s, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            return False
        return (_dt.utcnow() - parsed) <= _td(minutes=minutes)
    except Exception:
        return False


def _resolved_followup_body(h) -> str:
    """One-line 'resolved itself' follow-up (no em-dashes)."""
    when = str(h.get('released_at') or '').strip() + ' UTC'
    return (f"The held digest for {h.get('user_email')} re-rendered clean and "
            f"was sent at {when}. No action needed.")


def _process_resolved_followups(db):
    """Send the ONE 'Resolved itself' founder follow-up for each hold that
    released within HOLD_RESOLVED_FOLLOWUP_MIN after its reminder. The stamp is
    claimed atomically so concurrent sweeps never double-send. Never raises."""
    try:
        due = db.get_holds_needing_resolved_followup(
            within_minutes=HOLD_RESOLVED_FOLLOWUP_MIN)
    except Exception as e:
        print(f'[safety-gate] resolved-followup query failed (non-fatal): {e}')
        return
    for h in due or []:
        try:
            if db.mark_hold_resolved_followup_sent(h['id']):
                _send_founder_alert(
                    f"Resolved itself: {h.get('user_email')} (hold {h['id']})",
                    _resolved_followup_body(h))
                print(f"[safety-gate] hold_id={h['id']} resolved-followup sent "
                      f"user={h.get('user_email')}")
        except Exception as e:
            print(f"[safety-gate] resolved-followup failed for "
                  f"hold_id={h.get('id')} (non-fatal): {e}")


def process_stale_holds(db, rerun_fn=None, threaded=True,
                        min_age_hours=HOLD_RERUN_AFTER_HOURS):
    """Auto-expiry: for each hold older than `min_age_hours` still in status
    'held', attempt ONE fresh re-render (marked first, so a crash can't
    loop). The attempt records the running commit; when a NEW build is live
    (commit differs from the last attempted one — including holds whose
    attempt predates commit tracking), the sweep may attempt ONE more rerun,
    still loop-safe per commit (2026-06-11: 3 held digests sat dead until
    48h expiry even after the fix deployed). Holds whose re-run is spent on
    the current build get one deduped reminder; holds older than
    HOLD_EXPIRE_AFTER_HOURS are marked expired so tomorrow starts clean.
    Called opportunistically from evaluate_and_act on every digest run.
    Never raises."""
    try:
        holds = db.get_stale_holds(min_age_hours=min_age_hours)
    except Exception as e:
        print(f'[safety-gate] stale-hold query failed (non-fatal): {e}')
        return
    for h in holds or []:
        try:
            if (h.get('age_hours') or 0) >= HOLD_EXPIRE_AFTER_HOURS:
                db.update_held_digest_status(h['id'], 'expired')
                print(f"[safety-gate] hold_id={h['id']} expired "
                      f"(>{HOLD_EXPIRE_AFTER_HOURS}h) user={h.get('user_email')}")
                continue
            # A PARKED PRE-BUILT LETTER IS NOT A STUCK ONE (2026-09-01).
            # FREEZE_COHORT_HOURS builds every family's letter
            # FREEZE_LEAD_HOURS (5) before their slot and parks the exact
            # bytes in held_digests, so a healthy frozen letter sits
            # 'held' for hours by design — far past this sweep's
            # HOLD_RERUN_AFTER_HOURS (2). This sweep was written for a
            # SAFETY-GATE hold, where 'still held' means a letter that
            # failed its checks and nobody looked, and it did two wrong
            # things to a frozen one:
            #   - fired a fresh re-render at the family, which
            #     first_letter_freeze.abandon_rebuild then no-ops
            #     (an open freeze hold is exactly the skip condition),
            #     so it only ever burned a job row and a log line; and
            #   - emailed the founder "digest STILL HELD" about a letter
            #     behaving correctly. norafmurphy's 00:01 UTC letter,
            #     parked 14:16 and perfectly healthy, produced one of
            #     these at 19:10. Fleet-wide that is one false alarm per
            #     family per day, which is how a real alarm gets ignored.
            # NOT YET DUE is the whole test. A frozen letter whose
            # release_at has PASSED and is still held is genuinely stuck
            # (the releaser failed) and keeps the reminder and the 48h
            # expiry above — it just never gets the pointless re-render.
            _frozen = False
            try:
                import first_letter_freeze as _flf_sweep
                if _flf_sweep.is_freeze_hold(h.get('reasons')):
                    _frozen = True
                    if not _flf_sweep.freeze_due(h.get('reasons')):
                        continue
            except Exception as _fz_sweep_err:  # noqa: BLE001
                # Fail toward today's behaviour: unreadable = treat as a
                # normal hold. A spurious re-render is caught downstream;
                # a swallowed genuinely-stuck hold is not.
                print(f"[safety-gate] freeze-hold check failed for "
                      f"hold_id={h.get('id')} (non-fatal): {_fz_sweep_err}")
                _frozen = False
            commit = running_commit()
            if h.get('rerun_attempted_at'):
                last_commit = (h.get('rerun_attempted_commit') or '').strip()
                if last_commit != commit:
                    # New code is live since the last attempt (an empty
                    # last_commit means the attempt predates commit
                    # tracking) — the held failure may be fixed. ONE more
                    # rerun; marked first, so a crash or another re-fail
                    # can't loop until the commit changes again.
                    db.mark_hold_rerun_attempted(h['id'], commit=commit)
                    print(f"[safety-gate] hold_id={h['id']} re-armed: live "
                          f"commit {commit} != last attempted "
                          f"{last_commit or '(none)'}; one fresh re-render "
                          f"user={h.get('user_email')}")
                    # A DUE frozen letter that is still held is stuck in
                    # the RELEASER, not in the render — and a re-render
                    # cannot help, because abandon_rebuild skips any
                    # build while that hold is open. Fall through to the
                    # reminder instead of burning a job row.
                    if _frozen:
                        print(f"[safety-gate] hold_id={h['id']} is a "
                              f"parked frozen letter past its slot — "
                              f"re-render skipped, it needs the releaser")
                    else:
                        fn = rerun_fn or _default_rerun
                        if threaded:
                            threading.Thread(target=_safe_rerun,
                                             args=(fn, h['user_id']),
                                             daemon=True).start()
                        else:
                            _safe_rerun(fn, h['user_id'])
                    continue
                # Re-run spent on this build; make sure exactly one reminder
                # went out — but NOT if it would lose a race with its own fix.
                if not h.get('reminder_sent_at'):
                    # RACE GUARD (heather.n.soffer hold 91, 2026-07-07): re-read
                    # the hold fresh; a retry may have released it between the
                    # sweep's batch query and now.
                    fresh = db.get_held_digest(h['id']) or {}
                    if (fresh.get('status') or 'held') != 'held':
                        print(f"[safety-gate] hold_id={h['id']} no longer held "
                              f"(status={fresh.get('status')}) — STILL-HELD "
                              f"reminder skipped (race avoided)")
                        continue
                    # A rerun attempted within the in-flight window may still be
                    # finishing (threaded) — defer the reminder to the NEXT pass,
                    # which only reminds if it's STILL held by then.
                    if _ts_within_minutes(fresh.get('rerun_attempted_at'),
                                          HOLD_RERUN_INFLIGHT_MIN):
                        print(f"[safety-gate] hold_id={h['id']} rerun recent/"
                              f"in-flight (<{HOLD_RERUN_INFLIGHT_MIN}m) — "
                              f"STILL-HELD reminder deferred to next pass")
                        continue
                    db.mark_hold_reminder_sent(h['id'])
                    _send_founder_alert(
                        f"DailyNest digest STILL HELD: {h.get('user_email')} "
                        f"(hold {h['id']})",
                        _still_held_reminder_body(h))
                continue
            db.mark_hold_rerun_attempted(h['id'], commit=commit)
            if _frozen:
                # Same reasoning as the re-arm branch above: a due frozen
                # letter needs the releaser, not another render. Marked
                # attempted so the next pass reaches the reminder.
                print(f"[safety-gate] hold_id={h['id']} is a parked frozen "
                      f"letter past its slot — re-render skipped, it needs "
                      f"the releaser user={h.get('user_email')}")
                continue
            print(f"[safety-gate] hold_id={h['id']} attempting one fresh "
                  f"re-render user={h.get('user_email')}")
            fn = rerun_fn or _default_rerun
            if threaded:
                threading.Thread(target=_safe_rerun, args=(fn, h['user_id']),
                                 daemon=True).start()
            else:
                _safe_rerun(fn, h['user_id'])
        except Exception as e:
            print(f"[safety-gate] stale-hold handling failed for "
                  f"hold_id={h.get('id')} (non-fatal): {e}")

    # RESOLVED FOLLOW-UP: independent of the held set above — a hold that just
    # released after its reminder gets one short 'resolved itself' note so the
    # founder isn't left thinking a STILL-HELD alert is still open.
    _process_resolved_followups(db)


def _safe_rerun(fn, user_id):
    try:
        fn(user_id)
    except Exception as e:
        print(f'[safety-gate] re-render attempt failed (non-fatal) '
              f'user={user_id}: {e}')
