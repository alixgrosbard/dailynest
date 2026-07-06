"""Radar preview — Task R3 (fast route): the founder side-by-side orchestrator.

After the production digest has shipped, this module builds the radar store
and sends the radar-built brief (radar_brief.build_brief) to the USER'S OWN
ADDRESS ONLY — never to digest recipients or co-parents. The founder reads
both emails every morning and flags misses (Task R4 loop).

EXTRACT-POWERED (2026-06-12 rebuild): the pipeline is read -> resolve ->
render. radar_extract reads this run's scanned emails (plus a one-time
14-day backfill of processed mail, exactly-once via the code_test_sends
claim table) and its things are the radar's SOLE source; the old parser's
stored fragments (parsed_data old-shape recipes + _load_durable_store)
no longer feed the radar. A one-time reset claim dismisses the
contaminated pre-extract store (status_reason='superseded_by_extract_v1',
recoverable). Flip EXTRACT_POWERED=False to restore the legacy ingestion.

Gating mirrors semantic_reconciliation.live_enabled: the allowlist is the
safety boundary (founder-only), so the preview is ON by default for
allowlisted users; RADAR_PREVIEW_ENABLED is an optional KILL switch (set
0/false/no/off in Render to silence without a deploy). Env is read at CALL
time so a Render flip takes effect on the next run.

Importable without Flask. The anthropic import lives INSIDE
build_resolver_llm_call (same pattern as semantic_reconciliation
.build_llm_call) so tests stay hermetic and a missing SDK/key just means
the resolver falls back to its deterministic path.

Defensive throughout: run_preview never raises — any failure returns
{'error': ...} and callers treat it as non-fatal. The production digest has
already shipped by the time this runs; nothing here may affect it.
"""

from __future__ import annotations

import json
import os
import traceback

# RADAR ABANDONED (2026-07-06). The "NEW" side-by-side preview email is DEAD.
# The Radar entity-resolution rebuild was scratched (it failed; see the session
# handoff docs). The founder was still receiving the NEW preview email and asked
# to stop it entirely and make the abandonment clear. The allowlist is emptied,
# preview_enabled() hard-returns False, and run_preview() is a no-op below — so
# NO "NEW" email can send from ANY path. Do NOT re-add addresses here to revive
# this: Radar is not coming back. If a future effort wants a new-engine preview,
# build it fresh under a new name, don't resurrect Radar.
PREVIEW_ALLOWLIST = frozenset()

# Extract-powered pipeline (2026-06-12 rebuild): the NEW email's SOLE source
# is radar_extract over the mail itself (this run's scanned emails + a
# one-time 14-day backfill). The OLD parser's stored fragments
# (parsed_data old-shape recipes + _load_durable_store) NEVER feed the radar
# for extract-powered accounts — that contamination is what kept rendering
# "random lines instead of single events". A constant (not env) because
# preview == founder only right now; flip to False to restore the legacy
# ingestion path wholesale.
EXTRACT_POWERED = True

# One-time per-account migration claims (rides the code_test_sends durable
# claim table — INSERT OR IGNORE exactly-once across boots/deploys).
# Order-safe: the reset claim is taken BEFORE the backfill claim, so the
# contaminated store is wiped before its replacement is extracted.
RESET_CLAIM_FMT = 'radar-reset:{email}:v1'
BACKFILL_CLAIM_FMT = 'extract-backfill:{email}:v1'
BACKFILL_DAYS = 14
BACKFILL_CAP = 60

# FUTURE-RELEVANCE backfill (founder feedback 2026-06-12: the NEW email
# missed the camp first day + theme days because the camp-guide emails
# arrived BEFORE the one-time 14-day backfill window, while the old engine
# still renders them from the durable store). Every preview run: any
# FUTURE-dated pending_events row whose source email the extract pipeline
# has never read gets that email fetched + extracted — exactly once EVER
# per (email-account, source email), via a per-source claim. The candidate
# query is cheap and normally returns 0 after the first pass.
FUTURE_SRC_CLAIM_FMT = 'extract-src:{email}:{gmail_id}'
FUTURE_BACKFILL_CAP = 25

# Per-(email, user-local-day) NEW-email send claim (same durable claim
# table). Two boot lanes can both reach run_preview(send=True) for the same
# account on the same boot — the code-test-send digest run (via
# main._radar_preview_hook) and the preview probe — and they race in
# separate daemon threads. The claim makes the FIRST send win atomically
# (INSERT OR IGNORE on the shared-disk DB, so it also holds across the
# rolling-deploy instance overlap); the second run still resolves and
# builds (the store is deterministically idempotent) but returns
# sent=False, send_deduped=True. Semantics: at most ONE NEW email per
# user-day on the dedup'd paths. The founder's explicit /admin/radar/preview
# trigger passes send_dedup=False — her mid-day "send me one now" always
# sends. A failed send releases the claim so a retry can still deliver.
SEND_CLAIM_FMT = 'preview-send:{email}:{day}'

