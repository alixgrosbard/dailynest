"""
morning_report — the founder's ONE merged morning QA email.

The evening spot-check (digest_qa.run_digest_qa) still sends unchanged: it
lists the mistakes it found. Its cron fires at 23:45 UTC as of 2026-08-07 —
INSIDE the evening digest send window, which is a known defect, not the
intent; the fix (QA_QUIET_WINDOW_GUARD, default OFF, plus a hand-edit of the
Render schedule to 02:15 UTC) is documented at digest_qa.quiet_window_state
and in render.yaml. Do not restate a schedule from this docstring: it has
been wrong before, and the live value is only ever in the Render dashboard.
When that move happens the fixer's runway between the sweep and the 10:45
UTC report below drops from ~11 hours to ~8.5 — the reason the target is the
BOTTOM of the 02:00-08:00 quiet band and not the top (06:15, this fix's first
draft, would have left ~4.5h and collided with the Monday weekly-number run).
Overnight, a fixer agent repairs
what it can and logs each repair to the Notion Production Log. This module
composes the morning-after picture into a single email: what was found, what
got handled, and the short list of things only the founder can do.

Reporter only — reads state, never touches any send pipeline. Assembly is a
pure function of (db, notion client, needs-founder file) so it tests offline;
every external read fails open to a one-line note rather than blocking the
email.

Sections:
    TOPLINE          yesterday's quality pass rate + digest health deltas
                     (reused from digest_qa, not duplicated)
    DEFECT CLASSES the same findings grouped by ROOT CAUSE and ranked by
                     severity then families affected, each with the state of
                     any built-but-OFF flag that already targets it
                     (QA_CLASS_GROUPING, default OFF -> section omitted)
    FOUND LAST NIGHT the persisted QA findings from the last ~30 hours
    DIGESTS WITHHELD accounts the entitlement gate cut off, and the ones the
                     warning interlock kept sending to (flag-gated, silent
                     when the gate did nothing)
    HANDLED OVERNIGHT Production Log rows dated yesterday-or-today (Notion)
    WAITING ON YOU   the verbatim contents of docs/qa/NEEDS_FOUNDER.md
    footer           where the full detail lives
"""

import os
import re
from datetime import datetime, timedelta

# Reuse the evening report's building blocks rather than re-deriving them.
from digest_qa import quality_topline, digest_health_section, _short_user


# Where the hub-curated "only the founder can do this" list lives.
NEEDS_FOUNDER_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'docs', 'qa', 'NEEDS_FOUNDER.md')

# The repeat-offender work queue is the FINDINGS TABLE, read through
# /admin/qa/findings. It is NOT a file.
#
# Until 2026-08-10 this module appended a markdown fix brief to
# docs/qa/REPEAT_OFFENDERS.md and the Quality Fixer session brief told that
# session to work that file. The append ran inside the Render web service,
# whose filesystem is disposable except /var/data, and nothing ever committed
# the result — so the file carried its header and nothing else for its entire
# life (one commit in all of git history, zero briefs) while 300+ findings sat
# open in the database. The escalation was deleted rather than repaired: the
# findings table already IS a durable, queryable queue with per-fingerprint
# sighting history, so the markdown copy was redundant as well as lossy.
FIXER_QUEUE_URL = '/admin/qa/findings'

# Where a flag's LIVE state is authoritative. Never restate a flag's state from
# a code default; /admin/flags resolves chained gates as the running process
# sees them.
FLAGS_URL = '/admin/flags'

# A finding seen on this many DISTINCT days (this build counts as one) is a
# repeat offender: it moves out of FOUND LAST NIGHT into its own alarm section
# and earns a fix brief. Second-day sightings qualify.
_REPEAT_OFFENDER_DAYS = 2

# Number of leading significant tokens that make up a finding's signature.
_FINGERPRINT_TOKENS = 8

# Production Log data source (Chief of Staff Notion DB). Same id the logging
# protocol uses; query_database_pages takes the plain database id.
PRODUCTION_LOG_DATA_SOURCE = '1d889967-162c-40b5-9aec-e5140265dda3'

# How far back a persisted QA finding counts as "last night".
FINDINGS_WINDOW_HOURS = 30

# Max finding lines shown before collapsing to "+N more".
_FINDINGS_CAP = 12

_SEVERITY_ORDER = {'catastrophic': 0, 'high': 1, 'major': 1, 'medium': 2, 'low': 3}


def _sev_key(row):
    return _SEVERITY_ORDER.get((row.get('severity') or 'medium').lower(), 2)


# ---------------------------------------------------------------------------
# FINDING FINGERPRINTS — stable signature so the same problem re-flagged night
# after night is recognized as ONE finding, not a fresh one each morning.
# ---------------------------------------------------------------------------

# Tokens stripped out of a finding before signing it: dates, day names, numbers
# and the digest-date label vary night to night for the SAME underlying issue,
# so they must not change the fingerprint.
_DATEISH = re.compile(
    r'\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday'
    r'|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b'
    r'|\b(?:january|february|march|april|may|june|july|august|september'
    r'|october|november|december'
    r'|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b'
    r'|\b\d{1,2}[:/]\d{2}(?::\d{2})?\s*(?:am|pm)?\b'
    r'|\b\d{1,4}(?:st|nd|rd|th)?\b'
    r'|\b(?:am|pm)\b',
    re.IGNORECASE)


def _normalize_finding_text(msg):
    """Lowercase, strip dates/day-names/numbers/times/punctuation, collapse
    whitespace, and keep the first N significant tokens. Two nights' worth of
    the same finding with different date tokens normalize to the same string."""
    s = (msg or '').lower()
    s = _DATEISH.sub(' ', s)
    s = re.sub(r'[^a-z\s]+', ' ', s)          # drop punctuation + residual digits
    tokens = [t for t in s.split() if len(t) > 1]
    return ' '.join(tokens[:_FINGERPRINT_TOKENS])


def _finding_fingerprint(row):
    """Stable per-finding signature: normalized user email + normalized text.
    Empty when there's nothing to sign (no message)."""
    user = (row.get('user_email') or '').lower().strip()
    sig = _normalize_finding_text(row.get('message'))
    if not sig:
        return ''
    return f"{user}|{sig}"


def _class_fingerprint(row):
    """Signature for the DEFECT CLASS: the same normalized text as
    _finding_fingerprint with the user prefix dropped.

    One root cause hitting nine families produces nine per-user fingerprints
    and ONE class fingerprint. Blast radius is the single fact that makes a
    class obviously worth fixing, and the per-user signature structurally
    cannot express it: an unyeared "July 5" line in a camp guide that seeded a
    phantom 2027 event in nine accounts renders as nine unrelated minor
    findings, none of them urgent-looking.

    The per-user fingerprint is deliberately left exactly as it was. Sighting
    history, the age suffix and repaired-marking all key off it, and none of
    that should move.
    """
    return _normalize_finding_text(row.get('message'))


