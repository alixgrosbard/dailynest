"""
digest_qa — orchestrator for the daily Digest Spot-Check QA email.

Composes the deterministic gate/coverage checks (digest_qa_checks) and the AI
review layer (digest_spotcheck) over a small daily sample of actually-sent
digests, then formats a plain-language founder email. Reporter only: nothing
here ever holds or blocks a digest send.

Sampling and email assembly are pure functions (tested without the LLM); the
run loop that pulls data and sends mail is the thin glue.
"""


import os
import re
from datetime import datetime, timedelta, timezone as _timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from digest_qa_checks import (
    check_clip_size,
    check_orphaned_context_rows,
    check_repeated_rows,
    check_uneven_distribution,
    check_camp_coverage,
    count_kids_without_camp,
)
from digest_spotcheck import review_digest

# How recent a signup counts as "new" for the sampling weight.
NEW_SIGNUP_DAYS = 14

# Only digests sent within this window are content-reviewed. A user whose
# LATEST digest is older than this hasn't received one recently — reviewing
# that stale digest re-reports days-old (often already-fixed) defects as
# today's findings and contaminates the founder's signal (2026-06-11: a
# May 29 digest's defects led the report 13 days later). Stale accounts are
# excluded from review and listed in their own "no recent digest" section —
# the staleness itself is the finding.
MAX_DIGEST_AGE_HOURS = 36

# A repair sitting in the queue this many days or more escalates into the
# EMAIL SUBJECT itself, not just a body line — a lapsed repair habit (like
# the ~2026-07-22 one) must be impossible to miss by skimming subjects.
OVERDUE_REPAIR_DAYS = 7

_TRUTHY = ('1', 'true', 'yes', 'on')


def _selfcheck_reporting_fix_enabled():
    """QA_SELFCHECK_REPORTING_FIX — default OFF, read at call time.

    Gates the three reporting-path repairs to the "System self-checks"
    section of the nightly QA email (2026-08-07). Verified against the real
    2026-08-06 send: the section was absent ENTIRELY, and the email led with
    "Nothing needs you today ... Everything looked right."

      (a) A summary that COULD NOT BE PRODUCED (Notion down, bad
          NOTION_API_KEY, API change) used to `return None`, which coerced to
          "0 failing" and dropped the section. Total outage read as all-clear.
          ON: it renders as its own loud line AND a founder action item.
      (b) A check that is DEAD (schema rename -> 'no such column: x') used to
          render identically to one that found 3 genuinely bad rows, because
          only c['title'] reached the summary. ON: broken and failing are
          visibly different states, and broken is called out as worse (a
          check that cannot run has been silently reporting nothing).
      (c) The list was sliced at _SECTION_CAP with no "...and N more" line,
          so with 86 checks registered the 11th+ was invisible. ON: it says
          what it dropped, same idiom as the stale-users block below it.

    All three share ONE flag on purpose: they are one change to one section
    and a single rollback should cover the whole section.

    OFF is byte-identical (pinned by tests/test_qa_selfcheck_reporting.py,
    which diffs the actual rendered body in both states).

    SUNSET: this is a pure reporting bug fix, not a product decision. Once
    it has been ON for 2 clean weeks (i.e. the founder has seen at least one
    "System self-checks" section render and it matched /admin/regression-
    checks), delete the flag and both legacy branches — there is no scenario
    where under-reporting an outage is preferable.
    """
    return (os.environ.get('QA_SELFCHECK_REPORTING_FIX') or '').strip().lower() \
        in _TRUTHY


def coverage_ack_enabled():
    """FINDING_RESOLUTION_ENABLED — default OFF, read at call time.

    One idea in two places: a finding we have RESOLVED stops being reported.

    Here it means the camp/activity coverage check honours a stored
    acknowledgement, so a question someone answered ("we looked in her inbox,
    there is no Kappa Delta mail") drops out instead of being re-asked every
    morning. The other arm lives in morning_report, where a per-finding repair
    mark retires a repeat offender; before this, the ONLY retirement was a
    positive fix signal for that USER — any admin edit anywhere on the account
    — so which findings aged into the alarm section was down to whether anyone
    happened to touch that customer, not to whether the finding was true.

    OFF: no ack is read, no repair mark is read, and both surfaces are
    byte-identical.

    SUNSET: retire once ON two clean weeks with the repeat-offender section
    reflecting real unresolved work, then make both reads unconditional — a
    finding with no way to be answered is a defect, not a policy.
    """
    return (os.environ.get('FINDING_RESOLUTION_ENABLED') or '').strip().lower() \
        in _TRUTHY


def coverage_activity_match_fix_enabled():
    """COVERAGE_ACTIVITY_MATCH_FIX — default OFF, read at call time.

    The coverage check filters candidate rows down to camp-SHAPED ones, so a
    typed activity that is not a camp ("Milton Eagles Football", "Rockets
    Baseball", "Robotics") has no row that can ever match it and its gap can
    never close however correctly the pipeline behaves. ON, a non-camp activity
    is matched against every ingested row, and its message stops asserting that
    no mail arrived — nothing in this module reads an inbox, so that sentence
    was never something the check could know.

    OFF is byte-identical.

    SUNSET: pure correctness fix. Once ON two clean weeks with non-camp
    activities clearing when their mail does arrive, delete the flag and the
    camp-shape-only branch together.
    """
    return (os.environ.get('COVERAGE_ACTIVITY_MATCH_FIX') or '').strip().lower() \
        in _TRUTHY


def _quiet_window_guard_enabled():
    """QA_QUIET_WINDOW_GUARD — default OFF, read at call time.

    Gates the send-window guard on /admin/qa/spot-check (see
    quiet_window_state). OFF: the endpoint behaves exactly as before and will
    grade at whatever hour the cron fires.

    SUNSET: retire once the eval work moves off the web worker (convergence
    plan B7). At that point grading no longer competes with digest sends and
    the guard, the flag, and quiet_window_state all delete together. Until
    then this is a standing protection, not a rollout flag.
    """
    return (os.environ.get('QA_QUIET_WINDOW_GUARD') or '').strip().lower() \
        in _TRUTHY


# --- The measured quiet window (all times UTC) ---------------------------
# Founder directive 2026-07-29: until eval moves off the web worker, grading
# runs ONLY in the gaps between digest send times.
#
# MEASURED 2026-08-07, not inherited. Every active user's `digest_time` was
# converted through that user's own `timezone` to UTC and counted:
#
#   23:00 UTC  20 users      11:00 UTC  26 users
#   12:00 UTC   5 users      14:00 UTC   5 users
#   10:00 UTC   2 users
#   00:00, 01:00, 09:00, 13:00, 16:00, 21:00 UTC — 1 user each
#
# The genuinely empty band is 02:00-08:00 UTC. The measured boundary matters:
# 01:00 UTC carries one send and 09:00 UTC carries one send.
QUIET_WINDOW_START_HOUR_UTC = 2
QUIET_WINDOW_END_HOUR_UTC = 8           # exclusive

# ...with one hole punched in it, for a reason that has nothing to do with
# digest sends. The in-process SQLite backup runs at exactly 07:30 UTC
# (web_server.py:1098-1104, CronTrigger(hour=7, minute=30, timezone=utc)) —
# SAME process, SAME minute, SAME database file that ~8 sequential model
# calls would be reading through.
#
# Honest sizing of that risk: `backup_service.backup_enabled()` is default
# OFF, and `_snapshot` uses SQLite's ONLINE BACKUP API, which is safe against
# a concurrent reader. So this is CONTENTION on one gunicorn worker and one
# database file, not corruption. It is still not a minute to schedule a
# multi-minute graded run into, and 07:30 is exactly the kind of round number
# somebody picks by hand, so the guard refuses it by name rather than relying
# on nobody choosing it. The blackout is wider than the minute itself so a
# run STARTING just before the backup doesn't overlap it either.
BACKUP_BLACKOUT_START_UTC = (7, 15)     # inclusive
BACKUP_BLACKOUT_END_UTC = (7, 50)       # exclusive


def quiet_window_state(now_utc=None):
    """Is NOW inside the window where grading is allowed to START?

    Returns (allowed: bool, reason: str). The reason is always a plain
    sentence naming the actual clock, so a 200-skip in a cron log explains
    itself without anyone re-deriving the window.

    START, not duration: this is checked once, at the top of the request, and
    nothing bounds the run afterwards. A run kicked off near 07:59 can spill
    past 08:00 into the morning sends. The intended cron target is 02:15 UTC,
    the BOTTOM of the band, which leaves ~6.75h of spill headroom against the
    first morning send at 09:00 UTC and is clear of every other cron (LUP
    03:00, sender-bindings + marketing-learn 04:00, weekly-number Monday
    05:30-07:00, DB backup 07:30). Scheduling late in the band would be a
    mistake: it stacks the grader's ~8 sequential model calls onto one
    gunicorn worker next to another job, and this start check would not stop
    it. If the cron ever moves late, this needs a deadline, not a start check.

    Pure function of the clock — no env reads, no DB — so the caller owns
    the flag check and the &force=1 override.
    """
    now = now_utc or datetime.utcnow()
    hhmm = f"{now.hour:02d}:{now.minute:02d}"
    window = (f"{QUIET_WINDOW_START_HOUR_UTC:02d}:00-"
              f"{QUIET_WINDOW_END_HOUR_UTC:02d}:00 UTC")

    if not (QUIET_WINDOW_START_HOUR_UTC <= now.hour < QUIET_WINDOW_END_HOUR_UTC):
        return False, (
            f"{hhmm} UTC is inside a digest send window. Grading runs on the "
            f"web worker, so it is only allowed between {window} (the "
            f"counted-empty band across every active user's digest_time "
            f"converted to UTC, measured 2026-08-07).")

    if BACKUP_BLACKOUT_START_UTC <= (now.hour, now.minute) < BACKUP_BLACKOUT_END_UTC:
        bs = f"{BACKUP_BLACKOUT_START_UTC[0]:02d}:{BACKUP_BLACKOUT_START_UTC[1]:02d}"
        be = f"{BACKUP_BLACKOUT_END_UTC[0]:02d}:{BACKUP_BLACKOUT_END_UTC[1]:02d}"
        return False, (
            f"{hhmm} UTC overlaps the in-process SQLite backup (07:30 UTC "
            f"daily, blacked out {bs}-{be} UTC). Same process, same database "
            f"file.")

    return True, f"{hhmm} UTC is inside the quiet window ({window})."