# Same model constant as semantic_reconciliation.build_llm_call — the Tier B
# call shape this resolver fallback mirrors. Migrated 2026-06-10 off the
# retiring claude-sonnet-4-20250514 (retired June 15, 2026) along with all
# other callers; keep in sync with config.yaml's claude.model.
RESOLVER_MODEL = 'claude-sonnet-4-6'


def _trace(trace, stage, exc=None, note=None):
    """Append a probe-trail entry when the caller passed a ``trace`` list
    (the preview probe does; the normal hook passes None — zero overhead).
    With ``exc`` the entry carries str(exc) + the FULL traceback.format_exc()
    so silent fail-open paths become readable in the probe email."""
    if trace is None:
        return
    entry = {'stage': stage}
    if note is not None:
        entry['note'] = str(note)
    if exc is not None:
        entry['error'] = str(exc)
        entry['traceback'] = traceback.format_exc()
    try:
        trace.append(entry)
    except Exception:                       # noqa: BLE001 — trace is best-effort
        pass


def preview_enabled(user_email) -> bool:
    """RADAR ABANDONED (2026-07-06) — permanently returns False.

    The "NEW" side-by-side preview email is dead; the Radar rebuild was
    scratched. This hard stop is what the digest hook (main._radar_preview_hook)
    and the /admin/radar/preview route check, so both no-op. The old
    RADAR_PREVIEW_ENABLED env + PREVIEW_ALLOWLIST gating was removed ON PURPOSE
    (an env flip alone was reversible and easy to miss). Do not restore it.
    """
    return False


# --- resolver LLM call --------------------------------------------------------

_RESOLVER_PROMPT = """You resolve whether a newly extracted item from a \
parent's school email is the SAME real-world thing as one of the known items \
already on their radar.

You are given JSON with one "observation" and a list of "candidates", each \
with an opaque id, a title, a date (or null), and a kid. Return STRICT JSON:

{"decision": "attach" | "new", "candidate": "<candidate id or null>", "confidence": 0-1, "reason": "..."}

Rules:
- "attach" ONLY when you are confident the observation describes the same \
single real-world event/task as that candidate (e.g. a vague "Birthday party" \
re-mention of the specific "Benny's party at Chelsea Piers").
- Different honorees, different activities, or merely similar-sounding items \
are "new". When unsure, answer "new" (default = new item, never a wrong merge).
- NEVER attach across different kids.
- Output ids ONLY. Do not restate or change any title, date, or kid.

Input:
"""