# ---------------------------------------------------------------------------
# FOUND LAST NIGHT
# ---------------------------------------------------------------------------

def _age_suffix(days):
    """'(3rd day)' style suffix for a finding seen on `days` distinct days.
    First sighting (days<=1) gets no suffix."""
    if not days or days <= 1:
        return ''
    n = int(days)
    if 10 <= n % 100 <= 20:
        ord_sfx = 'th'
    else:
        ord_sfx = {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return f" ({n}{ord_sfx} day)"


def _finding_line(row, days=None, fixed=False):
    """One plain sentence: user + message + which digest date it came from,
    plus an age suffix once the finding has been seen before, or a [FIXED since]
    disposition when a positive fix signal landed after the first sighting."""
    who = _short_user(row.get('user_email') or '')
    msg = (row.get('message') or '').strip()
    label = (row.get('digest_date') or '').strip()
    stamp = f" (digest of {label})" if label else ''
    if fixed:
        return f"  - {who}: {msg}{stamp} [FIXED since]"
    return f"  - {who}: {msg}{stamp}{_age_suffix(days)}"


def _order_findings(rows):
    """Group findings: most-important marker first, then new-class ('novel'),
    then seen-before ('known'). Within each group, worst severity leads.
    Dedups the most_important row against the group rows by (user, message) so
    the same finding isn't printed twice."""
    most, novel, known = [], [], []
    for r in (rows or []):
        b = (r.get('bucket') or 'known').lower()
        if b == 'most_important':
            most.append(r)
        elif b == 'novel':
            novel.append(r)
        else:
            known.append(r)

    def _dedup_key(r):
        return ((r.get('user_email') or '').lower(), (r.get('message') or '').strip())

    seen = {_dedup_key(r) for r in novel + known}
    most = [r for r in most if _dedup_key(r) not in seen]

    ordered = (sorted(most, key=_sev_key)
               + sorted(novel, key=_sev_key)
               + sorted(known, key=_sev_key))
    return ordered


def _fixed_lookup(fix_signals):
    """Build {user_email(lower): latest_fix_datetime} from the DB's positive
    fix-signal rows. A user's most recent admin_edit / deep_rescan / auto_fixed
    stamp is the moment we treat their items as 'worked on since'."""
    out = {}
    for r in (fix_signals or []):
        email = (r.get('user_email') or '').lower().strip()
        ts = _parse_dt(r.get('created_at'))
        if not email or ts is None:
            continue
        if email not in out or ts > out[email]:
            out[email] = ts
    return out


def _parse_dt(val):
    """Parse a sqlite-ish timestamp string into a datetime, else None."""
    if not val:
        return None
    s = str(val)[:26]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S',
                '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _annotate_findings(findings, history=None, fixed_lookup=None):
    """Attach fingerprint state to each ordered finding. Returns a list of
    (row, fp, days, fixed) tuples in display order. `history` is
    {fp: {'first_seen','days',...}} from the DB; `fixed_lookup` is
    {user_email: latest_fix_dt}. A finding is 'fixed' only when a positive fix
    signal for that user landed strictly AFTER its first sighting — a
    conservative, positive-only claim."""
    history = history or {}
    fixed_lookup = fixed_lookup or {}
    ordered = _order_findings(findings)
    out = []
    for r in ordered:
        fp = _finding_fingerprint(r)
        rec = history.get(fp) or {}
        days = int(rec.get('days', 0) or 0)
        fixed = False
        email = (r.get('user_email') or '').lower().strip()
        first_seen = _parse_dt(rec.get('first_seen'))
        fix_dt = fixed_lookup.get(email)
        if first_seen is not None and fix_dt is not None and fix_dt > first_seen:
            fixed = True
        out.append((r, fp, days, fixed))
    return out


def split_repeat_offenders(annotated):
    """Partition annotated findings into (repeat_offenders, fresh). A finding is
    a repeat offender once it's been seen on >= _REPEAT_OFFENDER_DAYS distinct
    days AND has not been marked fixed. Fixed findings never repeat-offend — the
    disposition retires them. Repeat offenders sort oldest-first (most days
    unfixed leads)."""
    repeats, fresh = [], []
    for item in annotated:
        row, fp, days, fixed = item
        if not fixed and days >= _REPEAT_OFFENDER_DAYS:
            repeats.append(item)
        else:
            fresh.append(item)
    repeats.sort(key=lambda it: -it[2])   # most days first (oldest offender)
    return repeats, fresh


def repeat_offenders_lines(repeats):
    """Render the REPEAT OFFENDERS alarm section. Empty list -> [] (section is
    omitted entirely on a clean day; its mere presence is the alarm)."""
    if not repeats:
        return []
    lines = ['REPEAT OFFENDERS - FLAGGED FOR DAYS, STILL UNFIXED']
    for row, fp, days, fixed in repeats:
        lines.append(_finding_line(row, days=days, fixed=False))
    # The section used to have an implicit destination (the markdown fix-brief
    # queue). That queue is gone, so name the real one. Gated with the rest of
    # this change so OFF stays byte-identical.
    if _class_grouping_enabled():
        lines.append(f"  Work these at {FIXER_QUEUE_URL}")
    return lines


def found_last_night_lines(fresh):
    """Render the FOUND LAST NIGHT block from the fresh (non-repeat) findings.
    `fresh` is a list of (row, fp, days, fixed) tuples. Capped at _FINDINGS_CAP
    + '...and N more'. Findings carry an age suffix once seen before and a
    [FIXED since] disposition when a positive fix signal landed."""
    if not fresh:
        return ['FOUND LAST NIGHT', '  Nothing new flagged overnight.']
    lines = ['FOUND LAST NIGHT']
    for row, fp, days, fixed in fresh[:_FINDINGS_CAP]:
        lines.append(_finding_line(row, days=days, fixed=fixed))
    extra = len(fresh) - _FINDINGS_CAP
    if extra > 0:
        lines.append(f"  ...and {extra} more")
    return lines


# ---------------------------------------------------------------------------
# DEFECT CLASSES (QA_CLASS_GROUPING, default OFF)
#
# The report's unit was always the per-family finding, so one root cause
# hitting nine families read as nine unrelated minor lines and the blast
# radius — the fact that makes a class obviously worth fixing — could not be
# expressed at all. This groups on the class signature, ranks worst-first, and
# says whether a built-but-OFF flag already covers the class.
# ---------------------------------------------------------------------------

# How many classes the section lists before collapsing to "+N more".
_CLASS_CAP = 8


def _class_grouping_enabled():
    """Default-OFF gate, read at CALL TIME so a Render env flip takes effect on
    the next report with no redeploy. OFF -> the email is byte-identical to the
    pre-change build. Fail-open to OFF: a config problem must never cost the
    founder her morning report.

    Sunset: this replaces the per-family rendering rather than sitting beside
    it. Retire the flag and make grouping unconditional once it has run 2 clean
    weeks ON and the top class in the report matches what /admin/qa/findings
    shows; the ungrouped path has no other use at that point.

    Reads os.environ directly rather than importing user_config.env_flag, and
    that is deliberate. user_config imports yaml, which is absent in the test
    environment, so the shared helper raised here and the gate fell through to
    its except branch and returned False — a flag that reports OFF no matter
    what the founder sets is the worst failure mode a flag reader has, and it
    would have shipped looking like it worked. Semantics below are identical to
    env_flag(default_on=False): ON only for {1,true,yes,on}; unset, empty or
    garbage is OFF.
    """
    return (os.environ.get('QA_CLASS_GROUPING') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')


# Class-to-flag hints: when a defect class matches one of these keyword sets,
# the report names the flag that already targets it and reports whether that
# flag is set in THIS process. This exists because of a specific, repeated
# failure: for three consecutive nights the nightly run diagnosed adult content
# attributed to a child and filed it as work to be built, while
# ACTIVITY_ROUTING_AGE_BOUND — a built, tested fix for exactly that class — sat
# dark and unmentioned. Nothing connected the finding to the fix.
#
# Only flags present in web_server._KNOWN_FLAGS are listed. Add new entries as
# flags ship; an unmapped class is reported LOUDLY rather than silently, because
# a stale map fails in the direction that hurts (it implies no fix exists).
_CLASS_FLAG_HINTS = (
    (('wrong kid', 'adult', 'women', 'attributed to', 'assigned to',
      'filed under', 'bible study', 'not a school'),
     'ACTIVITY_ROUTING_AGE_BOUND',
     'adult/community content routed onto a child'),
    (('cut off', 'truncat', 'mid-thought', 'mid-sentence', 'never finishes',
      'and then stops'),
     'AUTOFIX_TRUNCATION_HARD_ONLY',
     'text cut off mid-thought'),
    (('comma', 'jammed'),
     'HEADLINE_COMMA_FIX_ENABLED',
     'comma-jammed kid names in the headline'),
    (('repeats the title', 'title repeat', 'restates', 'appears twice',
      'same title'),
     'ROW_TITLE_ECHO_SUPPRESS',
     'a row detail line restating its own title'),
    (('grade', 'th grade', 'kindergarten'),
     'GRADE_GUARD_NAMELIST_FULL',
     'grade-mismatch attribution'),
    (('self-check', 'system check', 'checks are actually broken'),
     'QA_SELFCHECK_REPORTING_FIX',
     'self-check alarm miscounting findings as outages'),
)


def _flag_state_phrase(name):
    """Report a flag's state AS THIS PROCESS SEES IT, never from a code default.

    The morning report runs inside the web service, so os.environ here is the
    same value /admin/flags reports. Deliberately prints the raw value rather
    than an interpreted on/off, because bool and kill-switch flags read the
    same string with opposite meanings and a wrong summary is worse than none.
    """
    raw = (os.environ.get(name) or '').strip()
    if not raw:
        return f"{name} is NOT SET in this process"
    return f"{name}={raw}"


def _flag_hint_for_class(message):
    """(flag_name, description) whose keyword set matches this class, else
    (None, None). First match wins; the table is ordered most-specific first."""
    text = (message or '').lower()
    for keys, flag, desc in _CLASS_FLAG_HINTS:
        if any(k in text for k in keys):
            return flag, desc
    return None, None


def group_findings_by_class(annotated):
    """Collapse annotated (row, fp, days, fixed) tuples into defect classes.

    Ranking is SEVERITY first, blast radius second. Ranking on family count
    alone inverts the thing that matters: a fabricated date reaching three
    families outranks a cosmetic repeat reaching twelve, because the
    convergence plan treats WRONG_DATE as a same-day incident while a title
    repeat is a nuisance. Within a severity band, more families leads; then
    the longest-running class; then the text, so the order is deterministic.

    Findings already marked fixed are excluded — the disposition retires them,
    same as split_repeat_offenders.
    """
    groups = {}
    for row, fp, days, fixed in (annotated or []):
        if fixed:
            continue
        cfp = _class_fingerprint(row)
        if not cfp:
            continue
        g = groups.get(cfp)
        if g is None:
            g = {'class_fp': cfp, 'message': (row.get('message') or '').strip(),
                 'sev_rank': _sev_key(row),
                 'severity': (row.get('severity') or 'medium').lower(),
                 'families': set(), 'rows': [], 'max_days': 0}
            groups[cfp] = g
        email = (row.get('user_email') or '').lower().strip()
        if email:
            g['families'].add(email)
        g['rows'].append(row)
        g['max_days'] = max(g['max_days'], int(days or 0))
        if _sev_key(row) < g['sev_rank']:
            g['sev_rank'] = _sev_key(row)
            g['severity'] = (row.get('severity') or 'medium').lower()

    out = list(groups.values())
    for g in out:
        g['families'] = sorted(g['families'])
        g['family_count'] = len(g['families'])
    out.sort(key=lambda g: (g['sev_rank'], -g['family_count'],
                            -g['max_days'], g['message']))
    return out


def defect_class_lines(annotated):
    """Render the DEFECT CLASSES section. Empty when there is nothing unfixed.

    Leads with the single worst class and its family count, because the report
    competes with a founder's attention and a ranked list of eight reads as a
    backlog. The remaining classes follow for context, capped.
    """
    groups = group_findings_by_class(annotated)
    if not groups:
        return []

    top = groups[0]
    lines = ['DEFECT CLASSES (one root cause can hit many families)']
    lines.append(
        f"  TOP CLASS: {top['family_count']} "
        f"{'family' if top['family_count'] == 1 else 'families'} affected"
        f" - {top['message']}")

    for i, g in enumerate(groups[:_CLASS_CAP], start=1):
        who = ', '.join(_short_user(e) for e in g['families'][:3])
        extra = g['family_count'] - 3
        if extra > 0:
            who = f"{who} +{extra}"
        age = (f", seen {g['max_days']} nights" if g['max_days'] > 1 else '')
        lines.append(
            f"  {i}. [{g['severity']}] {g['family_count']} "
            f"{'family' if g['family_count'] == 1 else 'families'}{age}"
            f" - {g['message']}")
        lines.append(f"       {who}")
        flag, desc = _flag_hint_for_class(g['message'])
        if flag:
            lines.append(
                f"       Existing fix for this class ({desc}): "
                f"{_flag_state_phrase(flag)}. Check {FLAGS_URL} before "
                f"filing this as new work.")
        else:
            lines.append(
                f"       No flag mapped for this class. Check {FLAGS_URL} for a "
                f"built-but-OFF fix before filing it as new, and add the "
                f"mapping to _CLASS_FLAG_HINTS.")

    more = len(groups) - _CLASS_CAP
    if more > 0:
        lines.append(f"  ...and {more} more classes")
    lines.append(f"  Work the queue at {FIXER_QUEUE_URL}")
    return lines


# ---------------------------------------------------------------------------
# HANDLED OVERNIGHT (Notion Production Log)
# ---------------------------------------------------------------------------

def _handled_rows_from_notion(notion_client, today=None):
    """Fetch Production Log rows dated yesterday-or-today. Returns a list of
    {'what','status','commit'} dicts, newest date first. Raises on any Notion
    error so the caller can render the fail-open note."""
    today = today or datetime.utcnow().date()
    window = {today.isoformat(), (today - timedelta(days=1)).isoformat()}

    pages = notion_client.query_database_pages(PRODUCTION_LOG_DATA_SOURCE)
    out = []
    for page in (pages or []):
        props = page.get('properties', {}) or {}
        date_val = (props.get('Date') or props.get('date') or '')
        date_key = str(date_val)[:10] if date_val else ''
        if date_key not in window:
            continue
        out.append({
            'what': (page.get('title') or props.get('What') or '').strip(),
            'status': (props.get('Status') or '').strip(),
            'commit': (props.get('Commit') or '').strip(),
            'date': date_key,
        })
    out.sort(key=lambda r: r.get('date', ''), reverse=True)
    return out


def handled_overnight_lines(notion_client, today=None):
    """Render HANDLED OVERNIGHT. Fails open to a one-line note if Notion is
    unreachable or the client is None — never blocks the email."""
    if notion_client is None:
        return ['HANDLED OVERNIGHT', '  Production Log unavailable.']
    try:
        rows = _handled_rows_from_notion(notion_client, today=today)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] Production Log unavailable (fail-open): {e}")
        return ['HANDLED OVERNIGHT', '  Production Log unavailable.']

    if not rows:
        return ['HANDLED OVERNIGHT', '  Nothing logged as handled overnight.']

    lines = ['HANDLED OVERNIGHT']
    for r in rows:
        bits = [r['what'] or 'untitled']
        tail = []
        if r.get('status'):
            tail.append(r['status'])
        if r.get('commit'):
            tail.append(r['commit'])
        line = f"  - {bits[0]}"
        if tail:
            line += f" ({' / '.join(tail)})"
        lines.append(line)
    return lines


# ---------------------------------------------------------------------------
# RENDER CONTRACT (digest_lint.py shadow findings, last 24h)
# ---------------------------------------------------------------------------

def render_contract_lines(db):
    """One-line summary of the pre-send RENDER CONTRACT's last-24h shadow
    findings, so a broken assembled email surfaces to the founder daily instead
    of being hunted by hand. Reads digest_quality_events (kind='render_contract').
    A clean day reads '0 violations'. Fails open to an 'unavailable' note; never
    blocks the report."""
    if not hasattr(db, 'render_contract_events_last_24h'):
        return ['RENDER CONTRACT', '  Unavailable (no telemetry method).']
    try:
        stats = db.render_contract_events_last_24h() or {}
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] render-contract read failed (fail-open): {e}")
        return ['RENDER CONTRACT', '  Unavailable.']
    count = int(stats.get('count', 0) or 0)
    if count == 0:
        return ['RENDER CONTRACT', '  0 violations in the last 24h.']
    rules = stats.get('rules') or {}
    if rules:
        breakdown = ', '.join(f'{r} x{n}' for r, n in
                              sorted(rules.items(), key=lambda kv: (-kv[1], kv[0])))
        detail = f"  {count} digest(s) tripped the render contract: {breakdown}"
    else:
        detail = f"  {count} digest(s) tripped the render contract."
    return ['RENDER CONTRACT', detail]