def _known_silence_reason(u, row, today_str, db=None):
    """A user has no recent digest for a KNOWN, expected reason -- not the
    unexplained silence this report exists to catch. Founder, 2026-08-06:
    'Some of these people haven't received them for a reason' -- accounts
    still mid-onboarding, deliberately paused, or in founder-preview mode
    were being listed as staleness/action items alongside genuine breakage.

    Checked directly off the already-fetched user row (u) -- no extra query
    for pause/preview -- plus whether they have ANY digest_history row at
    all (row). Returns a short reason string, or None if this silence is
    still unexplained and should be reported as usual.

      - paused: users.pause_until is today or later (vacation pause).
      - previewing: users.preview_until is 'always' or today or later
        (founder-gated preview mode -- the digest is deliberately withheld).
      - not_yet_onboarded: no digest EVER (row is None) and
        db.household_is_onboarded(household_id) is False -- the SAME
        readiness gate the real scheduler uses (onboarding_complete=1 AND a
        connected Gmail, OR a prior send under any keying). Deliberately
        NOT a bare onboarding_complete check: that flag alone is documented
        as unreliable on its own (database.py:household_is_onboarded --
        it's only set by the /onboard/schedule POST, so a connected-but-
        mid-onboarding account, or one served through a non-form path,
        would be misjudged either direction by checking it in isolation).
        A CONNECTED, fully-onboarded account with zero digests ever is
        exactly the class of bug this report exists to catch (the Morgan
        first-digest incident) and must never be exempted here -- only the
        genuinely-not-ready-yet case is.
      - withheld_trial_expired_warned / withheld_trial_expired_not_warned
        (2026-08-07, the 11-account incident): the entitlement gate
        DELIBERATELY stopped this account's digest. Eleven of them rendered
        here as "no digest sent recently (worth checking why)" / "has never
        gotten a digest" for seven days -- one policy printed as eleven
        mysteries, which is worse than useless because it teaches the reader
        to skim the section. Gated on ENTITLEMENT_SILENCE_VISIBILITY, the
        same flag as the founder's daily roll-up, so this can never suppress
        an account the roll-up isn't naming.

        AFFIRMATIVE evidence only: an actual digest_skipped_unentitled row
        for THIS user inside the lookback window, never merely "this account
        looks unentitled". A user who is unentitled but whose silence has
        some other cause stays in the report where they belong.

        The warned/not-warned split is carried in the reason string on
        purpose: not-warned is the incident, and it is named as such in the
        roll-up. It is still exempted here because it is EXPLAINED -- this
        list is for silence with no known cause -- and because the interlock
        (ENTITLEMENT_WARN_INTERLOCK) means a never-warned account should not
        be being skipped at all.
    """
    pu = str(u.get('pause_until') or '').strip()
    if pu and pu[:10] >= today_str:
        return 'paused'
    pv = str(u.get('preview_until') or '').strip()
    if pv and (pv.lower() == 'always' or pv[:10] >= today_str):
        return 'previewing'
    if row is None and db is not None:
        hh = u.get('household_id')
        # Fail-open to "onboarded" (True) whenever this can't be verified --
        # no household_id, or a DB error -- so ambiguity never silently
        # hides a real never-sent signal. Only an AFFIRMATIVE "not ready
        # yet" answer exempts.
        onboarded = True
        if hh:
            try:
                onboarded = db.household_is_onboarded(hh)
            except Exception as e:
                print(f"[digest_qa] household_is_onboarded check failed "
                      f"(fail-open, treating as onboarded): {e}")
        if not onboarded:
            return 'not_yet_onboarded'
    entitlement_reason = _entitlement_silence_reason(u, today_str, db)
    if entitlement_reason:
        return entitlement_reason
    return None


# How far back a recorded entitlement skip still explains today's silence.
# The gate writes at most one row per account per local day, so an account it
# is actively withholding from stamps a fresh row daily; a week of grace
# covers a paused scheduler or a cron gap without letting a months-old skip
# excuse a new silence.
_ENTITLEMENT_SILENCE_LOOKBACK_DAYS = 7


def _morning_report_sending():
    """MORNING_REPORT_ENABLED — is the founder's daily email actually going
    out? Same literal read as the scheduler tick in web_server.py; there is
    no shared helper to reuse and adding one would be a third writer.

    This is a HARD PRECONDITION for the suppression below, not a nicety.
    Removing a gated account from the nightly mystery list is only safe
    because the morning roll-up names it instead. If that email is not
    sending, the suppression would delete the founder's only signal, which
    is the incident again with fewer steps. Enforcing it here makes the
    coupling true rather than asserted in a comment. Fail-open (return
    False) so any doubt keeps the account in the report."""
    try:
        v = (os.environ.get('MORNING_REPORT_ENABLED') or '').strip().lower()
        return v in ('1', 'true', 'yes', 'on')
    except Exception:                                 # noqa: BLE001 — fail-open
        return False


def _entitlement_silence_reason(u, today_str, db):
    """'withheld_trial_expired_warned' / '..._not_warned' when the
    entitlement gate is on record as having stopped THIS user's digest
    recently, else None. Gated on ENTITLEMENT_SILENCE_VISIBILITY *and*
    MORNING_REPORT_ENABLED (see above) and fully fail-open: any error,
    either flag off, missing db or missing method returns None, which keeps
    the account in the report."""
    if db is None or not u.get('id'):
        return None
    try:
        import entitlement
        if not entitlement.silence_visibility_enabled():
            return None
        if not _morning_report_sending():
            return None
        since = (datetime.strptime(today_str, '%Y-%m-%d')
                 - timedelta(days=_ENTITLEMENT_SILENCE_LOOKBACK_DAYS)
                 ).strftime('%Y-%m-%d %H:%M:%S')
        # has_quality_event_since returns None when the read itself failed --
        # only an explicit True is affirmative evidence.
        if db.has_quality_event_since(
                u['id'], entitlement.SKIP_KIND, since) is not True:
            return None
        warned, _at = entitlement.warning_evidence(
            db, u['id'], u.get('household_id'))
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[digest_qa] entitlement silence check failed "
              f"(fail-open, still reporting): {e}")
        return None
    return ('withheld_trial_expired_warned' if warned
            else 'withheld_trial_expired_not_warned')

# Sonnet 4.6 pricing (per million tokens) for the cost line.
_PRICE_IN_PER_M = 3.0
_PRICE_OUT_PER_M = 15.0
# Max findings shown per section before collapsing to "+N more" — keeps the
# email scannable for a busy reader.
_SECTION_CAP = 10
_SEVERITY_ORDER = {"catastrophic": 0, "high": 1, "medium": 2, "low": 3}


def _norm(item):
    """Dedup key for a sampled user — case-insensitive email/string."""
    return str(item).strip().lower()


def _short_user(user):
    """Show the local-part of an email so lines stay short and readable."""
    u = (user or "").strip()
    return u.split("@")[0] if "@" in u else (u or "someone")


def _sev_key(f):
    return _SEVERITY_ORDER.get(getattr(f, "severity", "medium"), 2)


def _parse_sent_at(sent_at):
    """Parse a digest_history.sent_at stamp ('YYYY-MM-DD HH:MM:SS', ISO-T,
    or date-only). Returns datetime or None — never raises."""
    s = str(sent_at or "").strip().replace("T", " ")
    for fmt, width in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16),
                       ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(s[:width], fmt)
        except ValueError:
            continue
    return None


_REPORT_DEFAULT_TIMEZONE = "America/New_York"


def _effective_report_timezone(user):
    """Return the recipient timezone used by the digest renderer."""
    return str((user or {}).get("timezone") or _REPORT_DEFAULT_TIMEZONE).strip()


def _sent_local_date(sent_at, timezone_name):
    """Parse a sent stamp and return its recipient-local date.

    Date-only stamps are already dates and are never shifted. Naive
    date-times are the stored UTC convention. An invalid recipient zone uses
    the same Eastern fallback as digest rendering.
    """
    value = str(sent_at or "").strip()
    if not value:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        # Preserve the accepted legacy shapes while allowing their UTC stamp
        # to cross a local midnight when a profile timezone is supplied.
        parsed = _parse_sent_at(value)
        if parsed is None:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_timezone.utc)
    try:
        zone = ZoneInfo((timezone_name or _REPORT_DEFAULT_TIMEZONE).strip())
    except Exception:                            # noqa: BLE001 -- fail-soft
        zone = ZoneInfo(_REPORT_DEFAULT_TIMEZONE)
    return parsed.astimezone(zone).date()


def _sent_local_iso_date(sent_at, timezone_name):
    local_date = _sent_local_date(sent_at, timezone_name)
    return local_date.isoformat() if local_date else None


def is_recent_digest(sent_at, now, max_age_hours=MAX_DIGEST_AGE_HOURS):
    """True when sent_at falls within max_age_hours of `now` (both UTC —
    digest_history.sent_at is CURRENT_TIMESTAMP). Unparseable/missing
    stamps are treated as stale: we'd rather skip a review than report on
    a digest of unknown age."""
    dt = _parse_sent_at(sent_at)
    if dt is None or now is None:
        return False
    return (now - dt) <= timedelta(hours=max_age_hours)