def build_resolver_llm_call(model=RESOLVER_MODEL, timeout=30.0):
    """Return an llm_call(compact)->text for radar_resolver's ambiguous-leftover
    fallback, or None when the client can't be built (no SDK / no key) so the
    resolver falls back deterministically. Same client/timeout pattern as
    semantic_reconciliation.build_llm_call: dedicated short-timeout client,
    anthropic imported inside, usage logged best-effort."""
    try:
        import anthropic
        client = anthropic.Anthropic(timeout=timeout)
    except Exception as e:                  # noqa: BLE001 — fail to deterministic
        print(f"[radar-preview] llm client unavailable (deterministic only): {e}")
        return None

    def _call(compact):
        prompt = _RESOLVER_PROMPT + json.dumps(compact or {}, ensure_ascii=False)
        resp = client.messages.create(
            model=model, max_tokens=500, temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        try:
            from claude_usage import log as _ulog
            _ulog(resp, caller='radar_preview', model=model)
        except Exception:
            pass
        return resp.content[0].text

    return _call


# --- enrichment ----------------------------------------------------------------

def _enrich_source_ids(db, user_id, items):
    """Attach `_source_gmail_id` (in-memory only, never persisted) to each
    radar item: the source_email_id of its MOST RECENT linked observation.
    Queries are bounded: one observations read for the user + one obs_links
    read per item (links come back newest-first from the DB)."""
    try:
        obs_by_id = {o.get('obs_id'): o
                     for o in db.get_observations_for_user(user_id)}
    except Exception as e:                  # noqa: BLE001
        print(f"[radar-preview] observation read failed (no links): {e}\n"
              f"{traceback.format_exc()}")
        return items
    for item in items:
        try:
            for link in db.get_obs_links_for_item(item.get('item_id')):
                obs = obs_by_id.get(link.get('obs_id'))
                if obs and obs.get('source_email_id'):
                    item['_source_gmail_id'] = str(obs['source_email_id'])
                    break
        except Exception as e:              # noqa: BLE001
            print(f"[radar-preview] link read failed for "
                  f"{item.get('item_id')}: {e}")
    return items


# --- durable store ingestion (Failure-1 fix, 2026-06-10) -----------------------

def _load_durable_store(db, user_id, parsed_data):
    """The durable-store half of the radar's input: production's memory.

    resolve_run only sees THIS run's freshly parsed mail; everything already
    stored in pending_events / action_items (what production renders via
    parsed_data['coming_up'] + the open-action-items fetch) must ALSO become
    observations, or whole parties go missing from the preview.

    Returns {'events': [...], 'action_items': [...]}:
      * events: parsed_data['coming_up'] when the pipeline provided it (it is
        already filtered/deduped); otherwise the coming_up-equivalent straight
        from the DB (db.get_week_ahead_events) so the admin QA trigger —
        which passes parsed_data={} — gets parity with the morning run.
      * action_items: always db.get_open_action_items (the same durable
        accessor production uses); these become deadline/dateless
        observations.

    Every fetch is defensive/fail-open: a broken read returns [] for that
    half and never kills the preview.
    """
    pd = parsed_data if isinstance(parsed_data, dict) else {}
    events = pd.get('coming_up')
    if not isinstance(events, (list, tuple)):
        try:
            events = db.get_week_ahead_events(user_id) or []
        except Exception as e:              # noqa: BLE001 — fail-open
            print(f"[radar-preview] store events fetch failed (fail-open): "
                  f"{e}\n{traceback.format_exc()}")
            events = []
    try:
        actions = db.get_open_action_items(user_id) or []
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-preview] store actions fetch failed (fail-open): "
              f"{e}\n{traceback.format_exc()}")
        actions = []
    return {'events': list(events), 'action_items': list(actions)}


def _merge_resolve_summaries(fresh, store):
    """One combined summary for the response: int counters sum; the store
    pass's full summary rides along under 'store' for debuggability."""
    out = dict(fresh or {})
    for k, v in (store or {}).items():
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and isinstance(out.get(k), (int, float)):
            out[k] = out[k] + v
    out['store'] = dict(store or {})
    return out


# --- extract-powered pipeline (2026-06-12 rebuild) ------------------------------

def _claim_exists(db, send_key):
    """True when a code_test_sends claim row already exists for this key.
    Read-only; False on any failure (callers fall back to the v1 key)."""
    with db._connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM code_test_sends WHERE send_key = ?",
            (send_key,)).fetchone()
    return row is not None


def _release_send_claim(db, send_key):
    """Best-effort release of a burned per-day send claim (the send itself
    failed after the claim was taken) so a same-day retry can still send."""
    try:
        with db._connection() as conn:
            conn.execute("DELETE FROM code_test_sends WHERE send_key = ?",
                         (send_key,))
    except Exception as e:                  # noqa: BLE001 — best-effort
        print(f"[radar-preview] send-claim release failed for "
              f"{send_key}: {e}")


def _claim_daily_send(db, user_email, today):
    """(claimed, claim_key). Atomic first-sender-wins claim for today's NEW
    email. Fail-OPEN: when the claim machinery itself breaks, we send (a
    rare duplicate beats a missing preview) and return no key."""
    claim_key = SEND_CLAIM_FMT.format(
        email=(user_email or '').lower().strip(), day=today)
    try:
        return db.claim_code_test_send(
            claim_key, (user_email or '').lower().strip()), claim_key
    except Exception as e:                  # noqa: BLE001 — fail-open to send
        print(f"[radar-preview] send-dedup claim failed (sending anyway): "
              f"{e}\n{traceback.format_exc()}")
        return True, None


def _count_extract_observations(db, user_id):
    """How many doc_ref='extract' observations this user has — the proof
    that the extract pipeline ever completed a write for them."""
    with db._connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM observations "
            "WHERE user_id = ? AND doc_ref = 'extract'",
            (user_id,)).fetchone()
    return int(row[0]) if row else 0