# ---------------------------------------------------------------------------
# DATE CONFLICTS (event_reconcile.py, last 24h)
# ---------------------------------------------------------------------------

def date_conflict_lines(db):
    """One-line summary of "freshest source wins" date reconciliations in the
    last 24h — same-event rows that disagreed on date. 'superseded' = a fresher
    source won and the staler row was recoverably hidden; 'flagged' = a
    same-source multi-mint we only alarmed on (never auto-picked). A clean day
    reads '0 conflicts'. Fails open to an 'unavailable' note; never blocks."""
    if not hasattr(db, 'date_conflict_events_last_24h'):
        return ['DATE CONFLICTS', '  Unavailable (no telemetry method).']
    try:
        stats = db.date_conflict_events_last_24h() or {}
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] date-conflict read failed (fail-open): {e}")
        return ['DATE CONFLICTS', '  Unavailable.']
    count = int(stats.get('count', 0) or 0)
    if count == 0:
        return ['DATE CONFLICTS', '  0 conflicts in the last 24h.']
    recency = int(stats.get('recency', 0) or 0)
    flag = int(stats.get('flag_only', 0) or 0)
    detail = (f"  {count} date conflict(s) in the last 24h: "
              f"{recency} superseded by a fresher source, "
              f"{flag} same-source multi-mint(s) flagged for review.")
    return ['DATE CONFLICTS', detail]