def digest_date_label(sent_at, timezone_name=None):
    """Human date for the report ('Jun 10'). Falls back rather than raises.

    With no timezone, retain the old UTC-shaped label for standalone callers.
    The run loop passes the recipient's effective profile timezone.
    """
    if timezone_name is None:
        dt = _parse_sent_at(sent_at)
        return dt.strftime("%b %-d") if dt else "unknown date"
    local_date = _sent_local_date(sent_at, timezone_name)
    return local_date.strftime("%b %-d") if local_date else "unknown date"


def _finding_line(f, date_by_user=None):
    """One report bullet. Stamps the sampled digest's sent date so the
    reader always knows WHICH day's digest a finding came from."""
    label = (date_by_user or {}).get((getattr(f, "user", "") or "").lower())
    stamp = f" (digest of {label})" if label else ""
    return f"  - {_short_user(f.user)}: {f.message}{stamp}"


def _render_section(findings, date_by_user=None):
    """Bullet lines for a list of findings, severity-ordered + volume-capped."""
    ordered = sorted(findings, key=_sev_key)
    lines = [_finding_line(f, date_by_user) for f in ordered[:_SECTION_CAP]]
    extra = len(ordered) - _SECTION_CAP
    if extra > 0:
        lines.append(f"  ...and {extra} more")
    return lines


def _persistable_findings(reviewed, coverage_findings):
    """Flatten a run's findings into row dicts for db.record_qa_findings.

    Mirrors build_qa_report's bucketing: per-digest findings split novel vs
    known, camp coverage its own 'known' bucket. Emits ALL of them (no cap),
    plus one extra 'most_important' marker row for the single highest-severity
    finding so the fixer agent's worklist leads with what the email spotlit.
    digest_date is the sampled digest's sent-date label. Pure; never raises."""
    rows = []
    date_by_user = {}
    for r in (reviewed or []):
        label = r.get("sent_label")
        if label and r.get("user"):
            date_by_user[str(r["user"]).lower()] = label

    def _row(f, bucket):
        user = getattr(f, "user", "") or ""
        return {
            "user_email": user,
            "bucket": bucket,
            "severity": getattr(f, "severity", None),
            "check_id": getattr(f, "check_id", None),
            "message": getattr(f, "message", ""),
            "digest_date": date_by_user.get(user.lower()),
        }

    novel, known = [], []
    for r in (reviewed or []):
        for f in (r.get("findings") or []):
            (novel if getattr(f, "bucket", "known") == "novel" else known).append(f)
    cov = list(coverage_findings or [])

    for f in novel:
        rows.append(_row(f, "novel"))
    for f in known:
        rows.append(_row(f, "known"))
    for f in cov:
        rows.append(_row(f, "known"))

    spotlight = sorted(novel + known + cov, key=_sev_key)
    if spotlight:
        rows.append(_row(spotlight[0], "most_important"))
    return rows


def _estimate_cost(token_usage):
    it = int((token_usage or {}).get("input_tokens", 0) or 0)
    ot = int((token_usage or {}).get("output_tokens", 0) or 0)
    return it / 1_000_000 * _PRICE_IN_PER_M + ot / 1_000_000 * _PRICE_OUT_PER_M


def quality_topline(gate_stats):
    """Report pre-send alert metrics without presenting them as content quality.

    X is sent minus flagged (gate ``alerted`` markers), clamped at 0. These
    are automated gate metrics for the prior day. Returns None when no stats
    are available.
    """
    if not gate_stats:
        return None
    sent = int(gate_stats.get("sent", 0) or 0)
    flagged = int(gate_stats.get("alerted", 0) or 0)
    held = int(gate_stats.get("held", 0) or 0)
    released = int(gate_stats.get("released", 0) or 0)
    clean = max(sent - flagged, 0)
    return (f"Pre-send checks: {clean} of {sent} sent digests had no "
            f"automated alert yesterday; {held} held, {released} released.")


def build_repair_queue(db, lookback_days=14):
    """The OPEN repair queue: every distinct spot-check finding from the last
    `lookback_days` that has NOT been marked repaired since it last occurred.

    Loop closure (2026-07-29): the spot-check reported nightly and persisted
    findings, but nothing tracked repair — the overnight fixer habit lapsed
    silently around Jul 22 while the readouts kept coming. The queue makes the
    lapse visible and gives any session a durable worklist. Grouping key is the
    morning report's finding fingerprint (user + date-normalized text), so the
    same issue re-flagged across nights is ONE queue entry; a repair followed
    by a NEWER occurrence re-opens automatically (a repair that didn't stick
    can't stay 'done'). Read-only; fail-soft to []."""
    try:
        from morning_report import _finding_fingerprint
        rows = db.get_recent_qa_findings(hours=int(lookback_days) * 24)
        repairs = db.get_finding_repairs(lookback_days=int(lookback_days) + 31)
    except Exception as e:                           # noqa: BLE001 — fail-soft
        print(f"[qa-repair] queue build skipped: {e}")
        return []
    _SEV_RANK = {'catastrophic': 0, 'high': 1, 'major': 1, 'medium': 2,
                 'low': 3}
    groups = {}
    for r in rows or []:
        # Business Report receipts have their own class key and approval
        # lifecycle. Keep those rows in qa_findings, but show each class once.
        if r.get('check_id') == 'business_report':
            continue
        try:
            fp = _finding_fingerprint(r)
        except Exception:                            # noqa: BLE001
            fp = ''
        if not fp:
            continue
        g = groups.setdefault(fp, {
            'fingerprint': fp,
            'user_email': r.get('user_email'),
            'message': r.get('message') or '',
            'severity': r.get('severity'),
            'nights': set(),
            'first_seen': str(r.get('created_at') or '')[:19],
            'last_seen': str(r.get('created_at') or '')[:19],
        })
        # Second precision on both engines: SQLite stores 'YYYY-MM-DD HH:MM:SS'
        # text, Postgres returns a datetime whose text carries microseconds,
        # and the repair stamp it is compared with below has none (a repair
        # logged inside the same second must still close the finding).
        ts = str(r.get('created_at') or '')[:19]
        if ts and ts < g['first_seen']:
            g['first_seen'] = ts
        if ts and ts > g['last_seen']:
            g['last_seen'] = ts
            g['message'] = r.get('message') or g['message']
        if r.get('run_date'):
            g['nights'].add(r['run_date'])
        if (_SEV_RANK.get((r.get('severity') or '').lower(), 2)
                < _SEV_RANK.get((g['severity'] or '').lower(), 2)):
            g['severity'] = r.get('severity')
    out = []
    for fp, g in groups.items():
        repaired_at = repairs.get(fp)
        if repaired_at and repaired_at >= g['last_seen']:
            continue                                 # repaired and stayed fixed
        g['nights'] = len(g['nights']) or 1
        out.append(g)
    try:
        from business_report_repairs import list_business_repair_classes
        for repair in list_business_repair_classes(db):
            if repair['status'] == 'verified':
                continue
            out.append({
                'fingerprint': repair['class_key'],
                'origin': 'business_report',
                'user_email': None,
                'message': repair['title'],
                'severity': 'high' if repair['correction_recommended'] else 'medium',
                'nights': repair['finding_count'],
                'first_seen': repair['first_seen'],
                'last_seen': repair['last_seen'],
                'status': repair['status'],
                'affected_count': repair['affected_count'],
                'finding_count': repair['finding_count'],
                'correction_recommended': repair['correction_recommended'],
                'approval_requested': bool(repair['proposal_email_id']),
                'approved': bool(repair['approval_ref']),
                'task_url': repair['task_url'],
            })
    except Exception as exc:
        print(f"[qa-repair] Business Report class read unavailable: {exc}")
    # Oldest unrepaired first: the longer it has sat, the more it owes.
    out.sort(key=lambda g: (g['first_seen'], g['user_email'] or ''))
    return out


def repair_queue_stats(db, lookback_days=14):
    """Structured repair-queue snapshot: {open_count, oldest_days,
    oldest_since, repeat_count, lookback_days}, or None when the DB can't say
    (fake QA-test DBs, read failure). Feeds BOTH the plain-English headline
    and the subject-line overdue escalation (OVERDUE_REPAIR_DAYS) — a single
    source of truth so the two never disagree about how bad the queue is.
    open_count=0 has oldest_days=None (nothing to be old)."""
    if not hasattr(db, 'get_finding_repairs'):
        return None
    try:
        queue = build_repair_queue(db, lookback_days=lookback_days)
    except Exception:                                # noqa: BLE001 — fail-soft
        return None
    if not queue:
        return {'open_count': 0, 'oldest_days': None, 'oldest_since': None,
                'repeat_count': 0, 'lookback_days': int(lookback_days)}
    oldest_since = queue[0]['first_seen'][:10]
    oldest_days = None
    try:
        from datetime import datetime as _dt
        oldest_dt = _dt.strptime(queue[0]['first_seen'][:19],
                                 '%Y-%m-%d %H:%M:%S')
        oldest_days = max((_dt.utcnow() - oldest_dt).days, 0)
    except Exception:                                # noqa: BLE001
        oldest_days = None
    repeat = sum(1 for g in queue if g['nights'] >= 3)
    return {'open_count': len(queue), 'oldest_days': oldest_days,
            'oldest_since': oldest_since, 'repeat_count': repeat,
            'lookback_days': int(lookback_days)}


def _format_repair_technical_line(stats):
    """The detail-section repair line, formatted from repair_queue_stats().
    None input -> None output (nothing rendered)."""
    if not stats:
        return None
    if not stats.get('open_count'):
        return ("Repair queue: empty - everything flagged in the last "
                f"{stats.get('lookback_days', 14)} days is repaired.")
    bits = (f"Repair queue: {stats['open_count']} open (oldest first seen "
            f"{stats.get('oldest_since') or '?'}")
    if stats.get('repeat_count'):
        bits += f"; {stats['repeat_count']} seen 3+ nights"
    bits += "). Full list + mark-repaired: /admin/qa/findings"
    return bits


