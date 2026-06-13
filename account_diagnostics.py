"""Account diagnostics — deploy-triggered failure-trail emails to the founder.

heather.carraway has received no digest since May 29 and Claude has no prod
DB/admin access (deliberately). This module rides the same deploy-triggered
lane as code_test_sends.py: queue an entry in DIAGNOSTIC_QUEUE, push, and
the next boot gathers a READ-ONLY failure trail for that account and emails
it to the founder ("Account diagnostic: <email>") exactly once, with a
plain-language verdict line at the top.

Safety:
- Read-only against the DB (SELECTs only). NEVER reads token values — only
  whether a user_tokens row exists and its updated_at.
- Exactly-once via the same durable claim table as code test sends
  (code_test_sends, INSERT OR IGNORE on the primary key), namespaced with a
  'diag:' key prefix so the two lanes can't collide.
- If the queued email isn't a user, common variants are tried (swapped
  first/last around the dot, dots removed); when nothing matches the email
  reports "user not found" with the variants tried, rather than guessing.
- Fail-open everywhere; runs in a daemon thread at boot; a failure logs and
  never affects serving.
"""

from __future__ import annotations

import sqlite3

# Queue entries: (diag_key, email). diag_key must be globally unique forever
# (date + sequence letter by convention); it's stored claimed as
# 'diag:<diag_key>'. Processed entries can be pruned later; leaving them is
# harmless (claims are durable).
DIAGNOSTIC_QUEUE = (
    ('heather-2026-06-11-a', 'carraway.heather@gmail.com'),
)

# Preview probes — the LOUD diagnostic for the extract-powered NEW preview
# (radar_preview). Same exactly-once boot lane, but instead of a read-only
# trail it RUNS run_preview with send=True and a trace list, capturing every
# stage checkpoint + every swallowed exception (full tracebacks) into a
# report emailed to the founder ("Preview probe: <email>"). If the preview
# works, that run's send IS the preview email (no double-send) and the
# report says SUCCESS with the brief subject/bytes. Claim re-arm for the
# burned v1 migration keys lives in radar_preview._migration_claim_key and
# fires automatically inside this run when applicable.
PREVIEW_PROBE_QUEUE = (
    # 2026-06-12 silent boot-send failure (founder-2026-06-12-c ran, OLD
    # digest arrived, NEW preview never did; all errors were swallowed by
    # fail-open prints nobody can read).
    ('preview-probe-2026-06-12-a', 'alixgrosbard@gmail.com'),
    # Stage 0 validation-send verification (pairs with TEST_SEND_QUEUE
    # founder-2026-06-13-a): the SUCCESS line + stage checkpoints land in
    # her inbox alongside the send — the "tested and ready" evidence. The
    # per-day send claim in run_preview means whichever lane reaches the
    # send first delivers the ONE NEW email; the other reports the
    # deferral instead of duplicating it.
    ('preview-probe-2026-06-13-a', 'alixgrosbard@gmail.com'),
)

# users-row fields safe + useful to surface. NEVER widen this to a SELECT *
# dump — the whitelist is the no-secrets guarantee for the users section.
_USER_FIELDS = (
    'id', 'email', 'display_name', 'created_at', 'last_login', 'is_active',
    'onboarding_complete', 'digest_time', 'digest_frequency', 'digest_days',
    'timezone', 'household_id', 'role', 'grandfathered', 'trial_ends_at',
)


def _rows(db, sql, params=()):
    """Read-only SELECT helper returning a list of dicts."""
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _email_variants(email: str) -> list:
    """Common misremembered-address variants for a gmail-style local part:
    swapped around the dot, and dots removed (both orders)."""
    norm = (email or '').lower().strip()
    local, _, domain = norm.partition('@')
    out = []
    parts = local.split('.')
    if len(parts) == 2:
        out.append(f'{parts[1]}.{parts[0]}@{domain}')
        out.append(f'{parts[0]}{parts[1]}@{domain}')
        out.append(f'{parts[1]}{parts[0]}@{domain}')
    elif '.' in local:
        out.append(local.replace('.', '') + '@' + domain)
    return [v for v in dict.fromkeys(out) if v != norm]


def _find_user(db, email: str):
    """(user_dict_or_None, matched_email_or_None, variants_tried)."""
    norm = (email or '').lower().strip()
    user = db.get_user_by_email(norm)
    if user:
        return user, norm, []
    tried = _email_variants(norm)
    for v in tried:
        user = db.get_user_by_email(v)
        if user:
            return user, v, tried
    return None, None, tried


def gather_account_diagnostic(db, email: str) -> dict:
    """Read-only failure trail for one account. Returns a dict with a
    plain-language 'verdict' plus the raw trail sections."""
    diag = {
        'queried_email': (email or '').lower().strip(),
        'user_found': False,
        'matched_email': None,
        'variants_tried': [],
        'user': {},
        'household': {},
        'jobs': [],
        'last_digest_sent_at': None,
        'token_row_exists': False,
        'token_updated_at': None,
        'processed_30d': None,
        'verdict': '',
    }
    user, matched, tried = _find_user(db, email)
    diag['variants_tried'] = tried
    if not user:
        diag['verdict'] = (
            f"User not found: no account matches {diag['queried_email']}"
            + (f" (also tried: {', '.join(tried)})" if tried else "")
            + ". Check the address before digging further."
        )
        return diag

    diag['user_found'] = True
    diag['matched_email'] = matched
    diag['user'] = {k: user.get(k) for k in _USER_FIELDS if k in user}
    uid = user['id']

    # Household schedule — the scheduler's source of truth (the households
    # row, not users; see household_schedule_source_of_truth).
    hh_id = user.get('household_id')
    if hh_id:
        hh = _rows(db,
                   "SELECT digest_time, timezone, digest_frequency, "
                   "digest_days, is_active FROM households WHERE id = ?",
                   (hh_id,))
        if hh:
            diag['household'] = hh[0]

    diag['jobs'] = _rows(db,
                         "SELECT status, error, trigger_source, created_at, "
                         "completed_at FROM digest_jobs WHERE user_id = ? "
                         "ORDER BY created_at DESC, rowid DESC LIMIT 10",
                         (uid,))
    last_hist = _rows(db,
                      "SELECT sent_at FROM digest_history WHERE user_id = ? "
                      "ORDER BY sent_at DESC LIMIT 1", (uid,))
    diag['last_digest_sent_at'] = last_hist[0]['sent_at'] if last_hist else None

    # Token EXISTENCE only — never select token columns.
    tok = _rows(db, "SELECT updated_at FROM user_tokens WHERE user_id = ?",
                (uid,))
    diag['token_row_exists'] = bool(tok)
    diag['token_updated_at'] = tok[0]['updated_at'] if tok else None

    cnt = _rows(db,
                "SELECT COUNT(*) AS n FROM processed_emails WHERE user_id = ? "
                "AND processed_at >= datetime('now', '-30 days')", (uid,))
    diag['processed_30d'] = cnt[0]['n'] if cnt else 0

    diag['verdict'] = _verdict(diag)
    return diag