# ---------------------------------------------------------------------------
# SCHOOL-SHAPED DROPS (capture_log dropped rows, last 24h)
# ---------------------------------------------------------------------------

# Max drop lines shown before collapsing to "+N more".
_SCHOOL_DROPS_CAP = 20


def _school_shaped_drops(db, hours=24):
    """Return the last-`hours` DROPPED capture_log rows whose sender/subject
    looks school-shaped, grouped by user, newest first within each user.

    Reuses recall_review.flag_drop / _KID_CONTEXT_RE as the school-context
    matcher (no re-implementation): a base-wide watchdog runs flag_drop with
    empty camp/kid sets, so the generic school/camp/activity vocabulary path
    (_KID_CONTEXT_RE) plus the .edu / school-domain checks do the flagging.
    Fail-open to [] — a data problem must never block the morning email.

    Returns a list of {user, gmail_id, sender, subject, tier, why}.
    """
    if not hasattr(db, 'get_dropped_capture_log_since'):
        return []
    try:
        rows = db.get_dropped_capture_log_since(hours=hours) or []
    except Exception as e:                                # noqa: BLE001 — fail-open
        print(f"[morning-report] school-drop read failed (fail-open): {e}")
        return []
    try:
        from recall_review import flag_drop
    except Exception as e:                                # noqa: BLE001 — fail-open
        print(f"[morning-report] recall_review unavailable (fail-open): {e}")
        return []
    flagged = []
    for r in rows:
        sender = r.get('sender') or ''
        subject = r.get('subject') or ''
        try:
            # Empty camp/kid sets: base-wide school-context match only.
            why = flag_drop(sender, subject, set(), set())
        except Exception:                                 # noqa: BLE001 — fail-soft
            why = None
        if not why:
            continue
        flagged.append({
            'user': r.get('user_id') or '',
            'gmail_id': r.get('gmail_id') or '',
            'sender': sender,
            'subject': subject,
            'tier': r.get('tier') or '',
            'why': why,
        })
    return flagged


