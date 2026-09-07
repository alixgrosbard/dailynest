"""Census grader — B1 phase 2b (Convergence Plan).

Scores what was ACTUALLY DELIVERED against what the week's full email census
DEMANDED. The retired sim_september basis replayed a user's mail through
TODAY'S pipeline in a shadow and graded that replay; this grader instead
grades the PRODUCTION record itself:

  Delivered side: render_manifests.rows_json — the operational rows the
    final digest HTML actually carried (stable-key manifest, B1 phase 1),
    joined to source emails by source_email_ids (fold-aware) with a
    fallback to the single source_email_id / gmail_id fields.
  Demand side: census_bodies — the EXACT parser-ready bytes the parser
    consumed for each captured email (B1 phase 2a) — plus scan_dispositions,
    the per-email capture/drop verdict ledger (B1 phase 0).

The return dict is shaped EXACTLY like sim_september.run_september_sim's
return — every key weekly_number.run_account reads is present with the same
meaning. tests/test_census_grader.py drives weekly_number.run_account with
this grader as run_sim to pin that contract.

*** PHASE 3 IS NOT A BARE IMPORT SWAP. *** The key CONTRACT holds, but three
values are structurally wrong for THIS basis and a literal swap would publish
them as if measured (principal review 2026-08-09, verified by reproduction):

  1. TRAY. tray_json rows are not surfaced, so window_trayed is always 0 and
     tray_rate is a hard 0.0 FLOAT (not None) — tray_rate_exceeded can never
     fire. weekly_number.py:986-994 prints "TRAY (A2, exit criterion 2): 0%",
     a measured-looking zero for an unmeasured quantity, which DISARMS the
     very alarm A2 exists to arm. This is not merely harsh-on-recall: it is
     harsh on recall (a trayed item scores 0.5 instead of A2's 0.75) AND
     flattering on the guard, simultaneously. Not structurally blocked:
     digest_sender.py:3615-3617 already stamps source_email_id on tray rows,
     so the join key exists. Phase 3 must either surface trayed rows or make
     the report print "tray not measured on this basis" with
     tray_rate_exceeded = None.
  2. CAPTURE AUDIT. capture_audit.ran=False does NOT survive weekly_number.pool()
     (pooled keys are dropped_total / sampled / sampled_with_real_items /
     estimated_dropped_emails_with_items only), and build_report_email never
     reads 'ran' or 'reason' — so the report prints "ESTIMATE: 0 dropped
     emails with real items", affirmatively false-flattering on the one
     number that exists to expose silent drops.
  3. A-7 RECEIPTS. run_account reads neither uncertainty_resolutions nor
     unmatched_manifest_rows, so the honesty accounting below reaches nobody.

Two known instrument artifacts, both in the harsh direction, both worth
fixing before a census number is quoted: _row_identity includes the source-id
tuple, so a folded item whose id set grows across days can survive dedupe
twice (phantom EXTRA_ITEM); and a manifest row with NO source ids at all is
counted 'pre-window sourced' and never charged, though an untraceable
delivered row is exactly what this basis should be best at charging.

SCOPE LIMITS (honest, by construction — do not paper over these):

  * items_to_bring and kid_profile_signals have NO manifest producer: the
    digest renderer stamps only 'event', 'action' and 'schedule_change'
    rows. The adapter therefore always returns those two buckets EMPTY, and
    an ideal item of those kinds can only ever grade as missed. That is a
    known measurement floor, not a product claim.
  * Dropped mail has no stored body (census_bodies stores CAPTURED mail
    only), so the sim's capture audit cannot run here. capture_audit.ran is
    False with the honest dropped_total from scan_dispositions — the drop
    ledger IS the honest denominator the audit used to have to sample for.
  * Tray/hidden items (render_manifests.tray_json) are NOT surfaced to the
    grader in this phase: a delivered-but-hidden item grades as a miss.
    Conservative (against agreement), stated here so nobody reads a miss
    count as "the pipeline never saw it".
  * The window key for dispositions is scanned_at (when we scanned), not
    the email's send date — the ledger stores no send date. Daily scans
    keep the skew inside ~a day at the window edges.

A-7 (grader flattery bias, adopted): when uncertain, resolve AGAINST
agreement. Every uncertainty resolved during deterministic assembly is
counted and returned in the result ('uncertainty_resolutions' total +
'uncertainty_detail' breakdown):

  * unknown_kind_shown — a manifest row of an unrecognized kind is SHOWN to
    the grader (as an event) so it can be charged, never silently hidden.
  * row_missing_text — a matched row with no title/task/change text is
    still shown (an empty shown row is chargeable as EXTRA_ITEM).
  * captured_without_body — a captured-in-window email with no stored body
    cannot be graded; it is excluded from graded_emails (so it can never
    inflate the numerator) and counted loudly here.
  * disposition_conflict_newest_wins — a gmail_id carrying conflicting
    verdicts in the append-only ledger; the newest row wins, counted.
  * manifest_rows_unparseable — a rows_json blob that failed to parse;
    those delivered rows are unknown to the grader, counted.
  * unmatched_row_not_charged — a delivered row tied to NO in-window census
    email. The dominant legitimate class is an upcoming item sourced from a
    PRE-window email (digests re-render upcoming items daily), so these are
    NOT charged as extras — but every one is counted and exampled
    ('unmatched_manifest_rows') so the flattering resolution is visible.

Grader independence (Amendment A1, same rules as the sim): the grader model
is config.claude.sim_grader_model (default OPUS_MODEL), NEVER the
parser model; a configured grader_fallback_model equal to the parser model
is refused and fails the run loud.

NO FLAG: this module has no production caller yet (Phase 3 wires it into
weekly_number behind that repoint's own switch), and it performs no writes —
both new database methods are read-only. Nothing changes for any customer
until the repoint ships.

This grader NEVER writes: no shadow DB, no Gmail, no sends. The only
side-effect of a real run is the grader's own claude_calls telemetry, logged
by sim_september._default_grade_batch exactly as the sim's runs were.
"""