def _verdict(diag: dict) -> str:
    """One plain-language line saying what's wrong (or that nothing is)."""
    user = diag['user']
    jobs = diag['jobs']
    last_sent = diag['last_digest_sent_at']
    if not user.get('is_active'):
        return ("The account is marked inactive (is_active=0), so the "
                "scheduler skips it entirely. Last digest recorded: "
                f"{last_sent or 'never'}.")
    hh = diag.get('household') or {}
    if hh and not hh.get('is_active'):
        return ("The HOUSEHOLD is marked inactive (households.is_active=0), "
                "so the scheduler skips it. Last digest recorded: "
                f"{last_sent or 'never'}.")
    if not jobs:
        return ("No digest jobs have even been attempted — the scheduler "
                "isn't picking her up. Check the schedule fields and the "
                "scheduler's loaded jobs.")
    newest = jobs[0]
    if newest.get('status') == 'failed':
        streak = []
        for j in jobs:
            if j.get('status') == 'failed':
                streak.append(j)
            else:
                break
        since = streak[-1].get('created_at')
        err = newest.get('error') or '(no error recorded)'
        return f"Digest jobs have been failing since {since} with: {err}"
    if not diag['token_row_exists']:
        return ("No Google token row exists for this user — Gmail access is "
                "gone, so digests can't be produced. She likely needs to "
                "reconnect Google.")
    last_attempt = newest.get('created_at') or ''
    if last_sent and str(last_attempt)[:10] > str(last_sent)[:10]:
        return (f"Jobs are running (last: {last_attempt}, "
                f"status {newest.get('status')}) but no digest has been "
                f"recorded since {last_sent} — check the send path "
                "(digest_history isn't being written).")
    return (f"Nothing obviously wrong in the trail: latest job "
            f"{newest.get('status')} at {last_attempt}, last digest "
            f"{last_sent or 'never'}. See the full trail below.")


def compose_diagnostic_email(diag: dict):
    """(subject, plain-text body). Verdict first, then the trail."""
    email = diag['queried_email']
    subject = f"Account diagnostic: {email}"
    lines = [f"VERDICT: {diag['verdict']}", ""]
    if diag['variants_tried']:
        lines.append(
            "Lookup: queued address "
            + (f"didn't match; matched variant {diag['matched_email']}."
               if diag['user_found'] else
               f"didn't match. Variants tried: "
               f"{', '.join(diag['variants_tried'])}."))
        lines.append("")
    if not diag['user_found']:
        return subject, "\n".join(lines)

    u = diag['user']
    lines.append("USER")
    for k in _USER_FIELDS:
        if k in u:
            lines.append(f"  {k}: {u.get(k)}")
    lines.append("")
    if diag['household']:
        lines.append("HOUSEHOLD SCHEDULE (scheduler source of truth)")
        for k, v in diag['household'].items():
            lines.append(f"  {k}: {v}")
        lines.append("")
    lines.append("GOOGLE TOKEN")
    lines.append(f"  row exists: {'yes' if diag['token_row_exists'] else 'NO'}")
    if diag['token_updated_at']:
        lines.append(f"  updated_at: {diag['token_updated_at']}")
    lines.append("")
    lines.append(f"LAST DIGEST SENT: {diag['last_digest_sent_at'] or 'never'}")
    lines.append("")
    lines.append("DIGEST JOBS (last 10, newest first)")
    if diag['jobs']:
        for j in diag['jobs']:
            lines.append(
                f"  {j.get('created_at')}  {j.get('status'):<8} "
                f"{j.get('trigger_source') or '-':<10} "
                f"error: {j.get('error') or '-'}")
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append(f"PROCESSED EMAILS (last 30d): {diag['processed_30d']}")
    return subject, "\n".join(lines)


# --- preview probe ------------------------------------------------------------

# Claim-key patterns surfaced in the probe report — the radar migration
# claims (reset + backfill, any version) and the 2026-06-12 boot test sends.
_PROBE_CLAIM_PATTERNS = (
    'radar-reset:%',
    'extract-backfill:%',
    'founder-2026-06-12-%',
)


def _probe_claim_rows(db):
    """code_test_sends rows for the probe-relevant key patterns."""
    where = ' OR '.join('send_key LIKE ?' for _ in _PROBE_CLAIM_PATTERNS)
    return _rows(db,
                 f"SELECT send_key, email, done_at FROM code_test_sends "
                 f"WHERE {where} ORDER BY send_key",
                 _PROBE_CLAIM_PATTERNS)


def _probe_radar_counts(db, user_id):
    """(items_by_status, observations_by_doc_ref) for one user."""
    items = _rows(db,
                  "SELECT COALESCE(status, 'active') AS status, "
                  "COUNT(*) AS n FROM radar_items WHERE user_id = ? "
                  "GROUP BY 1 ORDER BY 1", (user_id,))
    obs = _rows(db,
                "SELECT COALESCE(doc_ref, '(null)') AS doc_ref, "
                "COUNT(*) AS n FROM observations WHERE user_id = ? "
                "GROUP BY 1 ORDER BY 1", (user_id,))
    return ({r['status']: r['n'] for r in items},
            {r['doc_ref']: r['n'] for r in obs})


def _default_gmail_client_factory(user_id):
    """(gmail_client_or_None, error_or_None). Builds a real client from the
    user's stored OAuth creds so the probe can exercise the backfill path."""
    try:
        from auth import get_user_credentials
        creds = get_user_credentials(user_id)
        if not creds:
            return None, 'no OAuth credentials for user'
        from main import _build_gmail_client_from_creds
        return _build_gmail_client_from_creds(creds), None
    except Exception as e:                  # noqa: BLE001 — report, don't die
        return None, f'gmail client build failed: {e}'


def _default_preview_runner(db, user, gmail_client, trace,
                            extract_llm_call=None):
    """The real thing: run_preview with send=True and the probe trace. The
    probe runs at boot (no fresh scan), so emails=[]; the one-time backfill
    (re-armed when v1 burned without completing) supplies the corpus."""
    from radar_preview import run_preview
    return run_preview(db, user, parsed_data={}, send=True, emails=[],
                       gmail_client=gmail_client,
                       extract_llm_call=extract_llm_call, trace=trace)


def gather_preview_probe(db, email, preview_runner=None,
                         gmail_client_factory=None,
                         extract_llm_call=None) -> dict:
    """Run the instrumented preview for one account and return the full
    probe trail. Never raises. NOTE: when the run succeeds, its send=True
    email IS the preview send — the probe never sends a second copy."""
    import os as _os
    probe = {
        'queried_email': (email or '').lower().strip(),
        'user_found': False,
        'matched_email': None,
        'variants_tried': [],
        'allowlisted': False,
        'preview_enabled': None,
        'env_kill_switch': _os.environ.get('RADAR_PREVIEW_ENABLED'),
        'claims': [],
        'items_by_status': {},
        'obs_by_doc_ref': {},
        'gmail_client_built': False,
        'gmail_client_error': None,
        'result': None,
        'trace': [],
    }
    try:
        probe['claims'] = _probe_claim_rows(db)
    except Exception as e:                  # noqa: BLE001
        probe['claims_error'] = str(e)

    user, matched, tried = _find_user(db, email)
    probe['variants_tried'] = tried
    if not user:
        return probe
    probe['user_found'] = True
    probe['matched_email'] = matched
    uid = user['id']

    try:
        probe['items_by_status'], probe['obs_by_doc_ref'] = \
            _probe_radar_counts(db, uid)
    except Exception as e:                  # noqa: BLE001
        probe['counts_error'] = str(e)

    try:
        from radar_preview import PREVIEW_ALLOWLIST, preview_enabled
        probe['allowlisted'] = matched in PREVIEW_ALLOWLIST
        probe['preview_enabled'] = preview_enabled(matched)
    except Exception as e:                  # noqa: BLE001
        probe['gate_error'] = str(e)
    if not probe['allowlisted']:
        # Never run a preview send for a non-test-bed account.
        return probe

    if gmail_client_factory is None:
        gmail_client_factory = _default_gmail_client_factory
    try:
        gmail_client, gc_err = gmail_client_factory(uid)
    except Exception as e:                  # noqa: BLE001
        gmail_client, gc_err = None, str(e)
    probe['gmail_client_built'] = gmail_client is not None
    probe['gmail_client_error'] = gc_err

    if preview_runner is None:
        preview_runner = _default_preview_runner
    trace = probe['trace']
    try:
        probe['result'] = preview_runner(db, user, gmail_client, trace,
                                         extract_llm_call=extract_llm_call)
    except Exception as e:                  # noqa: BLE001 — run_preview never
        import traceback as _tb             # raises, but the runner is injected
        probe['result'] = {'error': str(e),
                           'traceback': _tb.format_exc()}
    return probe