def school_shaped_drops_lines(db, hours=24):
    """Render the SCHOOL-SHAPED DROPS section. This is the founder's daily
    guarantee surface: every scanner drop that LOOKS like a school email
    surfaces here within a day, so no school-shaped drop stays invisible.
    Empty (a clean day, or no telemetry method) reads 'None.'. Grouped by
    user, capped at _SCHOOL_DROPS_CAP lines with a '+N more' note."""
    header = ['SCHOOL-SHAPED DROPS (last 24h)']
    flagged = _school_shaped_drops(db, hours=hours)
    if not flagged:
        return header + ['  None.']

    # Group by user, preserving newest-first order within each group.
    by_user = {}
    for f in flagged:
        by_user.setdefault(f['user'], []).append(f)

    # HEADLINE CLARITY (2026-08-02, founder: "it should be items that are
    # filtered OUT because theyre marketing but the headline is confusing").
    # A row appearing here does NOT mean it was wrongly dropped -- it means
    # the sender/subject merely matched school/camp/activity vocabulary or a
    # .edu-style sender, which is exactly why it's worth a safety-net glance.
    # Most rows are correctly-filtered marketing (back-to-school retail sales,
    # alumni newsletters) using that same vocabulary on purpose. Only a row
    # that's ACTUALLY from a school, camp, or activity provider -- not a
    # retailer riding the same words -- is worth a second look.
    lines = list(header)
    lines.append('  These are drops that merely LOOK school/camp-related by '
                 'keyword or sender - a safety net, not a problem list. Most '
                 'are correctly-filtered marketing. Only worth a second look '
                 'if one is actually from a school, camp, or activity '
                 'provider, not a retailer.')
    shown = 0
    total = len(flagged)
    for user, items in by_user.items():
        if shown >= _SCHOOL_DROPS_CAP:
            break
        # capture_log stores user_id (not an email); show a short prefix so
        # lines stay readable and grep-able back to the scanner logs.
        label = (user[:8] if user else '') or '(unknown user)'
        lines.append(f"  {label}:")
        for it in items:
            if shown >= _SCHOOL_DROPS_CAP:
                break
            subj = (it['subject'] or '(no subject)')[:70]
            sender = (it['sender'] or '')[:50]
            tier = it['tier'] or '?'
            lines.append(f"    [{tier}] {subj} — {sender} ({it['why']})")
            shown += 1
    if total > shown:
        lines.append(f"  ...and {total - shown} more")
    return lines


# ---------------------------------------------------------------------------
# BACKUP HEALTH (backup_service.py, off-site DB backup to R2)
def _live_scan_max_fetch():
    """Same fallback logic as smart_scanner._fetch_email_metadata's local
    MAX_FETCH -- duplicated rather than imported because it is a 3-line
    env-read, not worth a cross-module call for a report-only comparison.
    Kept in sync by the shared '600' literal; if that default ever changes
    in smart_scanner.py, change it here too."""
    try:
        v = int((os.environ.get('SCAN_MAX_FETCH') or '').strip())
        if v > 0:
            return v
    except (TypeError, ValueError):
        pass
    return 600


def truncation_ceiling_lines(db, hours=24):
    """One line per account that hit the scan's fetch cap (currently 600,
    SCAN_MAX_FETCH-overridable) in the last `hours` -- the tripwire for the
    2026-08-08 email-loss class (see Production Log). A day-scan cap can
    only ever be raised to cover TODAY's known-heaviest accounts; this is
    how tomorrow's heaviest account gets caught instead of found by a
    customer. Quiet day = empty list = no section at all, same convention
    as SCHOOL-SHAPED DROPS. Fail-open: a read problem must never block the
    report."""
    if not hasattr(db, 'get_max_fetch_truncations_since'):
        return []
    try:
        rows = db.get_max_fetch_truncations_since(hours=hours) or []
    except Exception as e:                                # noqa: BLE001
        print(f"[morning-report] truncation-ceiling read failed "
              f"(fail-open): {e}")
        return []
    if not rows:
        return []
    cap = _live_scan_max_fetch()
    # One line per user, worst (highest list_total) instance in the window.
    worst = {}
    for r in rows:
        uid = r.get('user_id') or ''
        try:
            total = int(r.get('tier') or 0)
        except (TypeError, ValueError):
            total = 0
        if uid not in worst or total > worst[uid][0]:
            worst[uid] = (total, r.get('scanned_at') or '')
    lines = [f"SCAN CEILING HIT (last {hours}h, cap={cap})"]
    for uid, (total, ts) in sorted(worst.items(), key=lambda kv: -kv[1][0]):
        over = total - cap
        lines.append(
            f"  {uid[:8]} listed={total} (+{over} over cap) at {ts[:16]}")
    lines.append(
        f"  {len(worst)} account(s) hit the cap -- their scan is truncating "
        f"NOW, same class as the 2026-08-08 fix. Raise SCAN_MAX_FETCH "
        f"(Render env, no redeploy) if this keeps appearing.")
    return lines


# ---------------------------------------------------------------------------

_BACKUP_STALE_HOURS = 26


def _backup_enabled():
    return (os.environ.get('BACKUP_ENABLED', '') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def backup_health_lines(db, now=None):
    """One line on the latest off-site DB backup: its age + size, or a
    'BACKUP MISSING/FAILED' alarm when the newest SUCCESS is older than 26h.
    Only emitted when BACKUP_ENABLED is on (returns [] when off — no noise
    while the feature is dark). Fails open to an 'unavailable' note; never
    blocks the report."""
    if not _backup_enabled():
        return []
    now = now or datetime.utcnow()
    try:
        from backup_service import latest_backup_event
        event = latest_backup_event(db)
    except Exception as e:                              # noqa: BLE001 — fail-open
        print(f"[morning-report] backup read failed (fail-open): {e}")
        return ['BACKUP', '  Unavailable.']

    if not event or not (event.get('summary') or {}).get('ok'):
        return ['BACKUP', '  BACKUP MISSING/FAILED — no successful backup on '
                'record. Check /admin/backup/status.']

    created_at = event.get('created_at')
    ts = None
    if created_at:
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S',
                    '%Y-%m-%d %H:%M:%S.%f'):
            try:
                ts = datetime.strptime(str(created_at)[:26], fmt)
                break
            except ValueError:
                continue
    if ts is None:
        return ['BACKUP', '  Latest backup succeeded (timestamp unreadable).']

    age_h = (now - ts).total_seconds() / 3600.0
    mb = (event['summary'].get('bytes') or 0) / (1024 * 1024)
    if age_h > _BACKUP_STALE_HOURS:
        return ['BACKUP',
                f'  BACKUP MISSING/FAILED — newest success is {age_h:.1f}h old '
                f'(> {_BACKUP_STALE_HOURS}h). Check /admin/backup/status.']
    return ['BACKUP',
            f'  Latest backup {age_h:.1f}h ago, {mb:.1f} MB. Healthy.']