def _migration_claim_key(db, user_id, v1_key):
    """The claim key to actually use for a one-time migration step.

    Normally the v1 key. Bumped to ':v2' ONLY when the v1 claim was BURNED
    WITHOUT COMPLETING: the v1 claim row exists but the user has ZERO
    doc_ref='extract' observations (the 2026-06-12 boot-send failure mode —
    claims taken, store wiped, then the pipeline died before extraction
    wrote anything). Once any extraction completes (extract observations
    exist), this returns the v1 key forever and v2 is never claimed.

    Fail-open: any read failure returns the v1 key (the safe, no-rearm
    behavior)."""
    try:
        if not _claim_exists(db, v1_key):
            return v1_key
        if _count_extract_observations(db, user_id) > 0:
            return v1_key
        if v1_key.endswith(':v1'):
            return v1_key[:-3] + ':v2'
        return v1_key + ':v2'
    except Exception as e:                  # noqa: BLE001 — fail-open to v1
        print(f"[radar-preview] re-arm check failed (using v1): {e}\n"
              f"{traceback.format_exc()}")
        return v1_key


def _reset_radar_store(db, user_id):
    """One-time wipe of the contaminated (old-parser-fed) radar store: every
    non-dismissed radar item flips to status='dismissed',
    status_reason='superseded_by_extract_v1'. Recoverable, never deleted —
    observations and links stay intact. Returns the count dismissed."""
    n = 0
    try:
        for item in db.get_radar_items_for_user(user_id):
            if (item.get('status') or 'active') == 'dismissed':
                continue
            try:
                db.update_radar_item_status(
                    item['item_id'], 'dismissed',
                    reason='superseded_by_extract_v1')
                n += 1
            except Exception as e:          # noqa: BLE001
                print(f"[radar-preview] reset failed for "
                      f"{item.get('item_id')}: {e}")
    except Exception as e:                  # noqa: BLE001
        print(f"[radar-preview] reset read failed: {e}\n"
              f"{traceback.format_exc()}")
    return n


def _backfill_processed_rows(db, user_id, days=BACKFILL_DAYS,
                             cap=BACKFILL_CAP):
    """The last ``days`` days of processed_emails (newest first, capped at
    ``cap``) — the one-time backfill corpus. Read-only; [] on any failure."""
    rows = []
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """SELECT email_id, subject, sender, processed_at
                   FROM processed_emails
                   WHERE user_id = ?
                     AND processed_at >= datetime('now', ?)
                   ORDER BY processed_at DESC LIMIT ?""",
                (user_id, f'-{int(days)} days', int(cap)))
            for r in cur.fetchall():
                rows.append({'email_id': r[0], 'subject': r[1],
                             'sender': r[2]})
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-preview] backfill query failed: {e}\n"
              f"{traceback.format_exc()}")
    return rows


def _backfill_docs(db, user_id, gmail_client, exclude_ids):
    """Fetch full bodies for the backfill corpus via the SAME path the
    shadow harness uses (gmail_client._get_email_details: body + inlined
    attachments). Skips ids already in this run's scan. Per-email
    fail-open."""
    docs = []
    for row in _backfill_processed_rows(db, user_id):
        gid = row['email_id']
        if not gid or gid in exclude_ids:
            continue
        try:
            details = gmail_client._get_email_details(gid)
        except Exception as e:              # noqa: BLE001 — keep going
            print(f"[radar-preview] backfill fetch failed for {gid}: {e}\n"
                  f"{traceback.format_exc()}")
            details = None
        if not details:
            continue
        docs.append({'id': gid,
                     'sender': details.get('sender') or row['sender'],
                     'subject': details.get('subject') or row['subject'],
                     'date': details.get('date'),
                     'body': (details.get('body')
                              or details.get('snippet') or '')})
    return docs


def _future_unextracted_sources(db, user_id, today, cap=FUTURE_BACKFILL_CAP):
    """Distinct source emails behind FUTURE-dated durable rows
    (pending_events with start_time strictly after ``today``) that the
    extract pipeline has never produced an observation for. Newest first
    (by the newest pending row per source), capped. Returns
    (gmail_ids, no_source_count) where no_source_count is how many future
    rows carry NO source_email_id (skipped — nothing to re-read).
    Read-only; ([], 0) on any failure."""
    ids, no_src = [], 0
    day = str(today)[:10]
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """SELECT pe.source_email_id, MAX(pe.created_at) AS newest
                   FROM pending_events pe
                   WHERE pe.user_id = ?
                     AND pe.source_email_id IS NOT NULL
                     AND pe.source_email_id != ''
                     AND substr(pe.start_time, 1, 10) > ?
                     AND NOT EXISTS (
                         SELECT 1 FROM observations o
                         WHERE o.user_id = pe.user_id
                           AND o.source_email_id = pe.source_email_id
                           AND o.doc_ref IN ('extract', 'store-extract'))
                   GROUP BY pe.source_email_id
                   ORDER BY newest DESC, pe.source_email_id DESC
                   LIMIT ?""",
                (user_id, day, int(cap)))
            ids = [str(r[0]) for r in cur.fetchall()]
            cur.execute(
                """SELECT COUNT(*) FROM pending_events
                   WHERE user_id = ?
                     AND (source_email_id IS NULL OR source_email_id = '')
                     AND substr(start_time, 1, 10) > ?""",
                (user_id, day))
            row = cur.fetchone()
            no_src = int(row[0]) if row else 0
    except Exception as e:                  # noqa: BLE001 — fail-open to []
        print(f"[radar-preview] future-relevance query failed: {e}\n"
              f"{traceback.format_exc()}")
    return ids, no_src