def compose_probe_email(probe: dict):
    """(subject, plain-text body). Result line first, then the trail.
    Tracebacks included; no secrets (no token values, no email bodies)."""
    email = probe['queried_email']
    subject = f"Preview probe: {email}"
    lines = []
    result = probe.get('result')
    if not probe.get('user_found'):
        lines.append(f"RESULT: user not found for {email}"
                     + (f" (variants tried: "
                        f"{', '.join(probe['variants_tried'])})"
                        if probe.get('variants_tried') else ''))
    elif not probe.get('allowlisted'):
        lines.append("RESULT: refused — address is not in the preview "
                     "allowlist; no preview run was attempted.")
    elif result is None:
        lines.append("RESULT: preview run never started — see trail below.")
    elif result.get('error'):
        lines.append(f"RESULT: FAILED — {result['error']}")
    elif result.get('send_deduped'):
        brief = result.get('brief') or {}
        lines.append(
            f"RESULT: SUCCESS — brief built and verified "
            f"(subject {brief.get('subject')!r}, {brief.get('bytes')} "
            f"bytes); today's NEW email was already sent by another lane "
            f"(the test-send digest run), so this probe sent no duplicate.")
    else:
        brief = result.get('brief') or {}
        lines.append(
            f"RESULT: SUCCESS — preview sent "
            f"(subject {brief.get('subject')!r}, {brief.get('bytes')} "
            f"bytes); that email IS the preview send — no second copy "
            f"was sent.")
    lines.append("")

    lines.append(f"PREVIEW GATE: preview_enabled={probe.get('preview_enabled')} "
                 f"(RADAR_PREVIEW_ENABLED="
                 f"{probe.get('env_kill_switch') or '(unset)'}, "
                 f"allowlisted={probe.get('allowlisted')})")
    lines.append(f"GMAIL CLIENT: "
                 f"{'built' if probe.get('gmail_client_built') else 'NOT built'}"
                 + (f" — {probe['gmail_client_error']}"
                    if probe.get('gmail_client_error') else ''))
    lines.append("")

    lines.append("CLAIM TABLE (radar-reset:* / extract-backfill:* / "
                 "founder-2026-06-12-*)")
    if probe.get('claims'):
        for c in probe['claims']:
            lines.append(f"  {c.get('send_key')}  email={c.get('email')}  "
                         f"done_at={c.get('done_at')}")
    else:
        lines.append("  (none)")
    lines.append("")

    lines.append("RADAR ITEMS BY STATUS")
    if probe.get('items_by_status'):
        for k, v in probe['items_by_status'].items():
            lines.append(f"  {k}: {v}")
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append("OBSERVATIONS BY doc_ref")
    if probe.get('obs_by_doc_ref'):
        for k, v in probe['obs_by_doc_ref'].items():
            lines.append(f"  {k}: {v}")
    else:
        lines.append("  (none)")
    lines.append("")

    if isinstance(result, dict) and result.get('resolved') is not None:
        lines.append(f"RESOLVED SUMMARY: {result['resolved']}")
        lines.append("")

    lines.append("TRACE (stage checkpoints + captured exceptions)")
    if probe.get('trace'):
        for t in probe['trace']:
            line = f"  [{t.get('stage')}]"
            if t.get('note'):
                line += f" {t['note']}"
            if t.get('error'):
                line += f" ERROR: {t['error']}"
            lines.append(line)
            if t.get('traceback'):
                lines.append("    " + t['traceback'].replace('\n', '\n    '))
    else:
        lines.append("  (empty)")
    if isinstance(result, dict) and result.get('traceback'):
        lines.append("")
        lines.append("FINAL TRACEBACK")
        lines.append(result['traceback'])
    return subject, "\n".join(lines)


# --- render probe -------------------------------------------------------------
#
# Verifies ON REAL DATA whether the d851685 same-source fold (gate and fold
# sharing ONE source_identity keyer; General School piles grouped under a
# marker-carrying source line) actually folds a user's real same-day pile —
# WITHOUT sending the customer anything.
#
# Render-without-send mechanism: DigestSender.generate_and_send(dry_run=True)
# (digest_sender.py — the dry-run return sits AFTER the full base render but
# BEFORE the safety gate call and BEFORE the send loop), the exact lane
# /admin/render-digest uses. No email, no digest_history row, no held_digests
# row, no gate alert. The probe then runs digest_safety_gate.run_checks
# itself (pure functions — no DB writes, no alerts) and emails ONE report to
# the founder.

RENDER_PROBE_QUEUE = (
    # 2026-06-12: the founder challenged an unverified "fixed" claim about
    # jpkafenbaum's 17-row General School pile (gate unfolded_source MAJOR
    # on his 8 AM digest). This probe is the proof mechanism for d851685.
    ('render-probe-jp-2026-06-12-a', 'jpkafenbaum@gmail.com'),
    # Founder control: her own digest, plus verdict booleans for the
    # Through-eyebrow + preheader fixes (6dd4b29).
    ('render-probe-alix-2026-06-12-a', 'alixgrosbard@gmail.com'),
    # 2026-06-12 (b): re-probe after the SchoolDoc legal-boilerplate +
    # cluster-fold-marker + cross-bin dup fixes. Expected: the legal rows no
    # longer load from the durable store, the pile shrinks to <= 2 with the
    # dup resolved -> 'NO QUALIFYING PILE' (or PASSES via a marker-carrying
    # compaction) and NO title_repeat finding.
    ('render-probe-jp-2026-06-12-b', 'jpkafenbaum@gmail.com'),
    # 2026-06-13: verify the four 7-AM-cohort accounts that were HELD/FLAGGED
    # by the gate BEFORE this morning's strict-loosen + same-source fold fixes
    # shipped. These re-render each account's REAL digest from the durable
    # store on CURRENT code, run the gate, and email the per-account verdict
    # (NO customer send). Each verdict states: would it STILL hold now? did the
    # unfolded pile fold (marker present)? final bytes vs the 102,000 Gmail
    # clip. samanthasrappaport was unfolded_source @ 92,775B; marisasrose
    # unfolded_source @ 21 rows; jsedlis unfolded_source @ 7 rows; jessanfang
    # was the CATASTROPHIC gmail_clip @ 110,919B — its probe shows whether
    # tier-4 compact gets it back under 102KB or whether the whale needs a
    # deeper fix than compaction (the compact-floor caveat).
    ('render-probe-samanthasrappaport-2026-06-13', 'samanthasrappaport@gmail.com'),
    ('render-probe-marisasrose-2026-06-13', 'marisasrose@gmail.com'),
    ('render-probe-jessanfang-2026-06-13', 'jessanfang@gmail.com'),
    ('render-probe-jsedlis-2026-06-13', 'jsedlis@gmail.com'),
)