def repair_queue_line(db, lookback_days=14):
    """One-line queue summary for the nightly email's detail section. None
    when the DB can't say (fake DBs, read failure) — never wrongly claims
    'empty'. Thin wrapper over repair_queue_stats for direct callers."""
    return _format_repair_technical_line(
        repair_queue_stats(db, lookback_days=lookback_days))


def _plain_repair_sentence(stats):
    """One factual sentence for the headline about open findings.

    None input -> None (the headline omits repair status entirely rather than
    guessing). Counts and ages do not prove repair progress.

    REPEAT CONTEXT (2026-07-31, founder: the nightly email "flags problems
    with no solution, causing me anxiety"): a bare open_count answers "how
    big is the pile" but not how much of it is recurring. stats['repeat_count']
    (items seen on 3 or more nights) already existed but was only ever shown in
    the technical detail line further down, never in the plain-English sentence
    a worried reader actually reads first. Surfacing it here adds that factual
    context without claiming that any item is progressing. Appended only when
    repeat_count > 0, so a fresh/all-new queue omits the recurrence clause."""
    if not stats:
        return None
    if not stats.get('open_count'):
        return "No open findings recorded."
    oc = stats['open_count']
    noun = "finding" if oc == 1 else "findings"
    verb = "remains" if oc == 1 else "remain"
    sentence = f"{oc} {noun} {verb} open."
    if stats.get('oldest_days') is not None:
        d = stats['oldest_days']
        sentence += (f" The oldest was first recorded {d} day"
                     f"{'s' if d != 1 else ''} ago.")
    rc = stats.get('repeat_count') or 0
    if rc:
        recorded_verb = "was" if rc == 1 else "were"
        sentence += (f" {rc} {recorded_verb} recorded on 3 or more nights. These "
                     "counts do not show repair progress.")
    return sentence


def digest_health_section(db, today_iso=None):
    """The daily 'digest health' vital-sign block (presend-quality §5): this week
    vs the prior week — sent / held / auto-fixed / hidden / flagged-by-type, from
    the quality-events log + digest_history. A vital sign, not a stream of
    alarms. A rising auto-fix or flag count is surfaced as a root-cause signal
    (auto-fix must never hide a worsening trend). Read-only; fail-soft to ''."""
    from datetime import datetime as _dt, timedelta as _td
    try:
        today = (_dt.strptime(today_iso, '%Y-%m-%d').date()
                 if today_iso else _dt.utcnow().date())
    except Exception:
        today = _dt.utcnow().date()
    # 7 days ending TODAY (inclusive) vs the prior 7. Upper bound is exclusive,
    # so this_e = today+1 includes today's sends.
    this_s = (today - _td(days=6)).isoformat()
    this_e = (today + _td(days=1)).isoformat()
    prior_s = (today - _td(days=13)).isoformat()
    prior_e = (today - _td(days=6)).isoformat()

    def _sent(s, e):
        try:
            with db._connection() as conn:
                return conn.execute(
                    "SELECT COUNT(*) FROM digest_history "
                    "WHERE sent_at >= ? AND sent_at < ?",
                    (s, e)).fetchone()[0]
        except Exception:
            return 0

    try:
        cur = db.quality_events_summary(this_s, this_e)
        prev = db.quality_events_summary(prior_s, prior_e)
    except Exception:
        return ''
    cur_sent, prev_sent = _sent(this_s, this_e), _sent(prior_s, prior_e)

    def _delta(c, p):
        if not c and not p:
            return ''
        d = c - p
        return f"({'+' if d >= 0 else ''}{d} vs prior week)"

    lines = [
        'DIGEST HEALTH (last 7 days)',
        f"  Sent: {cur_sent} {_delta(cur_sent, prev_sent)}".rstrip(),
        f"  Held before send: {cur['held']} {_delta(cur['held'], prev['held'])}".rstrip(),
        f"  Auto-fixed: {cur['auto_fixed']} {_delta(cur['auto_fixed'], prev['auto_fixed'])}".rstrip(),
        f"  Hidden (recoverable): {cur['hidden']} {_delta(cur['hidden'], prev['hidden'])}".rstrip(),
        f"  Flagged (sent anyway): {cur['flagged']} {_delta(cur['flagged'], prev['flagged'])}".rstrip(),
    ]
    if cur['flagged_by_type']:
        lines.append('  By type: ' + ', '.join(
            f'{t} {n}' for t, n in sorted(
                cur['flagged_by_type'].items(), key=lambda x: -x[1])))
    if cur['auto_fixed_by_type']:
        lines.append('  Fixes: ' + ', '.join(
            f'{t} {n}' for t, n in sorted(
                cur['auto_fixed_by_type'].items(), key=lambda x: -x[1])))
    if cur['auto_fixed'] > prev['auto_fixed'] or cur['flagged'] > prev['flagged']:
        lines.append('  Note: auto-fixes/flags rose vs prior week — worth a look '
                     'at the upstream cause (a fix is a patch, not a cure).')
    return '\n'.join(lines)


def _selfcheck_section_lines(regression_summary, reg_failing, reg_error):
    """The DETAILS-section "System self-checks" block.

    Three states, and the whole point of the 2026-08-07 fix is that they read
    differently from each other:
      - COULD NOT RUN (reg_error): we know nothing tonight.
      - BROKEN (a failing check that carries an error string): the check
        itself is dead, e.g. a schema rename left it on 'no such column: x'.
        This is the MORE urgent of the two failure states because a dead
        check is invisible — it reports nothing forever.
      - failing (a healthy query that returned a non-zero count): the check
        flagged possible issues for review.

    Returns a list of body lines (no trailing blank; the caller adds it).
    With QA_SELFCHECK_REPORTING_FIX off, this returns exactly the lines the
    pre-fix code produced.
    """
    lines = []
    fix_on = _selfcheck_reporting_fix_enabled()

    if fix_on and reg_error:
        lines.append("System self-checks: COULD NOT RUN. We do not know "
                     "whether anything is broken.")
        lines.append(f"  reason: {reg_error}")
        lines.append("  Nothing in this email reflects a system check "
                     "tonight - the checks never executed.")
        return lines

    total = (regression_summary or {}).get("total", 0)
    rows = (regression_summary or {}).get("failing_checks") if fix_on else None

    if rows:
        broken = [r for r in rows if (r or {}).get("error")]
        headline = f"System self-checks: {reg_failing} of {total} are failing"
        if broken:
            headline += (f", and {len(broken)} of those cannot run at all "
                         f"(dead check, not a finding).")
        else:
            headline += "."
        lines.append(headline)
        for r in rows[:_SECTION_CAP]:
            title = (r or {}).get("title") or "(untitled)"
            err = (r or {}).get("error")
            if err:
                lines.append(f"  - BROKEN, cannot run: {title} - {err}")
            else:
                lines.append(f"  - flagged possible issues ({(r or {}).get('count')}): {title}")
        extra = len(rows) - _SECTION_CAP
        if extra > 0:
            lines.append(f"  ...and {extra} more")
        return lines

    # Legacy shape: titles only. Reached when the fix is OFF, and also when
    # it is ON but the caller handed us an old-style summary (no
    # failing_checks key) — so this path must stay correct either way.
    lines.append(f"System self-checks: {reg_failing} of {total} are failing.")
    titles = (regression_summary or {}).get("failing_titles") or []
    for t in titles[:_SECTION_CAP]:
        lines.append(f"  - {t}")
    if fix_on:
        extra = len(titles) - _SECTION_CAP
        if extra > 0:
            lines.append(f"  ...and {extra} more")
    return lines