import json
from datetime import datetime, timezone
from models import DEFAULT_MODEL, OPUS_MODEL

from sim_september import (
    GRADE_BATCH_SIZE,
    MAX_EMAILS_PER_RUN,
    MAX_EMAILS_HARD_CEILING,
    DEFAULT_GRADER_TEMPERATURE,
    _UNSET,
    _aggregate,
    _default_grade_batch,
    _model_accepts_temperature,
    _render_roster,
)

# Manifest row kinds with a known bucket. Everything else is 'unknown' and
# handled by the A-7 rule (shown, counted).
_KIND_BUCKETS = {
    'event': 'events',
    'action': 'action_items',
    'schedule_change': 'schedule_changes',
}

# The extracted-dict shape september_class_audit._extracted_for_email builds
# from parser output — the adapter emits the same five keys so downstream
# scorers written against that contract keep working. items_to_bring and
# kid_profile_signals are ALWAYS empty here (no manifest producer; see the
# module docstring's scope limits).
_EXTRACTED_KEYS = ('events', 'action_items', 'schedule_changes',
                   'items_to_bring', 'kid_profile_signals')

# Cap on unmatched-row examples carried in the result (audit receipts, not a
# second copy of the manifest).
_MAX_UNMATCHED_EXAMPLES = 10


def _bump(counters, key, n=1):
    if counters is not None:
        counters[key] = counters.get(key, 0) + n


def _row_source_ids(row):
    """Every source-email id a manifest row claims, fold-aware. The list
    field (item_attrs unions the single-id fields into it) leads; the single
    fields are the fallback for rows written before the list existed."""
    ids = row.get('source_email_ids')
    if isinstance(ids, (list, tuple)) and ids:
        return [str(x) for x in ids if x not in (None, '')]
    out = []
    for f in ('source_email_id', 'gmail_id'):
        v = row.get(f)
        if v not in (None, '') and str(v) not in out:
            out.append(str(v))
    return out