_RENDER_PROBE_FOUNDER = 'alixgrosbard@gmail.com'


def _default_render_probe_runner(db, user):
    """Render the user's CURRENT digest from the DURABLE STORE with no scan
    and no send — byte-for-byte the /admin/render-digest dry-run lane
    (web_server.admin_render_digest): parsed_data is get_week_ahead_events
    (Coming Up shape) + get_open_action_items, and generate_and_send is
    called with dry_run=True, which returns the assembled HTML before the
    safety gate and before the send loop ever run."""
    import os as _os
    from digest_sender import DigestSender
    uid = user['id']
    coming_up = db.get_week_ahead_events(uid) or []
    actions = db.get_open_action_items(uid) or []
    parsed_data = {'events': [], 'coming_up': coming_up,
                   'action_items': actions, 'items_to_bring': [],
                   'schedule_changes': []}
    base_url = _os.environ.get('BASE_URL', 'https://dailynest.io')
    # gmail_client=None: only stored, never called on the render path
    # (same as the admin route).
    sender = DigestSender(None, base_url, db, user_id=uid)
    result = sender.generate_and_send([user.get('email')], parsed_data,
                                      len(coming_up), dry_run=True) or {}
    return {'html': result.get('html', '') if isinstance(result, dict) else '',
            'subject': (result.get('subject', '')
                        if isinstance(result, dict) else ''),
            'coming_up': coming_up, 'actions': actions}


def _render_probe_groups(coming_up, actions):
    """{(source_identity, day): [rows]} over the durable rows, using THE
    shared keyer (digest_safety_gate.source_identity / source_day) so the
    probe counts piles exactly the way the gate and the fold do."""
    from digest_safety_gate import source_identity, source_day
    groups = {}
    for rows, kind in ((coming_up, 'event'), (actions, 'action')):
        for it in (rows or []):
            if not isinstance(it, dict):
                continue
            src = source_identity(it)
            day = source_day(it, kind)
            if not src or not day:
                continue
            groups.setdefault((src, day), []).append(it)
    return groups


def _classify_fold_site(html, marker):
    """(fold_path_label, banner_text) for the element carrying this
    data-dn-fold marker in the render; ('', '') when the marker is absent.
    The four stamp sites are style-distinguishable:
      td + letter-spacing:1.8px  -> source banner above full member rows
      div + letter-spacing:1.2px -> General School pile source line (d851685)
      div + letter-spacing:0.2px -> event-cluster badge ("from N source
                                    emails", _v2_render_event_row)
      div + margin-top:8px       -> collapsed parent + sub-lines fold
    """
    import re as _re
    if not html or not marker or marker not in html:
        return '', ''
    m = _re.search(r'<(td|div)\b[^>]*data-dn-fold="[^"]*'
                   + _re.escape(marker) + r'[^"]*"[^>]*>', html)
    if not m:
        return 'marker present (carrying element not located)', ''
    tag = m.group(0)
    name = m.group(1).lower()
    # Visible text right after the carrying tag (the banner/source line).
    chunk = html[m.end():m.end() + 600]
    text = ' '.join(_re.sub(r'<[^>]+>', ' ', chunk).split())[:140]
    if name == 'td':
        path = ('source banner above full member rows '
                '(_v2_source_group_banner_html)')
    elif 'letter-spacing:1.2px' in tag:
        path = ('General School pile grouping '
                '(_v2_render_one_gs_block source line, d851685)')
    elif 'letter-spacing:0.2px' in tag:
        path = ('event-cluster compaction badge '
                '(_v2_apply_event_clustering -> _v2_render_event_row)')
    elif 'margin-top:8px' in tag:
        path = ('collapsed parent + sub-lines fold '
                '(_v2_fold_same_source_day)')
    else:
        path = 'unclassified data-dn-fold element'
    return path, text


def _extract_preheader(html):
    """The hidden inbox-preview line (the display:none div the v2 layout
    emits first). '' when absent."""
    import re as _re
    m = _re.search(r'<div style="display:none;[^"]*">(.*?)</div>', html or '',
                   _re.S)
    if not m:
        return ''
    return _re.sub(r'&nbsp;|<[^>]+>', '', m.group(1)).strip()


def _founder_control_checks(html, actions):
    """The three founder-control booleans for the Through-eyebrow +
    preheader fixes (6dd4b29), computed against the REAL render."""
    low = (html or '').lower()
    ph = _extract_preheader(html)
    controls = {
        'wed_jun_10_absent': 'wed, jun 10' not in low,
        'through_jun_14_present': 'through jun 14' in low,
        'preheader_text': ph,
        'preheader_party_title': None,
    }
    party = None
    try:
        from logistics_grouping import rsvp_promoted_party_title
        for a in (actions or []):
            t = rsvp_promoted_party_title((a or {}).get('task') or '')
            if t and ph.lower().startswith(t.lower()):
                party = t
                break
    except Exception:                       # noqa: BLE001 — booleans degrade
        pass
    controls['preheader_party_title'] = party
    # Leads-with-party: either we matched a promoted party phrase at the
    # start, or at minimum the preheader is NOT the raw RSVP imperative nag.
    controls['preheader_leads_with_party'] = bool(party) or (
        bool(ph) and not ph.lower().startswith('rsvp for'))
    return controls