def _future_relevance_docs(db, user_id, user_email, gmail_client,
                           exclude_ids, today, trace=None):
    """The FUTURE-RELEVANCE backfill pass: fetch + return docs for future-
    dated durable rows whose source email the extractor has never read.

    Exactly-once per (email-account, source_email_id) via the
    'extract-src:<user>:<gmail_id>' claim — each old email is re-read at
    most once ever, no matter how many runs see it as a candidate. The
    claim is taken BEFORE the fetch (atomic across racing lanes); a fetch
    that RAISES releases the claim so a transient Gmail failure still
    recovers on the next run, while a fetch that returns nothing (email
    deleted) keeps the claim burned. Per-email fail-open."""
    docs = []
    gids, no_src = _future_unextracted_sources(db, user_id, today)
    if no_src:
        print(f"[radar-preview] future-relevance: skipped {no_src} future "
              f"durable row(s) with no source id for {user_email}")
    claimed = 0
    for gid in gids:
        if gid in exclude_ids:
            continue
        claim_key = FUTURE_SRC_CLAIM_FMT.format(email=user_email, gmail_id=gid)
        try:
            if not db.claim_code_test_send(claim_key, user_email):
                continue        # already read once, ever — never again
        except Exception as e:              # noqa: BLE001 — fail closed
            # No claim, no re-read: an unclaimable email is skipped this
            # run rather than risking an unbounded re-read loop.
            print(f"[radar-preview] future-relevance claim failed for "
                  f"{gid} (skipped): {e}")
            continue
        claimed += 1
        try:
            details = gmail_client._get_email_details(gid)
        except Exception as e:              # noqa: BLE001 — retry next run
            print(f"[radar-preview] future-relevance fetch failed for "
                  f"{gid} (claim released for retry): {e}\n"
                  f"{traceback.format_exc()}")
            _release_send_claim(db, claim_key)
            continue
        if not details:
            continue                        # email gone — claim stays burned
        docs.append({'id': gid,
                     'sender': details.get('sender') or '',
                     'subject': details.get('subject') or '',
                     'date': details.get('date'),
                     'body': (details.get('body')
                              or details.get('snippet') or '')})
    _trace(trace, 'future-relevance',
           note=f'{len(gids)} candidate(s), {claimed} claimed, '
                f'{len(docs)} doc(s) fetched, {no_src} no-source row(s)')
    if gids:
        print(f"[radar-preview] future-relevance for {user_email}: "
              f"{len(gids)} candidate(s), {len(docs)} doc(s) fetched")
    return docs


def _extract_roster(db, user_id):
    """Registered kids (name/school/camp/grade) for the extraction prompt.
    Same shape as radar_extract_shadow._load_roster; fail-open to []."""
    roster = []
    try:
        for c in (db.get_user_children(user_id) or []):
            roster.append({
                'name': c.get('name'),
                'school': c.get('school'),
                'camp': c.get('camp'),
                'grade': c.get('current_grade') or c.get('grade'),
            })
    except Exception as e:                  # noqa: BLE001
        print(f"[radar-preview] roster load failed: {e}")
    return roster


def _run_doc(email):
    """One of this run's scanned email dicts -> the extractor doc shape."""
    if not isinstance(email, dict):
        return None
    gid = email.get('id') or email.get('gmail_id')
    if not gid:
        return None
    return {'id': str(gid),
            'sender': email.get('sender') or '',
            'subject': email.get('subject') or '',
            'date': email.get('date'),
            'body': email.get('body') or email.get('snippet') or ''}