def _founder_action_items(reg_failing, novel, known, cov, stale_users,
                          repair_stats, reg_error=None, regression_summary=None):
    """The narrow set of things that need ALIX'S OWN judgment tonight, as
    opposed to the routine findings/coverage/staleness/repairs an engineering
    session reads this email and triages without her.

    Founder, 2026-07-31: "the spot check email still flags problems with no
    solution, causing me anxiety" ... "me getting an email of problems is not
    helpful." Nearly everything this report tracks (digest-quality findings,
    camp coverage gaps, repair queue counts) gets fixed by a session reading
    the email, not by Alix clicking anything. This function is the one place
    that draws the line. A founder action item is ONLY:

      (a) reg_failing > 0 -- a system self-check needs investigation. A
          non-zero count may mean the check returned matches or could not run;
          it is not proof that a product defect is present.
      (a2) reg_error -- the self-check system COULD NOT RUN AT ALL, so
          (a) is unknowable tonight. Only populated when
          QA_SELFCHECK_REPORTING_FIX is on; before that fix a total outage
          silently coerced to reg_failing=0 and produced no item at all,
          which is how "the check system is down" came to read as
          "everything passed" (see _selfcheck_reporting_fix_enabled).
      (b) any finding (novel, known, or coverage) with
          severity == 'catastrophic'.
      (c) a stale user whose last_sent is None -- never received a single
          digest (broken onboarding), as distinct from a normal account that
          used to get digests and stopped (that stays routine, Details-only).
      (d) the repair queue's oldest open item was first recorded
          OVERDUE_REPAIR_DAYS * 3 days or more ago. This age threshold needs
          attention; repeat_count alone is NOT enough on its own to count
          here.

    Everything else -- ordinary novel/known findings at any severity below
    catastrophic, camp coverage gaps, recall-missed counts, digest health
    deltas, an ordinary chronic stale account with a real last_sent date, a
    repair queue younger than the 3x threshold -- is real and tracked but is
    NOT a founder action item; it renders under DETAILS only.

    Returns a list of {'kind', 'text'} dicts, in the order above ((a)-(d)).
    'text' is a plain-English line, no jargon, no IDs. Fail-soft: a bad input
    degrades to fewer items, never raises."""
    items = []

    try:
        if int(reg_failing or 0) > 0:
            n = int(reg_failing)
            has_check_details = (isinstance(regression_summary, dict)
                                 and "failing_checks" in regression_summary)
            raw_checks = ((regression_summary or {}).get("failing_checks")
                          if has_check_details else None)
            checks = (list(raw_checks)
                      if isinstance(raw_checks, (list, tuple)) else None)
            text = (f"{n} system check{'s' if n != 1 else ''} "
                    f"{'need' if n != 1 else 'needs'} investigation")
            if checks and all(isinstance(row, dict) for row in checks):
                unable = sum(1 for row in checks if row.get("error"))
                matched = sum(1 for row in checks if not row.get("error"))
                details = []
                if unable:
                    details.append(f"{unable} could not run")
                if matched:
                    details.append(f"{matched} flagged possible issues")
                if details:
                    text += ": " + " and ".join(details)
            elif has_check_details:
                text += "; the failing checks are unclassified"
            else:
                text += "; the result details are unclassified"
            items.append({
                'kind': 'reg_failing',
                'text': text + ".",
            })
    except Exception:                                    # noqa: BLE001
        pass

    try:
        if reg_error:
            items.append({
                'kind': 'reg_unavailable',
                'text': ("The system self-checks could not run at all "
                         "tonight, so we do not know whether anything is "
                         f"broken. Reason: {reg_error}"),
            })
    except Exception:                                    # noqa: BLE001
        pass

    try:
        for f in (list(novel or []) + list(known or []) + list(cov or [])):
            if getattr(f, 'severity', None) == 'catastrophic':
                items.append({
                    'kind': 'catastrophic',
                    'text': (f"Priority finding to verify for "
                             f"{_short_user(getattr(f, 'user', ''))}: "
                             f"{getattr(f, 'message', '')}"),
                })
    except Exception:                                    # noqa: BLE001
        pass

    try:
        for s in (stale_users or []):
            # quiet_start exempts: the customer DID receive their first
            # briefing (the quiet-start email) — it just isn't a
            # digest_history row. Calling that "never gotten a digest" is
            # the amycherie738 misread (2026-08-08). They stay visible in
            # the Details staleness list, correctly labeled, not here.
            if not s.get('last_sent') and not s.get('quiet_start'):
                items.append({
                    'kind': 'never_onboarded',
                    'text': (f"No digest is recorded for "
                             f"{_short_user(s.get('user'))}. "
                             "Check delivery history."),
                })
    except Exception:                                    # noqa: BLE001
        pass

    try:
        if (repair_stats and repair_stats.get('open_count')
                and repair_stats.get('oldest_days') is not None):
            if repair_stats['oldest_days'] >= OVERDUE_REPAIR_DAYS * 3:
                items.append({
                    'kind': 'repair_stalled',
                    'text': (f"The repair queue has "
                             f"{repair_stats['open_count']} open findings; "
                             f"the oldest has been open "
                             f"{repair_stats['oldest_days']} days. "
                             "It needs investigation."),
                })
    except Exception:                                    # noqa: BLE001
        pass

    return items


def build_qa_report(date_str, reviewed, coverage_findings,
                    kids_without_camp_count, token_usage, regression_summary=None,
                    stale_users=None, gate_stats=None,
                    recall_summary=None, detected_camps_summary=None,
                    health_section='', repair_stats=None):
    """Assemble the plain-text founder QA email. Returns (subject, body).

    reviewed: [{user, item_count, findings: [Finding], sent_label?}] — gate +
              review findings per sampled digest. sent_label ('Jun 10') stamps
              every finding line with the sampled digest's sent date.
    coverage_findings: [Finding] camp_coverage_missing across the fleet.
    kids_without_camp_count: aggregate (one line, not per-kid).
    token_usage: {'input_tokens','output_tokens'} for the cost line.
    stale_users: [{user, last_sent}] — accounts whose LATEST digest is older
                 than MAX_DIGEST_AGE_HOURS (last_sent is a 'May 29' label, or
                 None when nothing was ever sent). Excluded from content
                 review; listed in their own section because "this account
                 stopped getting digests" is itself the finding.
    gate_stats:  yesterday's pre-send safety-gate outcomes
                 ({sent, alerted, held, released} from db.gate_day_stats),
                 rendered as the "Quality pass rate" topline in the detail
                 section. None (fake DBs, stats read failed) -> no topline.
    repair_stats: dict from repair_queue_stats(), or None. Feeds the plain-
                 English repair sentence in Details AND (via
                 _founder_action_items) the founder-action escalation once
                 the oldest open item hits OVERDUE_REPAIR_DAYS * 3 days.

    The email now leads with a short sample summary, an explicit statement
    that flags are possible problems to check, and any priority or technical
    review items (see _founder_action_items). Every finding, coverage gap,
    repair-queue count, health section, and stale-account list still renders
    in full under DETAILS. The summary does not claim that a finding is
    confirmed or that a repair is underway or live.
    """
    n_read = len(reviewed or [])
    stale = list(stale_users or [])
    n_with = sum(1 for r in (reviewed or []) if r.get("findings"))

    # Per-user sent-date stamps for finding lines ("(digest of Jun 10)").
    date_by_user = {}
    for r in (reviewed or []):
        label = r.get("sent_label")
        if label and r.get("user"):
            date_by_user[str(r["user"]).lower()] = label

    # Split all per-digest findings into novel vs known (camp coverage handled
    # separately below).
    novel, known = [], []
    for r in (reviewed or []):
        for f in (r.get("findings") or []):
            (novel if getattr(f, "bucket", "known") == "novel" else known).append(f)

    cov = list(coverage_findings or [])
    has_findings = bool(novel or known or cov)
    reg_failing = int((regression_summary or {}).get("failing", 0) or 0)
    # "The self-checks could not run" is its own state, never silence. OFF
    # (the default) leaves reg_error None everywhere, so every downstream
    # branch below behaves exactly as it did pre-fix.
    reg_error = None
    if _selfcheck_reporting_fix_enabled():
        reg_error = str((regression_summary or {}).get("error") or "").strip() or None

    # PROACTIVE RECALL one-liner: fleet-wide count of likely-missed emails
    # (classifier false negatives caught in our own capture_log) + camps with
    # no mail on file. It rides along when a founder-action email goes out and
    # otherwise remains available in the returned QA summary.
    rs = recall_summary or {}
    recall_missed = int(rs.get("likely_missed", 0) or 0)
    recall_camps = int(rs.get("camps_no_mail", 0) or 0)
    recall_alert = bool(recall_missed or recall_camps)

    # INBOX-DETECTED camps: gaps remain tracked in the returned QA summary and
    # ride along when a founder-action email goes out. The detected count is
    # informational.
    dcs = detected_camps_summary or {}
    detected_count = int(dcs.get("detected", 0) or 0)
    detected_gaps = int(dcs.get("gaps", 0) or 0)
    # FIX 5 (2026-07-08): dated camp logistics hidden as marketing is a
    # tracked separately because those are packing lists / bus times the family
    # needs. Surface the camp section whenever an actionable email goes out.
    dated_hidden_marketing = int(dcs.get("dated_hidden_marketing", 0) or 0)
    detected_alert = bool(detected_gaps) or dated_hidden_marketing > 0

    # --- Founder action items: the narrow "needs Alix's own judgment" set.
    # Drives BOTH the subject and the top-of-body verdict — a single source
    # so the two never disagree about whether tonight needs her. ---
    founder_items = _founder_action_items(reg_failing, novel, known, cov,
                                          stale, repair_stats,
                                          reg_error=reg_error,
                                          regression_summary=regression_summary)
    n_action = len(founder_items)

    # --- Subject ---
    # Subjects identify the kind of review without turning an automated flag
    # count into an alarm. Priority kinds remain clearly urgent.
    priority_kinds = {"catastrophic", "never_onboarded"}
    technical_kinds = {"reg_failing", "reg_unavailable", "repair_stalled"}
    action_kinds = {item.get("kind") for item in founder_items}
    if action_kinds & priority_kinds:
        subject = "Digest check: priority review needed"
    elif n_action and action_kinds <= technical_kinds:
        subject = "Digest check: technical review needed"
    else:
        subject = "Digest check: review summary"

    # --- Body ---
    cost = _estimate_cost(token_usage)
    footer = f"Checked by AI. Cost today: about ${cost:.2f}."

    topline = quality_topline(gate_stats)
    repair_line = _format_repair_technical_line(repair_stats)

    # --- Summary: concise context before the full supporting details.
    lines = [f"Digest spot-check: {date_str}", ""]
    if action_kinds & priority_kinds:
        lines.append("For you: Review the priority finding below.")
    else:
        lines.append("For you: No decision is requested in this report.")
    lines.append("")
    if not n_read:
        lines.append("No digests were reviewed in this sample.")
    else:
        lines.append(
            f"Checked: {n_read} recent digest"
            f"{'s' if n_read != 1 else ''}.")
    if n_with:
        lines.append(
            f"{n_with} sample{'s' if n_with != 1 else ''} had flags to check.")
    elif n_read:
        lines.append("No content flags in the sampled digests.")
    lines.append("Flags are possible problems to check, not confirmed errors.")
    lines.append("This checks a sample, not every family's email.")
    lines.append("Fix status: This report does not verify whether fixes are "
                 "underway or live.")
    lines.append("")
    if founder_items:
        lines.append("Needs review")
        priority_items = []
        for index, item in enumerate(founder_items):
            priority = 0 if item.get("kind") in priority_kinds else 1
            priority_items.append((priority, index, item))
        for _, _, item in sorted(priority_items):
            lines.append(f"  - {item['text']}")
    lines.append("")
    lines.append("DETAILS")
    lines.append("")

    if (not has_findings and not reg_failing and not reg_error and not stale
            and not recall_alert and not detected_alert):
        # Nothing notable beyond the verdict above — keep the detail section
        # itself minimal (the pre-rewrite "all clear" email's content), not
        # padded with sampling mechanics nobody needs to read.
        if topline:
            lines += [topline, ""]
        if repair_line:
            lines += [repair_line, ""]
        repair_sentence = _plain_repair_sentence(repair_stats)
        if repair_sentence and repair_sentence != "No open findings recorded.":
            lines += [repair_sentence, ""]
        if health_section:
            lines += [health_section, ""]
        lines.append(footer)
        return subject, "\n".join(lines)

    # Build the recall line once; retain candidate counts without calling them
    # confirmed misses.
    recall_line = None
    if recall_alert:
        bits = []
        if recall_missed:
            bits.append(f"{recall_missed} potential email gap"
                        f"{'s' if recall_missed != 1 else ''}")
        if recall_camps:
            bits.append(f"{recall_camps} camp{'s' if recall_camps != 1 else ''} "
                        "with no mail on file")
        recall_line = "Recall: " + ", ".join(bits) + "."

    if topline:
        lines += [topline, ""]
    if repair_line:
        lines += [repair_line, ""]
    repair_sentence = _plain_repair_sentence(repair_stats)
    if repair_sentence:
        lines += [repair_sentence, ""]
    if health_section:
        lines += [health_section, ""]
    sampled_result = (f"{n_with} sampled digest had content flags to check."
                      if n_with == 1 else
                      f"{n_with} sampled digests had content flags to check.")
    if not n_with:
        sampled_result = "No content flags were found in the sampled digests."
    lines.append(f"Read {n_read} digest{'s' if n_read != 1 else ''}; all sent "
                 f"within the last {MAX_DIGEST_AGE_HOURS} hours. "
                 f"{sampled_result}")
    if stale:
        lines.append(f"Skipped {len(stale)} account{'s' if len(stale) != 1 else ''} "
                     "with no digest in that window - listed at the bottom.")
    lines.append("Sampling rotates across active recipients; this report is a "
                 "bounded sample.")
    if recall_line:
        lines.append(recall_line)
        lines.append("(Proactive recall candidates need verification; see "
                     "/admin/recall/audit.)")
    lines.append("")

    # Lead with the single most important thing so a busy reader sees it first.
    spotlight = sorted(novel + known + cov, key=_sev_key)
    if spotlight:
        top = spotlight[0]
        top_label = date_by_user.get((getattr(top, "user", "") or "").lower())
        top_stamp = f" (digest of {top_label})" if top_label else ""
        lines.append(f"Top flag to check: {_short_user(top.user)}: "
                     f"{top.message}{top_stamp}")
        lines.append("")

    if novel:
        lines.append("New flags to verify (not seen before):")
        lines += _render_section(novel, date_by_user)
        lines.append("")

    if known:
        lines.append("Previously seen flags to verify:")
        lines += _render_section(known, date_by_user)
        lines.append("")

    if (cov or kids_without_camp_count or detected_count or detected_gaps
            or dated_hidden_marketing):
        lines.append("Camp / summer coverage flags:")
        if cov:
            lines += _render_section(cov)
        # INBOX-DETECTED camps — coverage monitored on REAL detection (the 99%
        # who never filled the camp field), not the empty children.camp field.
        if detected_count or detected_gaps:
            lines.append(f"  Detected camps (from inboxes): {detected_count} "
                         f"detected, {detected_gaps} with a coverage gap "
                         "(detected camp whose mail is being dropped).")
        # FIX 5 (2026-07-08): the drop-layer metric. 'detected, gaps' watched
        # detection; this watches whether dated camp logistics actually reached
        # the digest vs got hidden as marketing (the campsite-mail class) vs a
        # detected camp that minted nothing dated. Renders independent of
        # detected_count so a pure drop event still surfaces.
        dcs2 = detected_camps_summary or {}
        if any(k in dcs2 for k in (
                "dated_reached", "dated_hidden_marketing", "extracted_nothing")):
            reached = int(dcs2.get("dated_reached", 0) or 0)
            hid = int(dcs2.get("dated_hidden_marketing", 0) or 0)
            nothing = int(dcs2.get("extracted_nothing", 0) or 0)
            lines.append(
                f"  Dated camp items (last 7d): {reached} reached a digest, "
                f"{hid} hidden as marketing, "
                f"{nothing} detected camp(s) extracted nothing.")
            if hid:
                hs = dcs2.get("dated_hidden_senders") or []
                snd_str = ", ".join(
                    f"{h.get('sender')} ({h.get('n')})" for h in hs[:5])
                if snd_str:
                    lines.append(f"    hidden senders: {snd_str}")
        if detected_count or detected_gaps:
            names = (detected_camps_summary or {}).get("names_by_user") or {}
            for usr, nm in list(names.items())[:_SECTION_CAP]:
                lines.append(f"    - {_short_user(usr)}: "
                             + ", ".join(n for n in nm if n))
            if detected_gaps:
                lines.append("    (See /admin/camp-detection?user=<email> to "
                             "inspect.)")
        if kids_without_camp_count:
            lines.append(f"  ({kids_without_camp_count} kids have no camp on file, "
                         "so we couldn't check those.)")
        lines.append("")

    if reg_failing or reg_error:
        lines += _selfcheck_section_lines(regression_summary, reg_failing,
                                          reg_error)
        lines.append("")

    if stale:
        lines.append("No digest sent recently (worth checking why):")
        for s in stale[:_SECTION_CAP]:
            last = s.get("last_sent")
            qs = s.get("quiet_start")
            if last:
                detail = f"last digest {last}"
            elif qs:
                # A quiet-start briefing IS a received email — never report
                # this customer as dark. Still listed here (no FULL digest
                # yet is worth a look), but named for what it is.
                detail = (f"quiet-start briefing sent {qs}; "
                          "no full digest yet")
            else:
                detail = "never received one"
            lines.append(f"  - {_short_user(s.get('user'))}: {detail}")
        extra = len(stale) - _SECTION_CAP
        if extra > 0:
            lines.append(f"  ...and {extra} more")
        lines.append("")

    lines.append(footer)
    return subject, "\n".join(lines)