def _row_matches(row, gmail_id):
    return str(gmail_id) in _row_source_ids(row)


def _row_text(row):
    return str(row.get('title') or row.get('task') or row.get('change')
               or '').strip()


def _row_kid(row):
    return str(row.get('child') or row.get('child_name') or '').strip()


def _row_identity(row):
    """Dedupe identity for a delivered row ACROSS the window's manifests: the
    same upcoming item re-renders in every daily digest, and showing the
    grader five copies would let it charge four phantom duplicates."""
    return (
        (row.get('kind') or '').strip().lower(),
        _row_text(row).lower(),
        str(row.get('date') or '').strip(),
        str(row.get('deadline') or '').strip(),
        _row_kid(row).lower(),
        tuple(sorted(_row_source_ids(row))),
    )


def _extracted_from_manifest(rows, gmail_id, counters=None):
    """THE adapter: bucket the window's (deduped) manifest rows that trace to
    `gmail_id` into the same extracted-dict shape
    september_class_audit._extracted_for_email builds from parser output.

    kinds: 'event' -> events {'title','date','kid'}
           'action' -> action_items {'task','deadline','kid'}
           'schedule_change' -> schedule_changes {'change','date','kid'}
    items_to_bring / kid_profile_signals: always [] (no manifest producer —
    module-docstring scope limit).

    A-7: an unrecognized kind is SHOWN (as an event, its kind carried along)
    rather than hidden, and counted; a matched row with no text is shown
    empty and counted. Both resolutions let the AI grader CHARGE the row.
    """
    out = {k: [] for k in _EXTRACTED_KEYS}
    for row in (rows or []):
        if not isinstance(row, dict) or not _row_matches(row, gmail_id):
            continue
        kind = (row.get('kind') or '').strip().lower()
        text = _row_text(row)
        kid = _row_kid(row)
        if not text:
            _bump(counters, 'row_missing_text')
        if kind == 'event':
            out['events'].append({
                'title': text, 'date': str(row.get('date') or ''),
                'kid': kid})
        elif kind == 'action':
            out['action_items'].append({
                'task': text, 'deadline': str(row.get('deadline') or ''),
                'kid': kid})
        elif kind == 'schedule_change':
            out['schedule_changes'].append({
                'change': text, 'date': str(row.get('date') or ''),
                'kid': kid})
        else:
            # A-7: unknown kind — show it so the grader can charge it.
            _bump(counters, 'unknown_kind_shown')
            out['events'].append({
                'title': text, 'date': str(row.get('date') or ''),
                'kid': kid, 'kind': kind or 'unknown'})
    return out


def _load_manifest_rows(manifests, counters):
    """Parse + window-dedupe every rows_json across the window's manifests.
    Returns the deduped row list. Unparseable blobs are counted (A-7:
    manifest_rows_unparseable), never silently skipped."""
    seen = set()
    rows = []
    for m in (manifests or []):
        raw = (m or {}).get('rows_json')
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            _bump(counters, 'manifest_rows_unparseable')
            continue
        if not isinstance(parsed, list):
            _bump(counters, 'manifest_rows_unparseable')
            continue
        for row in parsed:
            if not isinstance(row, dict):
                continue
            ident = _row_identity(row)
            if ident in seen:
                continue
            seen.add(ident)
            rows.append(row)
    return rows