# ---------------------------------------------------------------------------
# REPORTED BY CUSTOMERS (digest_quality_events kind='user_reported', yesterday)
# ---------------------------------------------------------------------------

# Max chars of a customer's own words shown per line.
_REPORT_TEXT_CAP = 140


def reported_by_customers_lines(db, today=None):
    """One line per customer "Report a mistake" submission from YESTERDAY:
    the reporter's email + the first 140 chars of what they wrote. Omitted
    entirely (returns []) when there are none — these are real people's words,
    not a routine metric, so a clean day shows nothing rather than a '0' line.
    Fails open to a one-line note; never blocks the report."""
    if not hasattr(db, 'get_user_reported_events_for_day'):
        return []
    today = today or datetime.utcnow().date()
    yesterday = (today - timedelta(days=1)).isoformat()
    try:
        rows = db.get_user_reported_events_for_day(yesterday)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] customer reports read failed (fail-open): {e}")
        return ['REPORTED BY CUSTOMERS', '  Unavailable.']
    if not rows:
        return []

    import json as _json
    lines = ['REPORTED BY CUSTOMERS']
    for r in rows:
        who = _short_user(r.get('user_email') or '') or 'a customer'
        text = ''
        raw = r.get('detail') or ''
        try:
            parsed = _json.loads(raw) if raw else {}
            text = (parsed.get('text') or '').strip()
        except (ValueError, TypeError):
            text = str(raw).strip()
        if len(text) > _REPORT_TEXT_CAP:
            text = text[:_REPORT_TEXT_CAP].rstrip() + '...'
        lines.append(f"  - {who}: {text}")
    return lines


# ---------------------------------------------------------------------------
# DIGESTS WITHHELD — the entitlement gate's daily roll-up (2026-08-07)
#
# The gate (ENTITLEMENT_ENFORCEMENT_ENABLED) writes a digest_quality_events
# row and NOTHING ELSE when it stops a customer's digest. It ran for seven
# days across eleven accounts and nobody knew: 77 silent skips, no email to
# the founder, no email to the customer. This is the missing alert.
#
# It lives HERE, in the founder's one merged morning email, rather than in
# the evening QA send, for three reasons: this report is already a DAILY
# ROLL-UP (77 per-skip emails is the failure mode we're avoiding); it already
# reads digest_quality_events for the same window with the same fail-open
# idiom; and digest_qa's evening report is silent on a clean night and,
# per its own docstring, currently runs at a time it is not supposed to —
# an alert nobody can distinguish from an absent email is not an alert.
#
# Gated by ENTITLEMENT_SILENCE_VISIBILITY (default OFF), the SAME flag that
# teaches digest_qa about the gate, so the alert and the QA suppression can
# never be half-on: suppressing the accounts from the QA mystery list while
# the roll-up is dark would be strictly worse than today.
# ---------------------------------------------------------------------------

# Max accounts listed per group before collapsing to "+N more".
_ENTITLEMENT_LINE_CAP = 15


def entitlement_gate_state(db, today=None):
    """What the entitlement gate did in the last ~2 days, as data.

    Returns {'skipped': [...], 'overrides': [...]}, each entry
    {'email','household','warned','warned_at'} deduped to ONE per account
    (the gate already dedups to one row per account per local day; the
    two-day window can still catch the same account twice).

    Window is yesterday+today UTC, matching HANDLED OVERNIGHT: evening sends
    fire around 23:00 UTC yesterday and morning sends land after this report
    goes out, so "yesterday only" would under-report by design.

    THERE IS NO 'FIRST FIRE' SIGNAL and that is deliberate (2026-08-07). The
    first draft made the subject loud on the first day the gate ever fired.
    Two things were wrong with it. It was off by one — the count was taken
    strictly before the window's FIRST day, so yesterday's own rows did not
    count and the alarm fired two mornings running. And it was already spent:
    prod holds ~77 `digest_skipped_unentitled` rows from the incident, so the
    counter can never be zero again and the loud path was dead code the day
    it shipped. The loud signal is now the CONDITION, not the calendar: an
    account cut off with no warning on record. That is true today, it is what
    is actually wrong, and it goes quiet by itself when either the interlock
    stops the unwarned cutoffs or the customers get warned.

    Read-only, fails open to an empty state — this section can never block
    the email.
    """
    empty = {'skipped': [], 'overrides': []}
    try:
        import entitlement
        if not entitlement.silence_visibility_enabled():
            return empty
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] entitlement import failed (fail-open): {e}")
        return empty
    if not hasattr(db, 'get_quality_events_for_days'):
        return empty

    today = today or datetime.utcnow().date()
    days = [(today - timedelta(days=1)).isoformat(), today.isoformat()]
    kinds = [entitlement.SKIP_KIND, entitlement.OVERRIDE_KIND]
    try:
        rows = db.get_quality_events_for_days(days, kinds)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] entitlement events read failed "
              f"(fail-open): {e}")
        return empty
    if not rows:
        return empty

    def _household(detail):
        m = re.search(r'household=(\S+)', detail or '')
        return m.group(1) if m else ''

    buckets = {entitlement.SKIP_KIND: {}, entitlement.OVERRIDE_KIND: {}}
    for r in rows:
        bucket = buckets.get(r.get('kind'))
        if bucket is None:
            continue
        uid = r.get('user_id') or r.get('user_email') or ''
        if uid in bucket:
            continue                                  # newest row wins
        hh = _household(r.get('detail'))
        warned, warned_at = False, None
        try:
            # Pass the household — the interlock evaluates evidence over the
            # HOUSEHOLD, and calling this without one reads a different row
            # set, which would make the report disagree with the decision it
            # is reporting on. (The disagreement was safe in direction, the
            # roll-up over-reporting NEVER WARNED, but "one definition" has
            # to be true rather than nearly true.) The household is already
            # parsed out of `detail` above.
            warned, warned_at = entitlement.warning_evidence(
                db, r.get('user_id'), hh or None)
        except Exception as e:                        # noqa: BLE001 — fail-open
            print(f"[morning-report] warning-evidence read failed: {e}")
        bucket[uid] = {
            'email': r.get('user_email') or '',
            'household': hh,
            'warned': bool(warned),
            'warned_at': (warned_at or '')[:10] or None,
        }

    return {'skipped': list(buckets[entitlement.SKIP_KIND].values()),
            'overrides': list(buckets[entitlement.OVERRIDE_KIND].values())}