def select_sample(modified, new, tenured, n=8, quota=(3, 3, 2)):
    """Pick up to `n` digests to review, weighted toward the riskiest cohorts.

    quota = (modified, new, tenured) target per pool. Deterministic (preserves
    input order, no randomness) so a run is reproducible. Dedups across pools
    (a user in two pools is taken once, highest-priority pool first) and
    backfills from leftover candidates — priority modified > new > tenured —
    when a pool is short, so we still reach `n` when enough users exist.
    """
    pools = [list(modified or []), list(new or []), list(tenured or [])]
    seen = set()
    picked = []

    # First pass: honour each pool's quota.
    for pool, q in zip(pools, quota):
        taken = 0
        for item in pool:
            if taken >= q:
                break
            key = _norm(item)
            if key in seen:
                continue
            seen.add(key)
            picked.append(item)
            taken += 1

    # Backfill to n from anything left, in priority order.
    if len(picked) < n:
        for pool in pools:
            for item in pool:
                if len(picked) >= n:
                    break
                key = _norm(item)
                if key in seen:
                    continue
                seen.add(key)
                picked.append(item)
            if len(picked) >= n:
                break

    return picked[:n]


class _VisibleHtmlText(HTMLParser):
    """Small, conservative HTML-to-text parser for the review prompt."""

    _SKIP_TAGS = {"head", "style", "script", "title"}
    _BLOCK_TAGS = {
        "address", "article", "aside", "blockquote", "dd", "div", "dl",
        "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1",
        "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main",
        "nav", "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot",
        "th", "thead", "tr", "ul",
    }
    _VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        # convert_charrefs=True decodes entities exactly once. In particular,
        # &amp;#x27; becomes the useful diagnostic literal &#x27;.
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._stack = []
        self._pending_anchor_space = False

    @staticmethod
    def _is_hidden(attrs):
        attrs = dict(attrs)
        if "hidden" in attrs:
            return True
        style = attrs.get("style") or ""
        return bool(re.search(
            r"(?:^|;)\s*(?:display\s*:\s*none\b|"
            r"visibility\s*:\s*(?:hidden|collapse)\b)",
            style, re.IGNORECASE))

    def _ignored(self):
        return bool(self._stack and self._stack[-1][1])

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        if tag == "body":
            # HTML permits the head end tag to be omitted. A body start is
            # the browser's implied head close, so don't let a missing close
            # swallow the visible message that follows it.
            for index in range(len(self._stack) - 1, -1, -1):
                if self._stack[index][0] == "head":
                    del self._stack[index:]
                    break
        ignored = self._ignored() or tag in self._SKIP_TAGS or self._is_hidden(attrs)
        if not ignored and tag in self._BLOCK_TAGS:
            self.parts.append("\n")
            self._pending_anchor_space = False
        if tag not in self._VOID_TAGS:
            self._stack.append((tag, ignored))
        elif tag == "br" and not ignored:
            self.parts.append("\n")
            self._pending_anchor_space = False

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if (tag or "").lower() not in self._VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] != tag:
                continue
            entry = self._stack[index]
            del self._stack[index:]
            if not entry[1] and tag in self._BLOCK_TAGS:
                self.parts.append("\n")
                self._pending_anchor_space = False
            elif not entry[1] and tag == "a":
                # Separate adjacent links such as the digest's Calendar and
                # See email controls. Other inline tags may split a word.
                self._pending_anchor_space = True
            return

    def handle_data(self, data):
        if not self._ignored():
            if self._pending_anchor_space:
                # Separate adjacent controls, while keeping possessives and
                # punctuation attached to the preceding inline text.
                if data and not data[0].isspace() and data[0] not in ".,;:!?)]}%\u2019'":
                    self.parts.append(" ")
                self._pending_anchor_space = False
            self.parts.append(data)