def _run_extract_pipeline(db, user, today, emails, gmail_client,
                          extract_llm_call, resolver_llm_call, trace=None):
    """read -> resolve: extract THIS run's scanned emails (plus the one-time
    backfill) with radar_extract, then resolve the things into the radar
    store via radar_resolver.resolve_things. The one-time store reset claim
    fires FIRST (order-safe: reset -> backfill -> normal run). Returns the
    resolve summary (or a skip marker when no extraction is possible).

    Claims are only taken when the work they gate can actually run this
    call: no claims without an LLM; no backfill claim without a Gmail
    client. Everything is fail-open — any failure leaves the store as-is
    and the brief renders from what exists."""
    user_id = user.get('id')
    user_email = (user.get('email') or '').lower().strip()

    if extract_llm_call is None:
        try:
            from radar_extract import build_llm_call
            extract_llm_call = build_llm_call()
        except Exception as e:              # noqa: BLE001 — fail-open
            print(f"[radar-preview] extract llm unavailable "
                  f"(render-only run): {e}\n{traceback.format_exc()}")
            _trace(trace, 'extract-llm', exc=e)
            extract_llm_call = None
    if extract_llm_call is None:
        _trace(trace, 'extract-llm', note='unavailable — render-only run, '
                                          'no claims taken')
        return {'status': 'skipped', 'reason': 'no_extract_llm'}

    # 1. One-time contaminated-store wipe (BEFORE the backfill).
    # _migration_claim_key re-arms a ':v2' key when the v1 claim was burned
    # without the extraction ever completing (zero extract observations) —
    # the 2026-06-12 boot-send failure left exactly that state behind.
    reset_key = _migration_claim_key(
        db, user_id, RESET_CLAIM_FMT.format(email=user_email))
    _trace(trace, 'reset-key', note=reset_key)
    try:
        if db.claim_code_test_send(reset_key, user_email):
            n = _reset_radar_store(db, user_id)
            print(f"[radar-preview] reset ({reset_key}): dismissed {n} "
                  f"pre-extract radar item(s) for {user_email} "
                  f"(superseded_by_extract_v1)")
            _trace(trace, 'reset', note=f'claimed {reset_key}; '
                                        f'dismissed {n} item(s)')
    except Exception as e:                  # noqa: BLE001
        print(f"[radar-preview] reset claim failed (non-fatal): {e}\n"
              f"{traceback.format_exc()}")
        _trace(trace, 'reset', exc=e)

    # 2. This run's docs + the one-time 14-day backfill.
    docs = []
    seen_ids = set()
    for email in (emails or []):
        doc = _run_doc(email)
        if doc and doc['id'] not in seen_ids:
            seen_ids.add(doc['id'])
            docs.append(doc)
    if gmail_client is not None:
        bf_key = _migration_claim_key(
            db, user_id, BACKFILL_CLAIM_FMT.format(email=user_email))
        _trace(trace, 'backfill-key', note=bf_key)
        try:
            if db.claim_code_test_send(bf_key, user_email):
                bf = _backfill_docs(db, user_id, gmail_client, seen_ids)
                print(f"[radar-preview] backfill ({bf_key}): extracted "
                      f"corpus of {len(bf)} email(s) for {user_email}")
                _trace(trace, 'backfill', note=f'claimed {bf_key}; '
                                               f'{len(bf)} doc(s) fetched')
                docs.extend(bf)
        except Exception as e:              # noqa: BLE001
            print(f"[radar-preview] backfill claim failed (non-fatal): {e}\n"
                  f"{traceback.format_exc()}")
            _trace(trace, 'backfill', exc=e)
    else:
        _trace(trace, 'backfill', note='no gmail client — backfill claim '
                                       'not taken')

    # 2.5. FUTURE-RELEVANCE backfill (every run, not one-time): durable
    # rows dated after today whose source email the extractor has never
    # read (e.g. camp-guide emails older than the 14-day window) get that
    # email fetched + extracted, exactly once ever per source via the
    # extract-src claim. Cheap query; normally 0 after the first pass.
    if gmail_client is not None:
        try:
            fr_docs = _future_relevance_docs(
                db, user_id, user_email, gmail_client,
                seen_ids | {d['id'] for d in docs}, today, trace=trace)
            docs.extend(fr_docs)
        except Exception as e:              # noqa: BLE001 — non-fatal
            print(f"[radar-preview] future-relevance pass failed "
                  f"(non-fatal): {e}\n{traceback.format_exc()}")
            _trace(trace, 'future-relevance', exc=e)
    else:
        _trace(trace, 'future-relevance', note='no gmail client — skipped, '
                                               'no claims taken')

    # 3. Extract (one Claude call per doc) -> resolve. Per-doc fail-open:
    # one bad doc (or an SDK exception extract_document didn't swallow)
    # never kills the rest of the corpus.
    from radar_extract import extract_document
    roster = _extract_roster(db, user_id)
    extracted = []
    extract_errors = 0
    for doc in docs:
        try:
            res = extract_document(doc, roster, extract_llm_call,
                                   today=today)
        except Exception as e:              # noqa: BLE001 — keep going
            extract_errors += 1
            print(f"[radar-preview] extract crashed for {doc.get('id')}: "
                  f"{e}\n{traceback.format_exc()}")
            _trace(trace, f"extract:{doc.get('id')}", exc=e)
            continue
        if res['meta'].get('error'):
            extract_errors += 1
            _trace(trace, f"extract:{doc.get('id')}",
                   note=f"meta.error: {res['meta']['error']}")
        if res['things']:
            extracted.append((doc, res['things']))
    _trace(trace, 'extract',
           note=f'{len(docs)} doc(s), {len(extracted)} with things, '
                f'{extract_errors} error(s)')

    from radar_resolver import resolve_things
    summary = resolve_things(db, user_id, user_email, extracted, today,
                             llm_call=resolver_llm_call)
    summary['extract_docs'] = len(docs)
    summary['extract_errors'] = extract_errors

    # Gate 4 parity clock (2026-06-14) — OFF by default. The founder flips
    # RADAR_PARITY_LOG_ENABLED to start the ~5-day soak: resolve THIS run's
    # extracted docs passes-on vs passes-off on EPHEMERAL DBs and log any
    # divergence. Never touches the real store; fail-open (never breaks the
    # preview). ~5 clean days => the consolidation passes are provably
    # redundant and safe to delete.
    try:
        from radar_parity import parity_enabled, log_parity_from_extracted
        if parity_enabled():
            _kids = [c.get('name') for c in (db.get_user_children(user_id) or [])
                     if c.get('name')]
            _rec = log_parity_from_extracted(extracted, user_email, today,
                                             resolver_llm_call, _kids)
            print(f"[radar-parity] {user_email}: diverged={_rec['diverged']} "
                  f"on={_rec['n_on']} off={_rec['n_off']}")
    except Exception as _pe:                # noqa: BLE001 — never break preview
        print(f"[radar-parity] non-fatal: {_pe}")
    return summary