def _dispositions_by_gmail_id(disp_rows, counters):
    """Collapse the append-only ledger to one verdict per gmail_id (newest
    row wins; the rows arrive ordered by id ASC). Truncation rows
    (gmail_id NULL, disposition='truncated') are returned separately.
    A conflicting id (both 'captured' and 'dropped' rows) is counted
    (A-7: disposition_conflict_newest_wins)."""
    by_id = {}
    dispositions_seen = {}
    truncations = []
    for r in (disp_rows or []):
        gid = r.get('gmail_id')
        if not gid:
            if (r.get('disposition') or '') == 'truncated':
                truncations.append(r)
            continue
        gid = str(gid)
        prev = by_id.get(gid)
        if prev is not None:
            dispositions_seen.setdefault(gid, set()).add(
                prev.get('disposition'))
            dispositions_seen[gid].add(r.get('disposition'))
        by_id[gid] = r
    conflicts = sum(1 for s in dispositions_seen.values() if len(s) > 1)
    if conflicts:
        _bump(counters, 'disposition_conflict_newest_wins', conflicts)
    return by_id, truncations


def run_census_grade(user_id, start_date, end_date,
                     real_db=None,
                     grade_batch=None,
                     max_emails=MAX_EMAILS_PER_RUN,
                     shadow_dir=None):
    """Grade one user's [start_date, end_date) window: delivered manifest
    rows vs the stored census bodies, judged by the A1-independent grader.

    Signature mirrors sim_september.run_september_sim where sensible so the
    weekly-number repoint is an argument-compatible swap:
      - real_db: injectable Database (read-only use; tests pass a fake).
      - grade_batch(entries, model) -> {'emails': [...]} — the AI seam.
      - max_emails caps the graded set (clamped to the sim's hard ceiling).
      - shadow_dir is ACCEPTED AND IGNORED: there is no shadow replay here
        (nothing is re-run, so nothing needs isolating). Kept only so
        weekly_number.run_account's call site works unchanged.

    Returns the sim-shaped result dict; see the module docstring for the
    honest values of fields with no census equivalent. Never writes.
    """
    from main import load_config

    # Window validation — same [start, end) contract as the sim.
    for d in (start_date, end_date):
        datetime.strptime(d, '%Y-%m-%d')
    if end_date <= start_date:
        raise ValueError(
            f"end_date ({end_date}) must be after start_date ({start_date})")

    config = load_config()
    _claude_cfg = config.get('claude', {}) or {}
    model = _claude_cfg.get('model', DEFAULT_MODEL)
    # AMENDMENT A1 — grader independence, copied from the sim verbatim in
    # spirit: the grader must run on a DIFFERENT model family than the
    # parser, and a configured fallback equal to the parser model is refused
    # AND fails the run loud (an independence-violating number is more
    # dangerous than no number).
    grader_model = (_claude_cfg.get('sim_grader_model') or OPUS_MODEL)
    _parser_model = model
    grader_fallback_model = _claude_cfg.get('grader_fallback_model')
    grader_fallback_rejected = None
    if grader_fallback_model and grader_fallback_model == _parser_model:
        grader_fallback_rejected = grader_fallback_model
        grader_fallback_model = None
    grader_retry_model = grader_fallback_model or grader_model
    if 'sim_temperature' in _claude_cfg:
        grader_temperature = _claude_cfg.get('sim_temperature')
    else:
        grader_temperature = DEFAULT_GRADER_TEMPERATURE
    if _model_accepts_temperature(grader_model):
        grader_temperature_sent = grader_temperature
    else:
        # Opus rejects the temperature param (sim's dead-scoreboard lesson).
        grader_temperature_sent = None

    if real_db is None:
        from database import Database
        real_db = Database()

    max_emails = max(1, min(int(max_emails or MAX_EMAILS_PER_RUN),
                            MAX_EMAILS_HARD_CEILING))

    # A-7 ledger: every deterministic uncertainty resolution lands here.
    uncertainty = {}

    # --- delivered side: the window's manifests ---------------------------
    manifests = real_db.get_render_manifests_for_window(
        user_id, start_date, end_date) or []
    manifest_rows = _load_manifest_rows(manifests, uncertainty)

    # --- demand side: dispositions + stored bodies ------------------------
    disp_rows = real_db.get_scan_dispositions_for_window(
        user_id, start_date, end_date) or []
    disp_by_id, truncation_rows = _dispositions_by_gmail_id(
        disp_rows, uncertainty)

    all_ids = sorted(disp_by_id)
    captured_ids = sorted(
        gid for gid, r in disp_by_id.items()
        if (r.get('disposition') or '') == 'captured')
    n_in_window = len(all_ids)
    n_captured = len(captured_ids)

    bodies = real_db.get_census_bodies(user_id, captured_ids) or {}
    captured_without_body = [g for g in captured_ids if g not in bodies]
    if captured_without_body:
        # A-7: ungradeable capture — excluded from graded_emails (can never
        # inflate the numerator), counted loudly.
        _bump(uncertainty, 'captured_without_body',
              len(captured_without_body))

    graded_ids = [g for g in captured_ids if g in bodies]
    census_capped = len(graded_ids) > max_emails
    graded_ids = graded_ids[:max_emails]

    # TRUNCATION. Two independent sources, both must be loud: (a) the scan
    # itself overran its fetch cap in-window (gmail_id-NULL max_fetch rows —
    # the ledger never even learned which emails existed), (b) this grade
    # run capped its own graded set. Either way the recall number covers a
    # slice, not the inbox.
    max_fetch_truncated = any(
        (r.get('reason') or '') == 'max_fetch' for r in truncation_rows)
    window_truncated = bool(max_fetch_truncated or census_capped)
    window_total_available = ('unknown' if max_fetch_truncated
                              else n_in_window)
    # Selection is deterministic and honest: the graded slice is the
    # lexicographically-first `max_emails` captured-with-body gmail_ids.
    window_selection = 'census_sorted_gmail_ids'

    # --- unmatched delivered rows (A-7 receipt, not charged) --------------
    in_window_id_set = set(all_ids)
    unmatched_examples = []
    n_unmatched = 0
    for row in manifest_rows:
        if any(sid in in_window_id_set for sid in _row_source_ids(row)):
            continue
        n_unmatched += 1
        if len(unmatched_examples) < _MAX_UNMATCHED_EXAMPLES:
            unmatched_examples.append({
                'kind': (row.get('kind') or ''),
                'text': _row_text(row)[:120],
                'date': str(row.get('date') or row.get('deadline') or ''),
                'source_email_ids': _row_source_ids(row)[:4],
            })
    if n_unmatched:
        _bump(uncertainty, 'unmatched_row_not_charged', n_unmatched)

    # --- grade entries ----------------------------------------------------
    roster = ''
    try:
        roster = _render_roster(real_db.get_user_children(user_id) or [])
    except Exception as e:
        print(f"[census-grader] roster read skipped (non-fatal): {e}")

    if grade_batch is None:
        def grade_batch(entries, mdl):
            return _default_grade_batch(entries, mdl,
                                        temperature=grader_temperature_sent,
                                        roster=roster)

    grade_entries = []
    for gid in graded_ids:
        b = bodies.get(gid) or {}
        body_text = b.get('body') or ''
        grade_entries.append({
            'id': gid,
            'subject': b.get('subject'),
            'sender': b.get('sender'),
            # The stored body IS the post-compaction text the parser
            # consumed (census_bodies captures it inside the prompt
            # builder), so grader/parser text parity holds by construction.
            'body': body_text,
            'truncated': bool(b.get('parser_truncated')),
            'body_chars_raw': b.get('body_chars'),
            'body_chars_graded': len(body_text),
            'extracted': _extracted_from_manifest(
                manifest_rows, gid, uncertainty),
        })

    # Grading provenance + once-retry on the SAME independent grader —
    # copied from the sim (a failed batch is loud, never a measured zero).
    grade_prov = {'model_used': None, 'fallback_used': False,
                  'failures': 0, 'error': None}

    def _grade_with_fallback(chunk, label):
        try:
            res = grade_batch(chunk, grader_model) or {}
            if grade_prov['model_used'] is None:
                grade_prov['model_used'] = grader_model
            return res, False
        except Exception as primary_e:
            print(f"[census-grader] grade {label} failed on "
                  f"{grader_model}: {primary_e}")
            if grade_prov['error'] is None:
                grade_prov['error'] = (
                    f"{type(primary_e).__name__}: {primary_e}")[:300]
            try:
                res = grade_batch(chunk, grader_retry_model) or {}
                grade_prov['fallback_used'] = True
                if grade_prov['model_used'] is None:
                    grade_prov['model_used'] = grader_retry_model
                return res, False
            except Exception as retry_e:
                print(f"[census-grader] grade {label} retry ALSO failed on "
                      f"{grader_retry_model}: {retry_e}")
                grade_prov['failures'] += 1
                return None, True

    graded_emails = []
    for i in range(0, len(grade_entries), GRADE_BATCH_SIZE):
        chunk = grade_entries[i:i + GRADE_BATCH_SIZE]
        result, failed = _grade_with_fallback(
            chunk, f"batch {i // GRADE_BATCH_SIZE}")
        if failed:
            # Unmeasured batch: no synthesized empty grades (they'd read as
            # all-clean). grading_status='failed' surfaces below.
            continue
        by_index = {}
        for row in (result.get('emails') or []):
            try:
                idx = int(row.get('email_index'))
            except (TypeError, ValueError):
                continue
            by_index[idx] = row
        for j, entry in enumerate(chunk, 1):
            row = by_index.get(j) or {}
            graded_emails.append({
                'id': entry['id'],
                'subject': entry['subject'],
                'sender': entry['sender'],
                'extracted': entry['extracted'],
                'truncated': bool(entry.get('truncated')),
                'body_chars_raw': entry.get('body_chars_raw'),
                'body_chars_graded': entry.get('body_chars_graded'),
                'ideal_events': row.get('ideal_events') or [],
                'ideal_tasks': row.get('ideal_tasks') or [],
                'findings': row.get('findings') or [],
            })

    # Scanner-verdict records for the aggregate (same shape the sim builds;
    # _aggregate reads only 'verdict').
    scanner_verdicts = []
    for gid in all_ids:
        r = disp_by_id[gid]
        disp = (r.get('disposition') or '')
        scanner_verdicts.append({
            'id': gid,
            'subject': r.get('subject'),
            'sender': r.get('sender'),
            'verdict': 'captured' if disp == 'captured' else 'dropped',
            'tier': r.get('tier'),
            'disposition': disp,
            'reason': r.get('reason'),
        })

    summary = _aggregate(graded_emails, scanner_verdicts)
    summary['graded_bodies_truncated'] = sum(
        1 for g in graded_emails if g.get('truncated'))

    # CAPTURE AUDIT — cannot run on this basis (dropped mail has no stored
    # body; module-docstring scope limit). dropped_total is the honest full
    # drop count from the ledger — the number the sim's audit could only
    # estimate from a 40-email sample.
    n_dropped = n_in_window - n_captured
    summary['capture_audit'] = {
        'ran': False,
        'reason': ('dropped emails have no stored bodies (census_bodies '
                   'stores captured mail only); scan_dispositions carries '
                   'the full drop ledger instead'),
        'dropped_total': n_dropped,
        'sampled': 0,
        'sampled_with_real_items': 0,
        'estimated_dropped_emails_with_items': 0,
    }

    # --- grading status: a failed grader must NOT read as a measured zero --
    grade_batch_failures = grade_prov['failures']
    grading_status = 'failed' if grade_batch_failures > 0 else 'ok'
    if grader_fallback_rejected is not None:
        grading_status = 'failed'
        if grade_prov['error'] is None:
            grade_prov['error'] = (
                'ConfigError: grader_fallback_model == parser model '
                f"({grader_fallback_rejected}) violates A1 grader "
                'independence; refused')[:300]
    if grading_status == 'failed':
        for _m in ('hit_rate_v2', 'precision', 'hit_rate_v2_per_email',
                   'tray_rate', 'hit_rate'):
            if _m in summary:
                summary[_m] = None
        summary['grading_status'] = 'failed'
    else:
        summary['grading_status'] = 'ok'

    summary['window_truncated'] = window_truncated
    if window_truncated:
        summary['window_examined'] = len(graded_ids)
        summary['window_total_available'] = window_total_available
        summary['window_selection'] = window_selection

    # A-7 ledger travels on the summary too, so a reader who only keeps the
    # summary still sees how many calls went against the grader's favor.
    uncertainty_total = sum(uncertainty.values())
    summary['uncertainty_resolutions'] = uncertainty_total
    summary['uncertainty_detail'] = dict(uncertainty)

    grader_meta = {
        'grader_model': grader_model,
        'grader_model_used': grade_prov['model_used'],
        'grader_retry_model': grader_retry_model,
        'grader_fallback_used': grade_prov['fallback_used'],
        'grader_fallback_rejected': grader_fallback_rejected,
        'grading_status': grading_status,
        'grade_batch_failures': grade_batch_failures,
        'grader_error': grade_prov['error'],
        'grader_temperature_sent': grader_temperature_sent,
    }
    summary['grader'] = grader_meta

    return {
        'user_id': user_id,
        'window': {'start': start_date, 'end_exclusive': end_date},
        'basis': 'census',              # vs the sim's shadow-replay basis
        'model': model,                 # the parser model prod ran (config)
        'grading_status': grading_status,
        'window_truncated': window_truncated,
        'window_examined': len(graded_ids),
        'window_total_available': window_total_available,
        'window_selection': window_selection,
        'grader_model': grader_model,
        'grader_model_used': grade_prov['model_used'],
        'grader_retry_model': grader_retry_model,
        'grader_fallback_used': grade_prov['fallback_used'],
        'grader_fallback_rejected': grader_fallback_rejected,
        'grade_batch_failures': grade_batch_failures,
        'grader_error': grade_prov['error'],
        'grader_temperature_sent': grader_temperature_sent,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'counts': {
            'in_window': n_in_window,
            'considered': n_in_window,
            'captured': n_captured,
            'dropped': n_dropped,
            'extracted_events': sum(
                1 for r in manifest_rows
                if (r.get('kind') or '').strip().lower() == 'event'),
            'extracted_actions': sum(
                1 for r in manifest_rows
                if (r.get('kind') or '').strip().lower() == 'action'),
            'graded_emails': len(graded_emails),
            'max_emails_cap': max_emails,
            # Census-only counts (additive; the sim never had these).
            'manifests_in_window': len(manifests),
            'manifest_rows': len(manifest_rows),
            'captured_without_body': len(captured_without_body),
        },
        'summary': summary,
        'scanner_verdicts': scanner_verdicts,
        'graded_emails': graded_emails,
        # A-7 receipts at the top level too.
        'uncertainty_resolutions': uncertainty_total,
        'uncertainty_detail': dict(uncertainty),
        'unmatched_manifest_rows': n_unmatched,
        'unmatched_manifest_row_examples': unmatched_examples,
        'safety': {
            # Structurally true: this grader performs no writes at all — no
            # shadow replay, no scanner, no parser. The sim needed a
            # state-tables digest to PROVE its replay didn't leak; here
            # there is nothing that could.
            'real_db_path': str(getattr(real_db, 'db_path', '')),
            'state_untouched': True,
            'state_diff': {},
            'deliberate_write_classes': ['claude_calls'],
            'basis_note': ('read-only census grade: no shadow DB, no '
                           'Gmail, no sends'),
        },
    }