def _html_to_text(html):
    """Return visible digest text with useful line boundaries and one decode."""
    parser = _VisibleHtmlText()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:                               # noqa: BLE001 -- fail-soft
        # HTMLParser is deliberately forgiving, but malformed input should
        # never prevent a QA report from being produced.
        pass
    text = "".join(parser.parts).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip()
             for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _is_new_signup(user, today_iso):
    """True if the user signed up within NEW_SIGNUP_DAYS of today."""
    created = (user.get("created_at") or "")[:10]
    if not created:
        return False
    try:
        c = datetime.strptime(created, "%Y-%m-%d")
        t = datetime.strptime(today_iso[:10], "%Y-%m-%d")
    except ValueError:
        return False
    return (t - c) <= timedelta(days=NEW_SIGNUP_DAYS)


def _kid_item_counts(events, actions):
    """Count digest items attributed to each kid (events + actions)."""
    counts = {}
    for it in list(events or []) + list(actions or []):
        kid = (it.get("child") or it.get("kid_name") or "").strip()
        if not kid:
            continue
        counts[kid] = counts.get(kid, 0) + 1
    return counts


def _safe(fn, default):
    """Call a DB getter, never let one bad user abort the whole run."""
    try:
        return fn()
    except Exception as e:
        print(f"[digest_qa] db read failed: {e}")
        return default


def _household_member_count(db, household_id, users):
    """Active-member count for a household (Fix 2 staleness resolution).

    Prefers db.count_household_members when present; falls back to counting the
    already-fetched active `users` list by household_id so it works with the
    fake DBs in tests and never issues a second query on the hot path. A
    household with 2+ members can cover a silent partner via its primary's send;
    a solo (1-member) household cannot. Fail-open: any error -> count from the
    in-memory list."""
    if hasattr(db, "count_household_members"):
        try:
            n = db.count_household_members(household_id)
            if n:
                return int(n)
        except Exception as e:
            print(f"[digest_qa] household count read failed (fail-open): {e}")
    return sum(1 for u in (users or [])
               if u.get("household_id") == household_id)