def gather_render_probe(db, email, render_runner=None) -> dict:
    """Render-only probe for one account: dry-run render from the durable
    store, gate checks over (html, rows), pile analysis via the shared
    keyer. Never sends to the customer; never raises."""
    from digest_safety_gate import (run_checks, _fold_marker,
                                    UNFOLDED_SOURCE_MIN)
    norm = (email or '').lower().strip()
    probe = {
        'queried_email': norm,
        'user_found': False,
        'matched_email': None,
        'variants_tried': [],
        'render_error': None,
        'render_traceback': None,
        'render_bytes': 0,
        'render_subject': '',
        'findings': [],
        'pile': None,
        'other_piles': [],
        'largest_group_n': 0,
        'pile_threshold': UNFOLDED_SOURCE_MIN,
        'is_founder_control': norm == _RENDER_PROBE_FOUNDER,
        'founder_controls': None,
        'verdict': '',
    }
    user, matched, tried = _find_user(db, email)
    probe['variants_tried'] = tried
    if not user:
        probe['verdict'] = (
            f"PROBE FAILED: user not found for {norm}"
            + (f" (variants tried: {', '.join(tried)})" if tried else ''))
        return probe
    probe['user_found'] = True
    probe['matched_email'] = matched

    if render_runner is None:
        render_runner = _default_render_probe_runner
    try:
        run = render_runner(db, user) or {}
    except Exception as e:                  # noqa: BLE001 — report, don't die
        import traceback as _tb
        probe['render_error'] = str(e)
        probe['render_traceback'] = _tb.format_exc()
        probe['verdict'] = f"PROBE FAILED: render raised: {e}"
        return probe

    html = run.get('html') or ''
    coming_up = run.get('coming_up') or []
    actions = run.get('actions') or []
    probe['render_bytes'] = len(html.encode('utf-8'))
    probe['render_subject'] = run.get('subject') or ''

    # Gate checks. NOTE (honesty): the durable Coming Up rows are exposed to
    # the gate under 'events' (source_day reads their start_time — the shape
    # it was built for) so the pile is ALWAYS counted. This is strictly
    # MORE demanding than the production gate call, which only keys today's
    # freshly-parsed events + the merged action items.
    gate_view = {'events': coming_up, 'action_items': actions,
                 'schedule_changes': []}
    try:
        probe['findings'] = [
            {'check_id': f.check_id, 'severity': f.severity,
             'message': f.message}
            for f in (run_checks(html, gate_view) or [])]
    except Exception as e:                  # noqa: BLE001
        probe['findings_error'] = str(e)

    # Pile analysis via the shared keyer — same math as check_unfolded_source,
    # but keeping the members so the report can show WHAT the rows are.
    groups = _render_probe_groups(coming_up, actions)
    probe['largest_group_n'] = max((len(v) for v in groups.values()),
                                   default=0)
    qualifying = {k: v for k, v in groups.items()
                  if len(v) >= UNFOLDED_SOURCE_MIN}

    def _pile_dict(key, members):
        src, day = key
        marker = _fold_marker(src, day)
        found = bool(html) and marker in html
        path, banner = _classify_fold_site(html, marker)
        subj = next(((m.get('source_subject_full')
                      or m.get('source_subject') or '').strip()
                     for m in members
                     if (m.get('source_subject_full')
                         or m.get('source_subject') or '').strip()), '')
        sender = next(((m.get('source_sender') or '').strip()
                       for m in members
                       if (m.get('source_sender') or '').strip()), '')
        return {
            'n': len(members), 'day': day,
            'source_subject': subj, 'source_sender': sender,
            'titles': [str((m.get('title') or m.get('task') or '')).strip()[:90]
                       for m in members],
            'marker': marker, 'marker_found': found,
            'fold_path': path, 'banner_text': banner,
        }

    piles = [_pile_dict(k, v) for k, v in qualifying.items()]
    piles.sort(key=lambda p: (p['marker_found'], -p['n']))
    if piles:
        probe['pile'] = piles[0]    # largest UNMARKED first, else largest
        probe['other_piles'] = [
            {'n': p['n'], 'day': p['day'],
             'source_subject': p['source_subject'],
             'marker_found': p['marker_found']}
            for p in piles[1:]]

    unmarked = [p for p in piles if not p['marker_found']]
    if not piles:
        probe['verdict'] = (
            f"NO QUALIFYING PILE: largest same-day group from one source in "
            f"the durable store is {probe['largest_group_n']} row(s) (gate "
            f"threshold {UNFOLDED_SOURCE_MIN}) — unfolded_source passes "
            f"vacuously; there is nothing to fold right now, so this run "
            f"neither proves nor disproves the fix.")
    elif unmarked:
        worst = max(p['n'] for p in unmarked)
        probe['verdict'] = (
            f"STILL FAILS: {worst} same-day rows from one source rendered "
            f"with no fold marker (gate unfolded_source fires).")
    else:
        top = piles[0]
        probe['verdict'] = (
            f"unfolded_source now PASSES (pile folds) — {top['n']} same-day "
            f"rows from one source carry the fold marker via "
            f"{top['fold_path'] or 'a marker-carrying element'}.")

    if probe['is_founder_control']:
        try:
            probe['founder_controls'] = _founder_control_checks(html, actions)
        except Exception as e:              # noqa: BLE001
            probe['founder_controls'] = {'error': str(e)}
    return probe


def compose_render_probe_email(probe: dict):
    """(subject, plain-text body). VERDICT first line, then the pile, the
    row titles, the fold path, render stats, every gate finding, the
    founder-control booleans (founder entry only), and the honesty notes."""
    email = probe['queried_email']
    subject = f"Render probe: {email}"
    lines = [f"VERDICT: {probe['verdict']}", ""]

    pile = probe.get('pile')
    if pile:
        lines.append("THE PILE (largest same-source same-day group)")
        lines.append(f"  rows: {pile['n']}  day: {pile['day']}")
        lines.append(f"  source subject: {pile['source_subject'] or '(none stored)'}")
        lines.append(f"  source sender:  {pile['source_sender'] or '(none stored)'}")
        lines.append("")
        lines.append("  ROW TITLES")
        for t in pile['titles']:
            lines.append(f"    - {t or '(untitled)'}")
        lines.append("")
        lines.append("  FOLD")
        lines.append(f"    marker: {pile['marker']}")
        lines.append(f"    marker found in render: "
                     f"{'YES' if pile['marker_found'] else 'NO'}")
        if pile['fold_path']:
            lines.append(f"    fold path: {pile['fold_path']}")
        if pile['banner_text']:
            lines.append(f"    banner line: {pile['banner_text']}")
        lines.append("")
    elif probe.get('user_found') and not probe.get('render_error'):
        lines.append(f"THE PILE: none at or above the gate threshold "
                     f"({probe.get('pile_threshold')}); largest group is "
                     f"{probe.get('largest_group_n')} row(s).")
        lines.append("")
    for p in probe.get('other_piles') or []:
        lines.append(f"  other pile: {p['n']} rows on {p['day']} "
                     f"({(p['source_subject'] or '')[:60]!r}) — marker "
                     f"{'found' if p['marker_found'] else 'MISSING'}")
    if probe.get('other_piles'):
        lines.append("")

    if probe.get('user_found') and not probe.get('render_error'):
        lines.append(f"RENDER: {probe['render_bytes']:,} bytes "
                     f"(Gmail clips at ~102,000); subject: "
                     f"{probe['render_subject']!r}")
        lines.append("")
        lines.append("ALL GATE FINDINGS (digest_safety_gate.run_checks)")
        if probe.get('findings'):
            for f in probe['findings']:
                lines.append(f"  - [{f['severity'].upper()}] {f['check_id']}: "
                             f"{f['message']}")
        elif probe.get('findings_error'):
            lines.append(f"  (checks failed open: {probe['findings_error']})")
        else:
            lines.append("  (none — every check passes)")
        lines.append("")

    fc = probe.get('founder_controls')
    if fc is not None:
        lines.append("FOUNDER CONTROLS (Through-eyebrow + preheader fixes)")
        if fc.get('error'):
            lines.append(f"  (controls failed open: {fc['error']})")
        else:
            lines.append(f"  'Wed, Jun 10' absent:      "
                         f"{fc['wed_jun_10_absent']}")
            lines.append(f"  'Through Jun 14' present:  "
                         f"{fc['through_jun_14_present']}")
            lines.append(f"  preheader leads with party: "
                         f"{fc['preheader_leads_with_party']}"
                         + (f" (matched {fc['preheader_party_title']!r})"
                            if fc.get('preheader_party_title') else ''))
            lines.append(f"  preheader text: {fc['preheader_text']!r}")
        lines.append("")

    lines.append("NOTES")
    lines.append("  - Render-only: dry_run=True returns the assembled HTML "
                 "before the safety gate and before the send loop. No email "
                 "was sent to the customer; no digest_history row was "
                 "written.")
    lines.append("  - Gate view: durable Coming Up rows are counted under "
                 "'events' so the pile is always keyed — strictly more "
                 "demanding than the production gate call.")
    lines.append("  - Rendered from the durable store (no fresh scan), the "
                 "same lane as /admin/render-digest.")
    if probe.get('render_traceback'):
        lines.append("")
        lines.append("RENDER TRACEBACK")
        lines.append(probe['render_traceback'])
    return subject, "\n".join(lines)


