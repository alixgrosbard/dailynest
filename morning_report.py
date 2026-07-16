"""
morning_report — the founder's ONE merged morning QA email.

The evening spot-check (digest_qa.run_digest_qa, 23:45 UTC) still sends
unchanged: it lists the mistakes it found. Overnight, a fixer agent repairs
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
    FOUND LAST NIGHT the persisted QA findings from the last ~30 hours
    HANDLED OVERNIGHT Production Log rows dated yesterday-or-today (Notion)
    WAITING ON YOU   the verbatim contents of docs/qa/NEEDS_FOUNDER.md
    footer           where the full detail lives
"""

import os
from datetime import datetime, timedelta

# Reuse the evening report's building blocks rather than re-deriving them.
from digest_qa import quality_topline, digest_health_section, _short_user


# Where the hub-curated "only the founder can do this" list lives.
NEEDS_FOUNDER_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'docs', 'qa', 'NEEDS_FOUNDER.md')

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
# FOUND LAST NIGHT
# ---------------------------------------------------------------------------

def _finding_line(row):
    """One plain sentence: user + message + which digest date it came from."""
    who = _short_user(row.get('user_email') or '')
    msg = (row.get('message') or '').strip()
    label = (row.get('digest_date') or '').strip()
    stamp = f" (digest of {label})" if label else ''
    return f"  - {who}: {msg}{stamp}"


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


def found_last_night_lines(findings):
    """Render the FOUND LAST NIGHT block. Capped at _FINDINGS_CAP + '+N more'."""
    ordered = _order_findings(findings)
    if not ordered:
        return ['FOUND LAST NIGHT', '  Nothing new flagged overnight.']
    lines = ['FOUND LAST NIGHT']
    for r in ordered[:_FINDINGS_CAP]:
        lines.append(_finding_line(r))
    extra = len(ordered) - _FINDINGS_CAP
    if extra > 0:
        lines.append(f"  ...and {extra} more")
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
# BACKUP HEALTH (backup_service.py, off-site DB backup to R2)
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
                         needs_founder_path=None):
    """Assemble the merged morning QA email. Returns (subject, html, text).

    db            — Database (read-only here).
    notion_client — a notion_api.NotionClient (or compatible). None or any
                    Notion error degrades the HANDLED section to a one-line
                    note; the rest of the email is unaffected.
    today_iso     — 'YYYY-MM-DD' anchor (defaults to utcnow); the HANDLED
                    window is today + yesterday.
    needs_founder_path — override for tests.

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

    # --- FOUND LAST NIGHT ---
    try:
        findings = db.get_recent_qa_findings(FINDINGS_WINDOW_HOURS)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] findings read failed (fail-open): {e}")
        findings = []
    found_lines = found_last_night_lines(findings)

    # --- RENDER CONTRACT (pre-send lint, last 24h shadow findings) ---
    contract_lines = render_contract_lines(db)

    # --- DATE CONFLICTS (freshest-source-wins reconciles, last 24h) ---
    conflict_lines = date_conflict_lines(db)

    # --- BACKUP HEALTH (off-site DB backup; silent when BACKUP_ENABLED off) ---
    try:
        backup_lines = backup_health_lines(db)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] backup section failed (fail-open): {e}")
        backup_lines = []

    # --- HANDLED OVERNIGHT ---
    handled_lines = handled_overnight_lines(notion_client, today=today)

    # --- REPORTED BY CUSTOMERS (yesterday's "Report a mistake" submissions) ---
    try:
        reported_lines = reported_by_customers_lines(db, today=today)
    except Exception as e:                            # noqa: BLE001 — fail-open
        print(f"[morning-report] customer-reports section failed (fail-open): {e}")
        reported_lines = []

    # --- WAITING ON YOU ---
    waiting_lines = waiting_on_you_lines(needs_founder_path)

    # --- Subject ---
    n_found = len(_order_findings(findings))
    n_waiting = len(_read_needs_founder(needs_founder_path))
    if n_found:
        subj_lead = f"{n_found} found"
    else:
        subj_lead = "all clear"
    subject = f"Morning QA - {subj_lead}, {n_waiting} waiting on you ({today_iso})"

    # --- Text body ---
    blocks = [f"Morning QA report - {today_iso}", ""]
    if topline:
        blocks += [topline, ""]
    if health:
        blocks += [health, ""]
    blocks += found_lines + [""]
    blocks += contract_lines + [""]
    blocks += conflict_lines + [""]
    if backup_lines:
        blocks += backup_lines + [""]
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