def entitlement_gate_lines(state):
    """Render the roll-up. Empty state renders NOTHING (a quiet day shows no
    section at all, same rule as REPORTED BY CUSTOMERS) — steady state is a
    handful of lines, not a page. Pure function of `state`."""
    state = state or {}
    skipped = state.get('skipped') or []
    overrides = state.get('overrides') or []
    if not skipped and not overrides:
        return []

    def _who(e):
        who = _short_user(e.get('email') or '') or (e.get('household')
                                                    or 'unknown account')
        return who

    lines = ['DIGESTS WITHHELD (ENTITLEMENT GATE)']
    if skipped:
        unwarned = [e for e in skipped if not e.get('warned')]
        head = (f"  {len(skipped)} account"
                f"{'s' if len(skipped) != 1 else ''} got no digest: trial "
                f"expired, no subscription.")
        lines.append(head)
        if unwarned:
            n = len(unwarned)
            lines.append(f"  {n} of them {'was' if n == 1 else 'were'} NEVER "
                         "warned (no trial-ending email on file).")
        for e in skipped[:_ENTITLEMENT_LINE_CAP]:
            note = (f"warned {e['warned_at']}" if e.get('warned_at')
                    else ('warned' if e.get('warned') else 'NEVER WARNED'))
            lines.append(f"  - {_who(e)}: withheld, trial expired, {note}")
        if len(skipped) > _ENTITLEMENT_LINE_CAP:
            lines.append(f"  ...and {len(skipped) - _ENTITLEMENT_LINE_CAP} more.")
    if overrides:
        lines.append(f"  Sent anyway (interlock): {len(overrides)} account"
                     f"{'s' if len(overrides) != 1 else ''} the gate would "
                     "have cut off with no warning first.")
        for e in overrides[:_ENTITLEMENT_LINE_CAP]:
            lines.append(f"  - {_who(e)}: unentitled, never warned, kept sending")
        if len(overrides) > _ENTITLEMENT_LINE_CAP:
            lines.append(f"  ...and {len(overrides) - _ENTITLEMENT_LINE_CAP} more.")
    return lines


# ---------------------------------------------------------------------------
# WAITING ON YOU (docs/qa/NEEDS_FOUNDER.md)
# ---------------------------------------------------------------------------

def _read_needs_founder(path=None):
    """Return the top-level '- ' items from the needs-founder markdown file.
    Missing or empty file -> empty list. Never raises."""
    path = path or NEEDS_FOUNDER_PATH
    try:
        with open(path, 'r', encoding='utf-8') as f:
            text = f.read()
    except (OSError, IOError):
        return []
    items = []
    for raw in text.split('\n'):
        line = raw.rstrip()
        # Top-level bullets only (no leading whitespace before the dash).
        if line.startswith('- '):
            item = line[2:].strip()
            if item:
                items.append(item)
    return items


def waiting_on_you_lines(path=None):
    items = _read_needs_founder(path)
    if not items:
        return ['WAITING ON YOU', '  Nothing needs you today.']
    return ['WAITING ON YOU'] + [f"  - {it}" for it in items]


# ---------------------------------------------------------------------------
# ASSEMBLY
# ---------------------------------------------------------------------------

