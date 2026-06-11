"""Radar preview — Task R3 (fast route): the founder side-by-side orchestrator.

After the production digest has shipped, this module resolves the run's
parsed_data into the persistent radar store and sends the radar-built brief
(radar_brief.build_brief) to the USER'S OWN ADDRESS ONLY — never to digest
recipients or co-parents. The founder reads both emails every morning and
flags misses (Task R4 loop).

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

PREVIEW_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',         # founder
    'beckykatzdavis@gmail.com',       # friendly cohort, added 2026-06-10 on founder ask
    'jpkafenbaum@gmail.com',          # friendly cohort, added 2026-06-10 on founder ask
    'rachel.senio@gmail.com',         # friendly cohort, added 2026-06-10 on founder ask
    'samanthasrappaport@gmail.com',   # friendly cohort, added 2026-06-10 on founder ask
})

# Same model constant as semantic_reconciliation.build_llm_call — the Tier B
# call shape this resolver fallback mirrors. Migrated 2026-06-10 off the
# retiring claude-sonnet-4-20250514 (retired June 15, 2026) along with all
# other callers; keep in sync with config.yaml's claude.model.
RESOLVER_MODEL = 'claude-sonnet-4-6'


def preview_enabled(user_email) -> bool:
    """True when the radar preview should run for this user.

    RADAR_PREVIEW_ENABLED is a kill switch read at CALL time (Render env-var
    flips take effect without a deploy): 0/false/no/off forces OFF for
    everyone. Otherwise: allowlisted emails only.
    """
    v = (os.environ.get('RADAR_PREVIEW_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    return (user_email or '').lower().strip() in PREVIEW_ALLOWLIST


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
        print(f"[radar-preview] observation read failed (no links): {e}")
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
            print(f"[radar-preview] store events fetch failed (fail-open): {e}")
            events = []
    try:
        actions = db.get_open_action_items(user_id) or []
    except Exception as e:                  # noqa: BLE001 — fail-open
        print(f"[radar-preview] store actions fetch failed (fail-open): {e}")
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


# --- public entry ---------------------------------------------------------------

def run_preview(db, user, parsed_data, send=True) -> dict:
    """Resolve this run's parsed_data into the radar store, build the brief,
    and (optionally) email it to the user's OWN address.

    Persists nothing beyond what resolve_run writes (observations / items /
    links). Returns {'resolved': ..., 'brief': {subject, bytes,
    section_counts, trimmed}, 'sent': bool} or {'error': ...} on any failure.
    Never raises.
    """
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

        from radar_resolver import resolve_run
        llm_call = build_resolver_llm_call()
        # resolve_run internally finishes with sync_status_from_legacy (its
        # status_synced count is in the summary), so the user's dismiss/hide/
        # done verbs on the OLD digest are mirrored before we render.
        resolved = resolve_run(db, user_id, user_email, parsed_data, today,
                               llm_call=llm_call)

        # Failure-1 fix (2026-06-10): ALSO resolve the durable store
        # (coming_up + open action items) through the SAME resolve path —
        # deterministic attach keeps daily re-runs idempotent, and items the
        # fresh parse just created absorb their store twins instead of
        # duplicating. Store observations are stamped doc_ref='store'.
        store_pd = _load_durable_store(db, user_id, parsed_data)
        if store_pd['events'] or store_pd['action_items']:
            # llm_call=None ALWAYS: the store pass is deterministic-attach
            # only. The first ingestion of a populated store can carry ~100
            # ambiguous rows — one LLM call each (observed 94 sequential
            # calls in a probe). Deterministic attach is what keeps the
            # store pass idempotent; ambiguous leftovers just become new
            # items. Only the fresh-parse pass above spends LLM calls.
            store_resolved = resolve_run(db, user_id, user_email, store_pd,
                                         today, llm_call=None,
                                         doc_ref='store')
            resolved = _merge_resolve_summaries(resolved, store_resolved)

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

        sent = False
        if send:
            # Same send function + from-address idiom as the production
            # digest (email_service.send_email, default digest@dailynest.io
            # sender). Recipient is the user's OWN address ONLY — never
            # digest_recipients / co-parents.
            from email_service import send_email as sendgrid_send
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
            sent = True

        return {
            'resolved': resolved,
            'brief': {
                'subject': brief['subject'],
                'bytes': brief['bytes'],
                'section_counts': brief['section_counts'],
                'trimmed': brief['trimmed'],
            },
            'sent': sent,
        }
    except Exception as e:                  # noqa: BLE001 — callers treat as non-fatal
        print(f"[radar-preview] run_preview failed: {e}")
        return {'error': str(e)}