# --- public entry ---------------------------------------------------------------

def run_preview(db, user, parsed_data, send=True, emails=None,
                gmail_client=None, extract_llm_call=None,
                trace=None, send_dedup=True) -> dict:
    """Resolve this run's parsed_data into the radar store, build the brief,
    and (optionally) email it to the user's OWN address.

    Persists nothing beyond what resolve_run writes (observations / items /
    links). Returns {'resolved': ..., 'brief': {subject, bytes,
    section_counts, trimmed}, 'sent': bool, 'send_deduped': bool} or
    {'error': ..., 'traceback': ...} on any failure. Never raises.

    ``send_dedup`` (default True): take the per-(email, user-local-day)
    send claim before sending, so two same-boot lanes (the digest-run hook
    and the preview probe) can never both email the NEW digest — the first
    one wins, the second builds without sending (sent=False,
    send_deduped=True). Pass False for the founder's explicit
    /admin/radar/preview trigger, which must always send.

    ``trace`` (probe mode): pass a list and every stage checkpoint + every
    captured exception (WITH full traceback) is appended to it — the preview
    probe emails that trail to the founder. None (the default) costs nothing.
    """
    # RADAR ABANDONED (2026-07-06): hard no-op. Guarantees no "NEW" preview email
    # can send from ANY caller — including account_diagnostics' probe, which calls
    # run_preview directly and bypasses preview_enabled(). Returns the skip-shape
    # callers already handle (.get('error') is None, sent is False), so the digest
    # hook and probe both continue cleanly without emailing anything.
    return {'sent': False, 'send_deduped': False, 'abandoned': True,
            'error': None, 'resolved': None, 'brief': {}}
    try:
        user = user or {}
        user_id = user.get('id')
        user_email = (user.get('email') or '').strip()
        if not user_id or not user_email:
            return {'error': 'missing user id or email'}
        user_tz = user.get('timezone') or 'America/New_York'

        # Today anchored to the USER'S timezone — same derivation as the
        # [radar-export] snapshot hook in main.py.
        from time_utils import today_iso
        today = today_iso(user_tz)

        llm_call = build_resolver_llm_call()
        if EXTRACT_POWERED:
            # 2026-06-12 rebuild: the radar reads MAIL, not the old parser's
            # stored fragments. parsed_data and the durable store are NOT
            # ingested — radar_extract over this run's emails (+ one-time
            # backfill) is the sole source. The comparator keeps comparing
            # radar vs the shipped-old snapshot elsewhere (digest_qa).
            resolved = _run_extract_pipeline(
                db, user, today, emails, gmail_client,
                extract_llm_call, llm_call, trace=trace)
        else:
            from radar_resolver import resolve_run
            # resolve_run internally finishes with sync_status_from_legacy
            # (its status_synced count is in the summary), so the user's
            # dismiss/hide/done verbs on the OLD digest are mirrored before
            # we render.
            resolved = resolve_run(db, user_id, user_email, parsed_data,
                                   today, llm_call=llm_call)

            # Failure-1 fix (2026-06-10): ALSO resolve the durable store
            # (coming_up + open action items) through the SAME resolve
            # path — deterministic attach keeps daily re-runs idempotent,
            # and items the fresh parse just created absorb their store
            # twins instead of duplicating. Store observations are stamped
            # doc_ref='store'.
            store_pd = _load_durable_store(db, user_id, parsed_data)
            if store_pd['events'] or store_pd['action_items']:
                # llm_call=None ALWAYS: the store pass is deterministic-
                # attach only. The first ingestion of a populated store can
                # carry ~100 ambiguous rows — one LLM call each (observed
                # 94 sequential calls in a probe). Deterministic attach is
                # what keeps the store pass idempotent; ambiguous leftovers
                # just become new items. Only the fresh-parse pass above
                # spends LLM calls.
                store_resolved = resolve_run(db, user_id, user_email,
                                             store_pd, today, llm_call=None,
                                             doc_ref='store')
                resolved = _merge_resolve_summaries(resolved, store_resolved)

        _trace(trace, 'resolve',
               note=json.dumps({k: v for k, v in (resolved or {}).items()
                                if not isinstance(v, dict)}, default=str))

        items = db.get_radar_items_for_user(user_id, status='active')
        _enrich_source_ids(db, user_id, items)

        first_name = (user.get('display_name') or '').strip().split(' ')[0] or None
        try:
            kid_names = [c.get('name') for c in
                         (db.get_user_children(user_id) or []) if c.get('name')]
        except Exception:                   # noqa: BLE001 — roster is cosmetic
            kid_names = []

        # User-tz clock for the brief's greeting + elapsed-Today handling
        # (Failure-2 fix, 2026-06-10). Fail-open: a broken clock read just
        # means the date-only brief (the pre-`now` behavior).
        now_local = None
        try:
            import time_utils
            now_local = time_utils.local_now(user_tz)
        except Exception as e:              # noqa: BLE001 — cosmetic, fail-open
            print(f"[radar-preview] clock read failed (date-only brief): {e}")

        from radar_brief import build_brief
        brief = build_brief(items, today, user_first_name=first_name,
                            kid_names=kid_names, user_id=user_id,
                            base_url='https://dailynest.io', now=now_local)
        _trace(trace, 'brief',
               note=f"subject={brief.get('subject')!r} "
                    f"bytes={brief.get('bytes')} items={len(items)}")

        sent = False
        send_deduped = False
        if send:
            claim_key = None
            if send_dedup:
                claimed, claim_key = _claim_daily_send(db, user_email, today)
                if not claimed:
                    # Another lane already sent today's NEW email (the
                    # same-boot race: digest-run hook vs preview probe).
                    # The store work above still ran (deterministic attach,
                    # no dup); only the duplicate email is suppressed.
                    send_deduped = True
                    _trace(trace, 'send',
                           note=f'deduped — NEW email already sent today '
                                f'({claim_key}); no duplicate sent')
                    print(f"[radar-preview] send deduped for {user_email}: "
                          f"today's NEW email already sent ({claim_key})")
            if not send_deduped:
                # Same send function + from-address idiom as the production
                # digest (email_service.send_email, default
                # digest@dailynest.io sender). Recipient is the user's OWN
                # address ONLY — never digest_recipients / co-parents.
                from email_service import send_email as sendgrid_send
                try:
                    sendgrid_send(
                        to=user_email,
                        subject=brief['subject'],
                        html_body=brief['html'],
                        text_body=brief['text'],
                        extra_headers={
                            'List-Unsubscribe': '<https://dailynest.io/settings>',
                            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                        },
                    )
                except Exception:
                    # The claim was taken but no email went out — release it
                    # so a same-day retry can still deliver, then let the
                    # outer handler report the failure.
                    if claim_key:
                        _release_send_claim(db, claim_key)
                    raise
                sent = True
                _trace(trace, 'send', note=f'ok -> {user_email}')

        return {
            'resolved': resolved,
            'brief': {
                'subject': brief['subject'],
                'bytes': brief['bytes'],
                'section_counts': brief['section_counts'],
                'trimmed': brief['trimmed'],
            },
            'sent': sent,
            'send_deduped': send_deduped,
        }
    except Exception as e:                  # noqa: BLE001 — callers treat as non-fatal
        tb = traceback.format_exc()
        print(f"[radar-preview] run_preview failed: {e}\n{tb}")
        _trace(trace, 'run_preview', exc=e)
        return {'error': str(e), 'traceback': tb}