def build_morning_report(db, notion_client=None, today_iso=None,
                         needs_founder_path=None, repeat_offenders_path=None):
    """Assemble the merged morning QA email. Returns (subject, html, text).

    db            — Database (read-only for reads; ONE append when a finding is
                    seen — records a fingerprint sighting so age + repeat-offender
                    escalation work. That write is fail-soft.).
    notion_client — a notion_api.NotionClient (or compatible). None or any
                    Notion error degrades the HANDLED section to a one-line
                    note; the rest of the email is unaffected.
    today_iso     — 'YYYY-MM-DD' anchor (defaults to utcnow); the HANDLED
                    window is today + yesterday.
    needs_founder_path — override for tests.
    repeat_offenders_path — DEPRECATED, accepted and ignored. The markdown
        fix-brief queue it pointed at was deleted 2026-08-10 (see
        FIXER_QUEUE_URL); the parameter is retained only so existing callers
        and tests keep working. Nothing is written to it.

    Every read fails open. This function never raises on a data problem —
    worst case a section reads as unavailable.
    """
    today_iso = today_iso or datetime.utcnow().strftime('%Y-%m-%d')
    try:
        today = datetime.strptime(today_iso, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        today = datetime.utcnow().date()

    # --- TOPLINE: quality pass rate (yesterday's gate stats) ---
    topline = None
    if hasattr(db, 'gate_day_stats'):
        try:
            yesterday = (today - timedelta(days=1)).isoformat()
            topline = quality_topline(db.gate_day_stats(yesterday))
        except Exception as e:                        # noqa: BLE001 — fail-open
            print(f"[morning-report] gate stats read failed (fail-open): {e}")

    # --- TOPLINE: digest health deltas ---
    try:
        health = digest_health_section(db, today_iso)
    except Exception:                                 # noqa: BLE001 — fail-soft
        health = ''

    # --- FOUND LAST NIGHT + REPEAT OFFENDERS (fingerprint loop closure) ---
    try:
        findings = db.get_recent_qa_findings(FINDINGS_WINDOW_HOURS)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] findings read failed (fail-open): {e}")
        findings = []

    # Stamp today's sighting for each finding (idempotent per fingerprint per
    # UTC day), then read back the full sighting history + positive fix signals
    # so each finding can be aged and dispositioned. Every step fails soft.
    fingerprints = {}
    for r in findings:
        fp = _finding_fingerprint(r)
        if fp:
            fingerprints[fp] = r
    if hasattr(db, 'record_finding_sighting'):
        for fp, r in fingerprints.items():
            try:
                db.record_finding_sighting(
                    fp, user_email=r.get('user_email'),
                    text=r.get('message'), digest_date=r.get('digest_date'),
                    run_date=r.get('run_date'))
            except Exception as e:                    # noqa: BLE001 — fail-soft
                print(f"[morning-report] sighting record skipped: {e}")

    history = {}
    if hasattr(db, 'get_finding_sighting_history'):
        try:
            history = db.get_finding_sighting_history(list(fingerprints)) or {}
        except Exception as e:                        # noqa: BLE001 — fail-open
            print(f"[morning-report] sighting history read failed: {e}")
    fix_signals = []
    if hasattr(db, 'finding_fix_signals_since'):
        try:
            fix_signals = db.finding_fix_signals_since() or []
        except Exception as e:                        # noqa: BLE001 — fail-open
            print(f"[morning-report] fix-signal read failed: {e}")

    annotated = _annotate_findings(findings, history=history,
                                   fixed_lookup=_fixed_lookup(fix_signals))
    repeats, fresh = split_repeat_offenders(annotated)
    repeat_lines = repeat_offenders_lines(repeats)
    found_lines = found_last_night_lines(fresh)

    # Defect classes, ranked by severity then blast radius. Flag-gated; OFF
    # yields [] so the email is byte-identical to the pre-change build. There
    # is no fix-brief escalation any more: the findings table IS the queue (see
    # FIXER_QUEUE_URL above for why the markdown copy was deleted).
    class_lines = []
    if _class_grouping_enabled():
        try:
            class_lines = defect_class_lines(annotated)
        except Exception as e:                        # noqa: BLE001 — fail-open
            print(f"[morning-report] class grouping skipped (fail-open): {e}")
            class_lines = []

    # --- RENDER CONTRACT (pre-send lint, last 24h shadow findings) ---
    contract_lines = render_contract_lines(db)

    # --- DATE CONFLICTS (freshest-source-wins reconciles, last 24h) ---
    conflict_lines = date_conflict_lines(db)

    # --- SCHOOL-SHAPED DROPS (scanner drops that look like school mail, 24h) ---
    try:
        school_drop_lines = school_shaped_drops_lines(db)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] school-drops section failed (fail-open): {e}")
        school_drop_lines = ['SCHOOL-SHAPED DROPS (last 24h)', '  None.']

    # --- BACKUP HEALTH (off-site DB backup; silent when BACKUP_ENABLED off) ---
    try:
        backup_lines = backup_health_lines(db)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] backup section failed (fail-open): {e}")
        backup_lines = []

    # --- SCAN CEILING (2026-08-08 tripwire; silent unless some account
    #     truncates at the live cap) ---
    try:
        ceiling_lines = truncation_ceiling_lines(db)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] scan-ceiling section failed (fail-open): {e}")
        ceiling_lines = []

    # --- HANDLED OVERNIGHT ---
    handled_lines = handled_overnight_lines(notion_client, today=today)

    # --- REPORTED BY CUSTOMERS (yesterday's "Report a mistake" submissions) ---
    try:
        reported_lines = reported_by_customers_lines(db, today=today)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] customer-reports section failed (fail-open): {e}")
        reported_lines = []

    # --- DIGESTS WITHHELD (entitlement gate; silent unless the flag is on
    #     AND the gate actually did something) ---
    try:
        gate_state = entitlement_gate_state(db, today=today)
        gate_lines = entitlement_gate_lines(gate_state)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] entitlement section failed (fail-open): {e}")
        gate_state, gate_lines = {}, []

    # --- WAITING ON YOU ---
    waiting_lines = waiting_on_you_lines(needs_founder_path)

    # --- Subject ---
    n_found = len(fresh)
    n_repeat = len(repeats)
    n_waiting = len(_read_needs_founder(needs_founder_path))
    if n_repeat:
        subj_lead = f"{n_repeat} repeat offender" + ('s' if n_repeat != 1 else '')
        if n_found:
            subj_lead += f", {n_found} found"
    elif n_found:
        subj_lead = f"{n_found} found"
    else:
        subj_lead = "all clear"
    subject = f"Morning QA - {subj_lead}, {n_waiting} waiting on you ({today_iso})"

    # ONE entitlement condition is loud enough to take the subject line: a
    # customer cut off with NO warning on record. Not "the gate fired" (that
    # is policy working, and it gets a body section); not "the first time the
    # gate ever fired" (prod already holds ~77 of those rows from the
    # incident, so that alarm was spent before it shipped — see
    # entitlement_gate_state). This one is true right now, names the actual
    # defect, and goes quiet by itself the moment the interlock is on or the
    # customers have been warned. It repeats daily until then, deliberately:
    # same pressure model as the regression-checks cron.
    n_unwarned = len([e for e in ((gate_state or {}).get('skipped') or [])
                      if not e.get('warned')])
    if n_unwarned:
        subject = (f"Morning QA - {n_unwarned} customer"
                   f"{'s' if n_unwarned != 1 else ''} cut off with no warning "
                   f"({today_iso})")

    # --- Text body ---
    blocks = [f"Morning QA report - {today_iso}", ""]
    # REPEAT OFFENDERS sits ABOVE everything when non-empty — its presence is
    # the alarm that the loop hasn't closed.
    if repeat_lines:
        blocks += repeat_lines + [""]
    # DEFECT CLASSES sits directly under the alarm and above the numbers: it is
    # what to work today, and its whole value is being read before the reader
    # reaches a list of individual findings. Empty (flag OFF) -> nothing added.
    if class_lines:
        blocks += class_lines + [""]
    if topline:
        blocks += [topline, ""]
    if health:
        blocks += [health, ""]
    blocks += found_lines + [""]
    blocks += contract_lines + [""]
    blocks += conflict_lines + [""]
    blocks += school_drop_lines + [""]
    if backup_lines:
        blocks += backup_lines + [""]
    if ceiling_lines:
        blocks += ceiling_lines + [""]
    if gate_lines:
        blocks += gate_lines + [""]
    blocks += handled_lines + [""]
    if reported_lines:
        blocks += reported_lines + [""]
    blocks += waiting_lines + [""]
    blocks.append("Full detail lives in the Production Log and "
                  "/admin/regression-checks.")
    text = "\n".join(blocks)

    html = _render_html(text)
    return subject, html, text


# ---------------------------------------------------------------------------
# HTML shell — plain ops email, branded shell consistent with notifications.py
# ---------------------------------------------------------------------------

def _render_html(text):
    """Wrap the plain-text report in the same minimal branded shell the other
    founder ops emails use (Nunito, cream page, white card). Section headers
    (ALL-CAPS lines) are bolded; everything else is left as-is. No marketing
    voice, no color pills — this is an ops email."""
    import html as _html

    lines = text.split('\n')
    rendered = []
    for line in lines:
        stripped = line.strip()
        esc = _html.escape(line)
        # Bold the ALL-CAPS section headers and the report title line.
        is_header = (stripped and stripped == stripped.upper()
                     and any(c.isalpha() for c in stripped)
                     and not stripped.startswith('-'))
        is_title = stripped.startswith('Morning QA report')
        if is_header or is_title:
            rendered.append(
                f'<div style="font-weight:800;color:#1A1A1F;'
                f'margin-top:16px;">{esc}</div>')
        elif not stripped:
            rendered.append('<div style="height:8px;"></div>')
        else:
            # Preserve leading spaces for the indented bullets.
            esc = esc.replace('  ', '&nbsp;&nbsp;')
            rendered.append(
                f'<div style="color:#33322E;white-space:pre-wrap;">{esc}</div>')
    body = '\n'.join(rendered)

    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">'
        '</head>'
        '<body style="margin:0;padding:0;background:#FDF8F3;">'
        '<div style="max-width:640px;margin:0 auto;padding:24px;">'
        '<div style="background:#FFFFFF;border:1px solid #E4DCD0;'
        'border-radius:14px;padding:24px 28px;'
        'font-family:\'Nunito\',-apple-system,BlinkMacSystemFont,sans-serif;'
        'font-size:15px;line-height:1.55;color:#33322E;">'
        f'{body}'
        '</div></div></body></html>'
    )