def process_queued_render_probes(db=None, send=None, render_runner=None):
    """Run every unclaimed RENDER_PROBE_QUEUE entry exactly once (same
    'diag:'-namespaced durable claim as the diagnostics lane). The ONLY
    email this lane ever produces is the founder report via `send`
    (production: notifications.send_alert_email) — the customer gets
    nothing. Fail-open per entry and wholesale."""
    summary = {'sent': 0, 'skipped': 0, 'errors': 0}
    try:
        if db is None:
            from database import Database
            db = Database()
        for probe_key, email in RENDER_PROBE_QUEUE:
            try:
                norm = (email or '').lower().strip()
                if not db.claim_code_test_send(f'diag:{probe_key}', norm):
                    summary['skipped'] += 1
                    continue
                print(f"[render-probe] {probe_key}: probing {norm}")
                probe = gather_render_probe(db, norm,
                                            render_runner=render_runner)
                subject, body = compose_render_probe_email(probe)
                if send is None:
                    from notifications import send_alert_email
                    send = send_alert_email
                send(subject, body)
                summary['sent'] += 1
            except Exception as e:    # noqa: BLE001 — fail-open per entry
                import traceback as _tb
                print(f"[render-probe] {probe_key} failed (non-fatal): "
                      f"{e}\n{_tb.format_exc()}")
                summary['errors'] += 1
    except Exception as e:            # noqa: BLE001 — fail-open wholesale
        print(f"[render-probe] processor failed (non-fatal): {e}")
        summary['errors'] += 1
    return summary


# --- fleet extraction trial ----------------------------------------------------
#
# The founder ruled the legal-boilerplate keyword filter "a patch — we need
# better logic upstream"; the upstream logic is radar_extract.py (judgment-
# based reading: one entry per real-world thing, receipts for every date,
# legal/ToS and marketing skipped at the source). This lane runs the NEW
# reader over REAL mail for several accounts, server-side, with ZERO customer
# impact, and emails the founder one graded old-vs-new report
# ("Extraction trial: N accounts").
#
# Safety, same bar as the other lanes:
# - READ-ONLY: reuses radar_extract_shadow.run_extract_shadow (no writes to
#   pending_events / action_items / processed_emails / radar_items). The
#   only DB write is the 'diag:' exactly-once claim.
# - The ONLY email is the founder report; the customers get nothing.
# - Fail-open per account AND wholesale; sequential accounts (LLM
#   cost-bounded: EXTRACT_TRIAL_LIMIT emails/account, one Sonnet call each).
# - Full graded JSON (PII: real subjects + extracted titles) goes to
#   untracked scratch/; the email stays compact.

EXTRACT_TRIAL_ACCOUNTS = (
    'jpkafenbaum@gmail.com',
    'beckykatzdavis@gmail.com',
    'rachel.senio@gmail.com',
    'samanthasrappaport@gmail.com',
    'allisonrothbart@gmail.com',
)

# Queue entries: (trial_key, email_or_None). email=None means ALL of
# EXTRACT_TRIAL_ACCOUNTS in order. trial_key must be globally unique forever
# (date + sequence letter); claimed as 'diag:<trial_key>'.
EXTRACT_TRIAL_QUEUE = (
    # 2026-06-12: 5-account old-vs-new grading run for the radar_extract
    # judgment-based reader (the upstream answer to the legal-boilerplate
    # patch). ~75 Sonnet calls total (~$0.40).
    ('extract-trial-2026-06-12-a', None),
)

EXTRACT_TRIAL_LIMIT = 15      # emails per account — bounds the Sonnet spend
_EXTRACT_TRIAL_WORST_PILES = 3
_EXTRACT_TRIAL_PILE_TITLES = 5


def grade_things_boilerplate(full_rows):
    """The upstream-judgment score (target 0): how many extracted things are
    boilerplate the new reader should have refused at the source. Graders —
    NOT filters here — are the production classifiers:
      - family_filters.is_legal_boilerplate_task (title)
      - family_filters.is_entertainment_festival_noise (title + detail texts
        + source subject, the production argument shape)
      - logistics_grouping.is_calendar_boilerplate_title (title)
    A thing counts once in flagged_things even if several graders match."""
    from family_filters import (is_entertainment_festival_noise,
                                is_legal_boilerplate_task)
    from logistics_grouping import is_calendar_boilerplate_title
    out = {'legal_boilerplate': 0, 'festival_noise': 0,
           'calendar_boilerplate': 0, 'flagged_things': 0,
           'flagged_titles': []}
    for row in (full_rows or []):
        subject = (row.get('subject') or '')
        for t in ((row.get('new') or {}).get('things') or []):
            if not isinstance(t, dict):
                continue
            title = str(t.get('title') or '')
            details = ' '.join(
                str(d.get('text') or '') for d in (t.get('details') or [])
                if isinstance(d, dict))
            flagged = False
            try:
                if is_legal_boilerplate_task(title):
                    out['legal_boilerplate'] += 1
                    flagged = True
                if is_entertainment_festival_noise(title, details, subject):
                    out['festival_noise'] += 1
                    flagged = True
                if is_calendar_boilerplate_title(title):
                    out['calendar_boilerplate'] += 1
                    flagged = True
            except Exception as e:           # noqa: BLE001 — grade, don't die
                print(f"[extract-trial] grader failed on {title!r}: {e}")
            if flagged:
                out['flagged_things'] += 1
                out['flagged_titles'].append(title[:120])
    return out


def grade_kids_attribution(full_rows, roster):
    """(attributed, total, pct): things naming at least one ROSTER kid
    (case-insensitive exact name), over all extracted things."""
    names = {str(k.get('name') or '').strip().lower()
             for k in (roster or []) if isinstance(k, dict)}
    names.discard('')
    total = attributed = 0
    for row in (full_rows or []):
        for t in ((row.get('new') or {}).get('things') or []):
            if not isinstance(t, dict):
                continue
            total += 1
            kids = [str(k).strip().lower() for k in (t.get('kids') or [])]
            if names and any(k in names for k in kids):
                attributed += 1
    pct = round(100.0 * attributed / total, 1) if total else None
    return attributed, total, pct