def run_digest_qa(db, client, send_fn, today_iso, n=8, camp_sender_domains=None,
                  regression_summary=None, now_utc=None):
    """Run the daily Digest Spot-Check and send ONE founder email.

    Reporter only: this reads sent digests and reports; it never touches the
    send pipeline. Dependency-injected (db, anthropic client, send_fn) so it's
    testable offline. `client` may be None (no API key) -> deterministic checks
    still run, AI review is skipped. Returns a summary dict.

    now_utc: reference time for the MAX_DIGEST_AGE_HOURS staleness window
    (defaults to utcnow; injectable for tests). Only users whose LATEST
    digest was sent within the window are eligible for content review —
    everyone else lands in the report's "no recent digest" section.
    """
    now = now_utc or datetime.utcnow()
    users = _safe(db.get_active_users, [])
    by_email = {(u.get("email") or "").lower(): u for u in users}

    # --- Staleness partition (Fix A, 2026-06-11) ---
    # One latest-digest read per active user. Users whose latest digest is
    # older than MAX_DIGEST_AGE_HOURS are EXCLUDED from content review (their
    # stale digest's defects are days old and often already fixed) and listed
    # as their own signal instead. The rows are kept so the review loop below
    # doesn't re-read them.
    last_row_by_email = {}   # email(lower) -> latest digest row (recent only)
    stale_candidates = []    # [(user_dict, last_sent_label|None)] — resolved below
    recent_emails = set()
    # household_id -> a recent PRIMARY member's (email, sent_label). Lets a
    # partner whose OWN user_id has no recent digest_history row count as
    # covered when the household primary sent within the window (Fix 2).
    primary_recent_by_hh = {}
    today_str = now.strftime("%Y-%m-%d")
    for u in users:
        email = (u.get("email") or "").strip()
        if not email:
            continue
        uid = u.get("id")
        hist = _safe(lambda: db.get_user_digest_history(uid, 1), [])
        row = hist[0] if hist else None
        sent_at = (row or {}).get("sent_at")
        if row and is_recent_digest(sent_at, now):
            last_row_by_email[email.lower()] = row
            recent_emails.add(email.lower())
            hh = u.get("household_id")
            role = (u.get("role") or "").strip().lower()
            if hh and role == "primary":
                primary_recent_by_hh[hh] = (
                    email, digest_date_label(
                        sent_at, _effective_report_timezone(u)))
        elif _known_silence_reason(u, row, today_str, db=db):
            # Expected silence (paused / previewing / still onboarding /
            # withheld by the entitlement gate) -- never lands in the report
            # at all, action item or Details. The gated ones are named
            # instead in the morning report's DIGESTS WITHHELD roll-up.
            continue
        else:
            # QUIET-START AWARENESS (founder, 2026-08-08: the nightly report
            # called amycherie738 "never gotten a digest" hours after we
            # emailed her the quiet-start briefing). A quiet-start send
            # deliberately writes no digest_history row, so judging "ever
            # received" off digest_history alone misreads every quiet-start
            # customer as dark. Carry the users.quiet_start_email_sent_at
            # stamp so the report can say what actually happened.
            qs_label = None
            if row is None:
                qs_at = (u.get('quiet_start_email_sent_at') or '')
                if str(qs_at).strip():
                    qs_label = digest_date_label(
                        qs_at, _effective_report_timezone(u))
            stale_candidates.append(
                (u, digest_date_label(
                    sent_at, _effective_report_timezone(u)) if row else None,
                 qs_label))

    # --- Household-aware staleness resolution (Fix 2, 2026-07-07) ---
    # A partner in a paired household doesn't have their OWN digest_history
    # rows — the household's ONE digest is recorded under the primary's
    # user_id, and the partner receives their copy as a digest_recipient. The
    # old per-user check flagged such a partner as "2 weeks silent" (the
    # karina.rousou false alarm) even though they're fully covered. Here a
    # stale-looking user is reclassified as COVERED (omitted from the report)
    # when their household PRIMARY sent within the window; only a genuine
    # silence — the primary stopped too, or a solo user — stays flagged.
    stale_users = []         # [{user, last_sent, quiet_start}] — genuine silences only
    for u, last_label, qs_label in stale_candidates:
        email = (u.get("email") or "").strip()
        hh = u.get("household_id")
        role = (u.get("role") or "").strip().lower()
        # Only a NON-primary member of a MULTI-member household can be covered
        # by someone else's send. A solo user or the primary itself must stay
        # flagged when silent.
        covered_by = None
        if hh and role != "primary":
            member_count = _household_member_count(db, hh, users)
            if member_count >= 2 and hh in primary_recent_by_hh:
                covered_by = primary_recent_by_hh[hh][0]
        if covered_by:
            # Fully covered via the household primary — omit from the report so
            # it never reads as a silence. (The partner's copy went out.)
            continue
        stale_users.append({"user": email, "last_sent": last_label,
                            "quiet_start": qs_label})

    # --- Sampling pools (recent-digest users only) ---
    new = [u["email"] for u in users
           if u.get("email") and u["email"].lower() in recent_emails
           and _is_new_signup(u, today_iso)]
    new_set = {e.lower() for e in new}
    tenured = [u["email"] for u in users
               if u.get("email") and u["email"].lower() in recent_emails
               and u["email"].lower() not in new_set]
    # "recently modified" needs a child-edit timestamp we don't track yet; the
    # backfill in select_sample fills these slots from new/tenured. (Follow-up.)
    modified = []
    sample_emails = select_sample(modified, new, tenured, n=n)

    # --- Per-digest checks + AI review on the sample ---
    reviewed = []
    usage_total = {"input_tokens": 0, "output_tokens": 0}
    for email in sample_emails:
        u = by_email.get((email or "").lower())
        if not u:
            continue
        uid = u["id"]
        row = last_row_by_email.get((email or "").lower())
        if not row:
            continue  # nothing recent actually sent to review
        html = row.get("digest_content") or ""
        if not html.strip():
            continue

        findings = []
        findings += check_clip_size(html, user=email)

        children = _safe(lambda: db.get_user_children(uid), [])
        events = _safe(lambda: db.get_week_ahead_events(uid), [])
        actions = _safe(lambda: db.get_open_action_items(uid), [])
        # Read back the letter this family actually got and ask the two
        # questions the renderer was supposed to have answered: does it
        # say anything twice, and is a to-do standing beside the event it
        # belongs to. Both fail open.
        findings += _safe(
            lambda: check_repeated_rows(html, user=email, children=children), [])
        findings += _safe(
            lambda: check_orphaned_context_rows(
                html, user=email, children=children), [])
        findings += check_uneven_distribution(
            _kid_item_counts(events, actions),
            [c.get("name") for c in children], user=email)

        if client is not None:
            # Anchor the reviewer's date arithmetic to when this digest was
            # actually SENT (a digest can be a day old when reviewed), falling
            # back to the QA run date. Without an anchor the model guessed the
            # current date and mis-flagged near dates as distant (2026-07-08:
            # 'balance due by August 1, 2026' — 24 days out — read as 'nearly a
            # year away').
            _review_today = (
                _sent_local_iso_date(
                    row.get("sent_at"), _effective_report_timezone(u))
                or today_iso)
            rf, usage = review_digest(
                client, _html_to_text(html), user=email, today=_review_today)
            findings += rf
            usage_total["input_tokens"] += usage.get("input_tokens", 0)
            usage_total["output_tokens"] += usage.get("output_tokens", 0)

        reviewed.append({"user": email, "item_count": len(events) + len(actions),
                         "findings": findings,
                         "sent_at": row.get("sent_at"),
                         "sent_label": digest_date_label(
                             row.get("sent_at"),
                             _effective_report_timezone(u))})

    # --- Fleet-wide camp coverage (once per HOUSEHOLD, not per parent) ---
    coverage = []
    kids_without_camp = 0
    seen_households = set()
    coverage_acks = set()
    if coverage_ack_enabled() and hasattr(db, 'get_coverage_acks'):
        try:
            coverage_acks = set((db.get_coverage_acks() or {}).keys())
        except Exception as e:                    # noqa: BLE001 — fail-open
            print(f"[digest_qa] coverage-ack read failed (fail-open): {e}")
    _match_fix = coverage_activity_match_fix_enabled()
    for u in users:
        hh = u.get("household_id") or u.get("id")  # dedup paired parents
        if hh in seen_households:
            continue
        seen_households.add(hh)
        uid = u.get("id")
        email = u.get("email") or ""
        children = _safe(lambda: db.get_user_children(uid), [])
        if not children:
            continue
        events = _safe(lambda: db.get_week_ahead_events(uid), [])
        actions = _safe(lambda: db.get_open_action_items(uid), [])
        coverage += check_camp_coverage(
            children, list(events) + list(actions), user=email,
            camp_sender_domains=camp_sender_domains,
            acked=coverage_acks, activity_match_fix=_match_fix)
        kids_without_camp += count_kids_without_camp(children)

    # --- PROACTIVE RECALL one-liner ---
    # Fleet-wide count of likely-missed emails (classifier false negatives in
    # our own capture_log) so a recall gap is monitored daily. Heuristic-only
    # here (no LLM, so free); deeper confirm + recover live behind
    # /admin/recall/audit. camps_no_mail reuses the coverage findings above.
    # Fail-open: fake DBs / no capture_log just mean no recall line.
    recall_summary = None
    if hasattr(db, "get_capture_log_for_user"):
        try:
            import recall_review
            likely_missed = 0
            seen_hh = set()
            for u in users:
                hh = u.get("household_id") or u.get("id")
                if hh in seen_hh:
                    continue
                seen_hh.add(hh)
                flags = _safe(
                    lambda: recall_review.review_drops(db, u.get("id"), days=7), [])
                likely_missed += len(flags)
            recall_summary = {"likely_missed": likely_missed,
                              "camps_no_mail": len(coverage)}
        except Exception as e:
            print(f"[digest_qa] recall summary failed (fail-open): {e}")

    # --- INBOX-DETECTED camp summary (2026-06-13) ---
    # Monitor coverage on REAL detection, not the empty children.camp field.
    # Counts camps we've DETECTED from families' own inboxes + how many of those
    # have a coverage gap (detected camp whose recent mail is being dropped).
    # names_by_user gives the founder the actual camp names per user. Fail-open:
    # fake DBs without the detection accessors just mean no detected-camps line.
    detected_camps_summary = None
    if hasattr(db, "get_detected_camps"):
        try:
            import recall_review as _rr
            total_detected = 0
            total_gaps = 0
            names_by_user = {}
            seen_hh = set()
            detected_roots = set()  # registrable roots of every detected camp

            def _root(dom):
                parts = (dom or "").lower().strip().rstrip(".>").split(".")
                return ".".join(parts[-2:]) if len(parts) >= 2 else (dom or "")

            for u in users:
                hh = u.get("household_id") or u.get("id")
                if hh in seen_hh:
                    continue
                seen_hh.add(hh)
                uid = u.get("id")
                cams = _safe(lambda: db.get_detected_camps(uid), [])
                if cams:
                    total_detected += len(cams)
                    names_by_user[u.get("email") or uid] = [
                        (c.get("camp_name") or c.get("domain")) for c in cams]
                    for c in cams:
                        r = _root(c.get("domain"))
                        if r:
                            detected_roots.add(r)
                gaps = _safe(lambda: _rr.detected_camp_gaps(db, uid), [])
                total_gaps += len(gaps)
            detected_camps_summary = {
                "detected": total_detected,
                "gaps": total_gaps,
                "names_by_user": names_by_user,
            }
            # FIX 5 (2026-07-08): the metric that measures the BROKEN layer.
            # 'detected, gaps' watched detection (fine); this watches the drop
            # layer — dated camp items that reached a digest vs were hidden as
            # marketing (the class campsite-mail was silently losing). 'extracted
            # nothing' = detected camps with active mail but no dated item minted
            # in the window (a signal the parser is producing nothing for a camp
            # we know the family is in). Fail-open: absent on error.
            try:
                from attribution_rules import _CAMP_PLATFORM_ROOTS as _cpr
                if hasattr(db, "camp_dated_items_health"):
                    _dh = db.camp_dated_items_health(_cpr, days=7)
                    detected_camps_summary["dated_reached"] = _dh.get("reached", 0)
                    detected_camps_summary["dated_hidden_marketing"] = \
                        _dh.get("hidden_marketing", 0)
                    detected_camps_summary["dated_hidden_senders"] = \
                        _dh.get("hidden_senders", [])
                    # Z: detected camps (by registrable root, scoped to platform
                    # roots we can measure) that produced NO dated item in the
                    # window — a camp we KNOW the family is in but from which the
                    # parser minted nothing dated.
                    _producing = {r for r in (_dh.get("dated_roots") or [])}
                    _measurable = detected_roots & set(_cpr)
                    detected_camps_summary["extracted_nothing"] = len(
                        _measurable - _producing)
            except Exception as _dhe:
                print(f"[digest_qa] dated-camp health failed (fail-open): {_dhe}")
        except Exception as e:
            print(f"[digest_qa] detected-camps summary failed (fail-open): {e}")

    # --- Yesterday's safety-gate outcomes (the "Quality pass rate" topline)
    # Fail-open: fake DBs without the accessor, or a failed read, just mean
    # no topline — never a blocked QA email.
    gate_stats = None
    if hasattr(db, "gate_day_stats"):
        try:
            yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
            gate_stats = db.gate_day_stats(yesterday)
        except Exception as e:
            print(f"[digest_qa] gate stats read failed (fail-open): {e}")

    # Daily 'digest health' vital-sign block (presend-quality §5): rides along
    # whenever the report goes out. Read-only, fail-soft.
    try:
        health = digest_health_section(db, today_iso)
    except Exception:
        health = ''
    try:
        repair_stats = repair_queue_stats(db)
    except Exception:
        repair_stats = None
    subject, body = build_qa_report(today_iso, reviewed, coverage,
                                    kids_without_camp, usage_total,
                                    regression_summary=regression_summary,
                                    stale_users=stale_users,
                                    gate_stats=gate_stats,
                                    recall_summary=recall_summary,
                                    detected_camps_summary=detected_camps_summary,
                                    health_section=health,
                                    repair_stats=repair_stats)

    # --- Persist EVERY finding (Fix 1, 2026-07-07) ---
    # The email caps DISPLAY at _SECTION_CAP; the durable worklist keeps them
    # all, so the overnight fixer agent can pull the full list via
    # /admin/qa/findings. Additive telemetry, fail-soft: a persistence error
    # never affects the send.
    if hasattr(db, "record_qa_findings"):
        try:
            db.record_qa_findings(today_iso,
                                  _persistable_findings(reviewed, coverage))
        except Exception as e:
            print(f"[digest_qa] persist findings skipped (fail-open): {e}")

    # Email only for confirmed priority customer problems. Technical findings
    # remain in the durable QA worklist and returned summary, where an
    # engineering session can act on them without sending the founder a report
    # that explicitly says no decision is requested.
    reg_failing = int((regression_summary or {}).get("failing", 0) or 0)
    # A self-check system that could not run AT ALL remains a technical item in
    # the durable report. It no longer generates founder email by itself.
    reg_error = None
    if _selfcheck_reporting_fix_enabled():
        reg_error = str((regression_summary or {}).get("error") or "").strip() or None
    novel = []
    known = []
    for row in reviewed:
        for finding in row.get("findings") or []:
            bucket = novel if getattr(finding, "bucket", "known") == "novel" else known
            bucket.append(finding)
    founder_items = _founder_action_items(
        reg_failing, novel, known, coverage, stale_users, repair_stats,
        reg_error=reg_error, regression_summary=regression_summary)
    priority_kinds = {'catastrophic', 'never_onboarded'}
    should_send = any(item.get('kind') in priority_kinds
                      for item in founder_items)
    # The morning note (founder 2026-10-15: one email, not two) carries the
    # families who never got a letter and last night's flags, so the nightly
    # email only goes out for a catastrophic finding.
    try:
        import morning_note
        if morning_note.enabled():
            import app_state
            app_state.set_json(
                'qa:never_received:%s' % today_iso,
                [s.get('user') for s in (stale_users or [])
                 if not s.get('last_sent') and not s.get('quiet_start')])
            should_send = any(item.get('kind') == 'catastrophic'
                              for item in founder_items)
    except Exception as e:                               # noqa: BLE001
        print(f"[digest_qa] morning-note handoff skipped (fail-open): {e}")
    sent = False
    if should_send:
        try:
            send_fn(subject, body)
            sent = True
        except Exception as e:
            print(f"[digest_qa] send failed: {e}")

    return {
        "reviewed": len(reviewed),
        "novel": sum(1 for r in reviewed for f in r["findings"] if f.bucket == "novel"),
        "known": sum(1 for r in reviewed for f in r["findings"] if f.bucket == "known"),
        "coverage_gaps": len(coverage),
        "kids_without_camp": kids_without_camp,
        "skipped_stale": len(stale_users),
        "recall": recall_summary,
        "detected_camps": detected_camps_summary,
        "tokens": usage_total,
        "subject": subject,
        "sent": sent,
    }