def worst_old_piles(full_rows, top_n=_EXTRACT_TRIAL_WORST_PILES,
                    max_titles=_EXTRACT_TRIAL_PILE_TITLES):
    """The N emails the OLD parser turned into the most rows, with what the
    new reader produced for those EXACT emails (counts + titles, capped)."""
    piles = []
    for row in (full_rows or []):
        old = row.get('old') or {}
        old_events = len(old.get('events') or [])
        old_actions = len(old.get('actions') or [])
        if old_events + old_actions <= 0:
            continue
        things = (row.get('new') or {}).get('things') or []
        piles.append({
            'subject': (row.get('subject') or '')[:120],
            'sender': (row.get('sender') or '')[:120],
            'old_rows': old_events + old_actions,
            'old_events': old_events,
            'old_actions': old_actions,
            'new_things': len(things),
            'new_titles': [str((t or {}).get('title') or '')[:90]
                           for t in things][:max_titles],
        })
    piles.sort(key=lambda p: -p['old_rows'])
    return piles[:top_n]


def grade_extract_trial_account(db, email, llm_call,
                                gmail_client_factory=None,
                                limit=EXTRACT_TRIAL_LIMIT,
                                scratch_dir='scratch', today=None):
    """One account: re-run the last ``limit`` processed emails through the
    new reader (radar_extract_shadow core, READ-ONLY) and grade old-vs-new.
    Never raises — any failure comes back as result['error']."""
    res = {
        'email': (email or '').lower().strip(),
        'user_found': False,
        'matched_email': None,
        'error': None,
    }
    try:
        user, matched, tried = _find_user(db, email)
        if not user:
            res['error'] = (
                f"user not found for {res['email']}"
                + (f" (variants tried: {', '.join(tried)})" if tried else ''))
            return res
        res['user_found'] = True
        res['matched_email'] = matched

        if gmail_client_factory is None:
            gmail_client_factory = _default_gmail_client_factory
        gmail_client, gc_err = gmail_client_factory(user['id'])
        if gmail_client is None:
            res['error'] = f"gmail client: {gc_err or 'not built'}"
            return res

        from radar_extract_shadow import _load_roster, run_extract_shadow
        full_rows = []
        summary = run_extract_shadow(db, user, gmail_client, llm_call,
                                     limit=limit, scratch_dir=scratch_dir,
                                     today=today, full_rows_out=full_rows)
        for k in ('emails', 'fetch_failed', 'extract_errors',
                  'old_rows_total', 'old_events_total', 'old_actions_total',
                  'new_things_total', 'demoted_dateless', 'dated_things',
                  'dated_with_receipt', 'receipts_pct', 'org_things',
                  'org_pct', 'scratch_path'):
            res[k] = summary.get(k)

        res['boilerplate'] = grade_things_boilerplate(full_rows)
        roster = _load_roster(db, user['id'])
        attributed, total, pct = grade_kids_attribution(full_rows, roster)
        res['kids_attributed'] = attributed
        res['kids_pct'] = pct
        res['worst_piles'] = worst_old_piles(full_rows)
    except Exception as e:                  # noqa: BLE001 — fail-open/account
        import traceback as _tb
        res['error'] = str(e)
        res['traceback'] = _tb.format_exc()
    return res


def _aggregate_trial(results):
    """Fleet totals over the accounts that actually graded."""
    agg = {'accounts': 0, 'failed': 0, 'old_rows': 0, 'things': 0,
           'boilerplate': 0, 'dated': 0, 'with_receipt': 0, 'demoted': 0}
    for r in (results or []):
        if r.get('error'):
            agg['failed'] += 1
            continue
        agg['accounts'] += 1
        agg['old_rows'] += r.get('old_rows_total') or 0
        agg['things'] += r.get('new_things_total') or 0
        agg['boilerplate'] += (r.get('boilerplate')
                               or {}).get('flagged_things') or 0
        agg['dated'] += r.get('dated_things') or 0
        agg['with_receipt'] += r.get('dated_with_receipt') or 0
        agg['demoted'] += r.get('demoted_dateless') or 0
    agg['receipts_pct'] = (round(100.0 * agg['with_receipt'] / agg['dated'], 1)
                           if agg['dated'] else None)
    return agg


def compose_extract_trial_email(results):
    """(subject, plain-text body). VERDICT topline first (fleet totals),
    then one block per account, worst-pile comparisons inline."""
    results = results or []
    subject = f"Extraction trial: {len(results)} accounts"
    agg = _aggregate_trial(results)
    receipts = (f"receipts {agg['receipts_pct']}%"
                if agg['receipts_pct'] is not None else 'receipts n/a')
    verdict = (
        f"VERDICT: new reader: {agg['things']} things from emails the old "
        f"parser turned into {agg['old_rows']} rows across {agg['accounts']} "
        f"account(s); {agg['boilerplate']} boilerplate (target 0); "
        f"{receipts}; {agg['demoted']} demoted to dateless rather than "
        f"shown with an unproven date.")
    if agg['failed']:
        verdict += (f" {agg['failed']} account(s) failed (fail-open — "
                    f"see blocks).")
    lines = [verdict, ""]

    for r in results:
        lines.append(f"== {r.get('email')} ==")
        if r.get('error'):
            lines.append(f"  FAILED (fail-open, other accounts unaffected): "
                         f"{r['error']}")
            lines.append("")
            continue
        lines.append(
            f"  emails re-read: {r.get('emails')} "
            f"(fetch failed {r.get('fetch_failed')}, "
            f"extract errors {r.get('extract_errors')})")
        lines.append(
            f"  old parser: {r.get('old_rows_total')} rows "
            f"({r.get('old_events_total')} events + "
            f"{r.get('old_actions_total')} actions) "
            f"-> new reader: {r.get('new_things_total')} things")
        bp = r.get('boilerplate') or {}
        lines.append(
            f"  boilerplate things (target 0): {bp.get('flagged_things', 0)} "
            f"[legal {bp.get('legal_boilerplate', 0)}, "
            f"festival {bp.get('festival_noise', 0)}, "
            f"calendar {bp.get('calendar_boilerplate', 0)}]")
        for t in (bp.get('flagged_titles') or []):
            lines.append(f"    !! {t}")
        receipts_pct = r.get('receipts_pct')
        lines.append(
            f"  date receipts: "
            f"{receipts_pct if receipts_pct is not None else 'n/a'}% of "
            f"{r.get('dated_things')} dated things; demoted to dateless: "
            f"{r.get('demoted_dateless')}")
        org_pct = r.get('org_pct')
        kids_pct = r.get('kids_pct')
        lines.append(
            f"  org coverage: "
            f"{org_pct if org_pct is not None else 'n/a'}%   "
            f"kids attribution (vs roster): "
            f"{kids_pct if kids_pct is not None else 'n/a'}%")
        piles = r.get('worst_piles') or []
        if piles:
            lines.append("  worst old-parser piles (same source email):")
            for i, p in enumerate(piles, 1):
                lines.append(
                    f"    {i}. {p.get('subject') or '(no subject)'} — "
                    f"old {p.get('old_rows')} rows "
                    f"({p.get('old_events')}ev+{p.get('old_actions')}act) "
                    f"-> new {p.get('new_things')} thing(s)")
                titles = '; '.join(t for t in (p.get('new_titles') or []) if t)
                lines.append(f"       new reader: {titles or '(nothing)'}")
        if r.get('scratch_path'):
            lines.append(f"  full JSON: {r['scratch_path']}")
        lines.append("")

    lines.append("NOTES")
    lines.append("  - READ-ONLY: re-read via the shadow harness; no writes "
                 "to pending_events / action_items / processed_emails. "
                 "Customers received nothing — this report is the only "
                 "email.")
    lines.append("  - Old-parser rows are what is STORED for the same gmail "
                 "ids (pending_events + action_items by source_email_id).")
    lines.append("  - 'boilerplate' graders: is_legal_boilerplate_task / "
                 "is_entertainment_festival_noise / "
                 "is_calendar_boilerplate_title — used here as graders of "
                 "the new reader's judgment, not as filters.")
    return subject, "\n".join(lines)


def _write_trial_scratch(trial_key, results, scratch_dir='scratch'):
    """Full graded results -> untracked scratch JSON (PII; never committed).
    Fail-open: the report email goes out either way."""
    import datetime as _dt
    import json as _json
    import os as _os
    try:
        _os.makedirs(scratch_dir, exist_ok=True)
        stamp = _dt.datetime.now().strftime('%Y%m%d_%H%M%S')
        safe = str(trial_key).replace('/', '_')
        path = _os.path.join(scratch_dir,
                             f'extract_trial_{safe}_{stamp}.json')
        with open(path, 'w', encoding='utf-8') as fh:
            _json.dump({'trial_key': trial_key, 'results': results}, fh,
                       indent=2, ensure_ascii=False, default=str)
        return path
    except Exception as e:                  # noqa: BLE001 — report anyway
        print(f"[extract-trial] scratch write failed: {e}")
        return None


def process_queued_extract_trials(db=None, send=None, account_grader=None,
                                  llm_call=None, gmail_client_factory=None,
                                  limit=EXTRACT_TRIAL_LIMIT,
                                  scratch_dir='scratch', today=None):
    """Run every unclaimed EXTRACT_TRIAL_QUEUE entry exactly once (same
    'diag:'-namespaced durable claim as the other lanes). entry email=None
    fans out to ALL of EXTRACT_TRIAL_ACCOUNTS, sequentially (the LLM spend
    is the bound — one Sonnet call per email). The ONLY email this lane
    produces is the founder report via ``send`` (production:
    notifications.send_alert_email). Fail-open per account, per entry, and
    wholesale. Injectable for tests; production builds the real Database,
    gmail clients from stored OAuth creds, and radar_extract.build_llm_call."""
    summary = {'sent': 0, 'skipped': 0, 'errors': 0}
    try:
        if db is None:
            from database import Database
            db = Database()
        for trial_key, entry_email in EXTRACT_TRIAL_QUEUE:
            try:
                accounts = (EXTRACT_TRIAL_ACCOUNTS if entry_email is None
                            else ((entry_email or '').lower().strip(),))
                claim_email = (entry_email or
                               f'fleet:{len(accounts)}-accounts')
                if not db.claim_code_test_send(f'diag:{trial_key}',
                                               claim_email):
                    summary['skipped'] += 1
                    continue
                print(f"[extract-trial] {trial_key}: grading "
                      f"{len(accounts)} account(s)")
                if account_grader is None and llm_call is None:
                    from radar_extract import build_llm_call
                    llm_call = build_llm_call()
                results = []
                for acct in accounts:
                    try:
                        if account_grader is not None:
                            r = account_grader(db, acct)
                        else:
                            r = grade_extract_trial_account(
                                db, acct, llm_call,
                                gmail_client_factory=gmail_client_factory,
                                limit=limit, scratch_dir=scratch_dir,
                                today=today)
                    except Exception as e:  # noqa: BLE001 — fail-open/account
                        import traceback as _tb
                        print(f"[extract-trial] {acct} failed (non-fatal): "
                              f"{e}\n{_tb.format_exc()}")
                        r = {'email': acct, 'error': str(e),
                             'traceback': _tb.format_exc()}
                    results.append(r)
                _write_trial_scratch(trial_key, results,
                                     scratch_dir=scratch_dir)
                subject, body = compose_extract_trial_email(results)
                if send is None:
                    from notifications import send_alert_email
                    send = send_alert_email
                send(subject, body)
                summary['sent'] += 1
            except Exception as e:    # noqa: BLE001 — fail-open per entry
                import traceback as _tb
                print(f"[extract-trial] {trial_key} failed (non-fatal): "
                      f"{e}\n{_tb.format_exc()}")
                summary['errors'] += 1
    except Exception as e:            # noqa: BLE001 — fail-open wholesale
        print(f"[extract-trial] processor failed (non-fatal): {e}")
        summary['errors'] += 1
    return summary


def process_queued_preview_probes(db=None, send=None, preview_runner=None,
                                  gmail_client_factory=None):
    """Run every unclaimed PREVIEW_PROBE_QUEUE entry exactly once (same
    'diag:'-namespaced durable claim as the diagnostics lane). Returns a
    summary dict. Injectable for tests; production uses Database() +
    notifications.send_alert_email."""
    summary = {'sent': 0, 'skipped': 0, 'errors': 0}
    try:
        if db is None:
            from database import Database
            db = Database()
        for probe_key, email in PREVIEW_PROBE_QUEUE:
            try:
                norm = (email or '').lower().strip()
                if not db.claim_code_test_send(f'diag:{probe_key}', norm):
                    summary['skipped'] += 1
                    continue
                print(f"[preview-probe] {probe_key}: probing {norm}")
                probe = gather_preview_probe(
                    db, norm, preview_runner=preview_runner,
                    gmail_client_factory=gmail_client_factory)
                subject, body = compose_probe_email(probe)
                if send is None:
                    from notifications import send_alert_email
                    send = send_alert_email
                send(subject, body)
                summary['sent'] += 1
            except Exception as e:    # noqa: BLE001 — fail-open per entry
                import traceback as _tb
                print(f"[preview-probe] {probe_key} failed (non-fatal): "
                      f"{e}\n{_tb.format_exc()}")
                summary['errors'] += 1
    except Exception as e:            # noqa: BLE001 — fail-open wholesale
        print(f"[preview-probe] processor failed (non-fatal): {e}")
        summary['errors'] += 1
    return summary


def process_queued_diagnostics(db=None, send=None):
    """Run every unclaimed queue entry exactly once. Returns a summary dict.
    `db` and `send` are injectable for tests; production uses Database() and
    notifications.send_alert_email."""
    summary = {'sent': 0, 'skipped': 0, 'errors': 0}
    try:
        if db is None:
            from database import Database
            db = Database()
        for diag_key, email in DIAGNOSTIC_QUEUE:
            try:
                norm = (email or '').lower().strip()
                if not db.claim_code_test_send(f'diag:{diag_key}', norm):
                    summary['skipped'] += 1
                    continue
                print(f"[account-diag] {diag_key}: gathering diagnostic "
                      f"for {norm}")
                diag = gather_account_diagnostic(db, norm)
                subject, body = compose_diagnostic_email(diag)
                if send is None:
                    from notifications import send_alert_email
                    send = send_alert_email
                send(subject, body)
                summary['sent'] += 1
            except Exception as e:    # noqa: BLE001 — fail-open per entry
                print(f"[account-diag] {diag_key} failed (non-fatal): {e}")
                summary['errors'] += 1
    except Exception as e:            # noqa: BLE001 — fail-open wholesale
        print(f"[account-diag] processor failed (non-fatal): {e}")
        summary['errors'] += 1
    return summary
