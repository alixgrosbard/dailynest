"""judge_sweep — after-send DURABLE-JUDGMENT sweep over already-stored items.

The in-digest judge consumer (``judge_consumer.apply_judge``) only judges the
render-priority HEAD of each list on a given send, so a heavy inbox's overflow
ships unjudged and a verdict is ephemeral (recomputed every send). This sweep
PERSISTS judgment: it reviews a capped batch of the user's currently-renderable
stored rows ONCE (the ``judge_reviewed_at`` marker drains the backlog across
days), applying the SAME judge with the SAME context (``build_kids_context``) and
the SAME extended fulfill floor as the consumer, then either hides a confident
drop (recoverable, reason ``judge_relevance``) or stamps the row reviewed + keeps
it. Runs AFTER the send — never blocks delivery.

Structural mirror of ``radar_critic_sweep`` (founder-first flag, capped batch,
per-row marker, dry-run, greppable ``[judge-sweep]`` logs). Differences the
red-team required:
  * BOUNDED PARALLEL judge pool (reuses the consumer's thread-pool shape) — never
    a sequential 40-call loop (F8 / worker-pin).
  * SAME entity build + kids/detected-camps context as the consumer (F4a).
  * BODY CONTEXT (F4b): an optional ``source_fetcher(source_email_id) -> str`` so
    the judge can enrich on the real Gmail body the durable store never keeps.

CONSERVATIVE RULE — a 'drop' verdict may hide ONLY IF:
  1. the extended fulfill floor does NOT fire, AND
  2. the body was available OR the judge did not request enrichment, AND
  3. the row's ``child_name`` does NOT resolve to a registered kid, UNLESS the
     drop is marketing/solicitation-class (adjudication finding:
     registered-kid + logistics = the real class).
Otherwise the row is KEPT and stamped ``judge_reviewed_at`` (reviewed once, not
hidden). Fully fail-open: any error leaves the store untouched; never raises.
"""

from __future__ import annotations

import os

import judge_consumer as jc

FOUNDER_EMAIL = 'alixgrosbard@gmail.com'
DEFAULT_LIMIT = 40


def sweep_allowlist() -> frozenset:
    """Founder + the radar preview cohort — same first accounts the critic sweep
    runs for."""
    emails = {FOUNDER_EMAIL}
    try:
        from preview_allowlist import PREVIEW_ALLOWLIST
        emails |= set(PREVIEW_ALLOWLIST)
    except Exception:                       # noqa: BLE001 — shrink to founder
        pass
    return frozenset(e.lower().strip() for e in emails)


def sweep_scope() -> str:
    """Rollout scope for the durable-judgment sweep, read at CALL time so a
    Render env flip ramps the backlog-drain fleet-wide WITHOUT a code change.

    JUDGE_SWEEP_SCOPE:
      * 'fleet'            -> every user (subject to the DURABLE_JUDGMENT_ENABLED
                             kill switch below).
      * anything else /
        unset (default)    -> 'founder' — the current behavior: only the
                             sweep_allowlist() cohort (founder + the empty
                             PREVIEW_ALLOWLIST).
    Fail-open to 'founder' on any error (never widens on a parse error)."""
    try:
        v = (os.environ.get('JUDGE_SWEEP_SCOPE') or '').strip().lower()
        return 'fleet' if v == 'fleet' else 'founder'
    except Exception:  # noqa: BLE001 — fail-open to the narrow scope
        return 'founder'


def sweep_enabled(user_email) -> bool:
    """Scope gate + global kill switch, both read at CALL time (a Render env-var
    flip takes effect on the next run). DURABLE_JUDGMENT_ENABLED set to
    0/false/no/off forces OFF for everyone (the kill switch always wins).
    Otherwise membership depends on JUDGE_SWEEP_SCOPE: 'fleet' = every user;
    default 'founder' = the sweep_allowlist() cohort only. Default OFF (an unset
    scope + a non-allowlisted email = OFF)."""
    v = (os.environ.get('DURABLE_JUDGMENT_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    if sweep_scope() == 'fleet':
        # Fleet ramp: every user with a non-empty email. The kill switch above
        # is still the one-flip global OFF.
        return bool((user_email or '').strip())
    return (user_email or '').lower().strip() in sweep_allowlist()


def _child_resolves_registered(child_name, children) -> bool:
    """True iff `child_name` (a stored attribution cell, possibly comma-multi
    like 'Lucie,Jack') resolves to at least one REGISTERED kid. Exact first-name
    token match against the roster so 'Family'/'Both'/'Unknown'/an unregistered
    name never counts. Fail-open FALSE only on error (the caller treats a
    registered kid as protection, so a spurious True would OVER-protect — safe
    for a hide feature; we still prefer accuracy)."""
    try:
        from attribution_rules import _registered_first_names
        reg = {low for (low, _disp) in _registered_first_names(children)}
        if not reg:
            return False
        for tok in str(child_name or '').split(','):
            t = tok.strip().lower()
            if not t:
                continue
            first = t.split()[0] if t.split() else t
            if first in reg:
                return True
        return False
    except Exception:                       # noqa: BLE001
        return False


def _default_judge_fn(client, model, user_id):
    """Wrap judgment_layer.judge_entity_enriched into the (ent, kids,
    source_fetcher) -> verdict shape the sweep drives. Kept injectable so tests
    can pass a deterministic judge without an LLM."""
    import judgment_layer as jl

    def _fn(ent, kids, source_fetcher):
        return jl.judge_entity_enriched(
            ent, kids, client, model, source_fetcher=source_fetcher,
            user_id=user_id)
    return _fn


def sweep_user(db, user_id, user_email, client=None, model=None,
               limit=DEFAULT_LIMIT, source_fetcher=None, dry_run=False,
               judge_fn=None):
    """Judge a capped batch of the user's stored renderable rows and persist the
    conservative verdict. Returns a summary dict. Never raises.

    `source_fetcher(source_email_id) -> str|None` supplies the real email body
    for enrichment (F4b); pass None to run body-less (then a not-self-sufficient
    drop is always KEPT by the conservative rule). `judge_fn(ent, kids,
    source_fetcher) -> verdict` is injectable for tests; defaults to the real
    enriched judge built from `client`/`model`."""
    summary = {'reviewed': 0, 'hidden': 0, 'kept': 0, 'errors': 0,
               'would_hide': 0, 'fulfill_floor_kept': 0,
               'actionable_floor_kept': 0, 'participant_floor_kept': 0,
               'registered_kid_kept': 0, 'no_body_kept': 0, 'hide_items': []}
    try:
        # HAIKU-SHADOW per-run budget marker (2026-07-30): a sweep batch is a
        # run for the shadow's per-run cap. No-op when the flag is off.
        try:
            import judgment_layer as _jl_sb
            _jl_sb.shadow_begin_run()
        except Exception:  # noqa: BLE001
            pass
        kids = jc.build_kids_context(db, user_id)
        children = []
        try:
            children = db.get_user_children(user_id) or []
        except Exception as _ce:            # noqa: BLE001
            print(f"[judge-sweep] roster load skipped: {_ce}")
        kid_first = []
        for k in (kids or []):
            nm = (k.get('name') or '').strip()
            if nm:
                kid_first.append(nm.split()[0])
        # PARTICIPANT FLOOR (JUDGE_PARTICIPANT_FLOOR, default OFF) — the SAME
        # keep-only floor the in-digest consumer applies. It has to live here
        # too: the sweep re-walks stored rows after the send, so a consumer-only
        # fix would just move the wrong hide a few hours later.
        participant_floor_on = jc._judge_participant_floor_enabled()
        org_names = jc.family_org_names(kids) if participant_floor_on else []

        batch = db.get_renderable_items_for_critic_sweep(
            user_id, limit=limit, marker_col='judge_reviewed_at')
        rows = ([('event', r) for r in (batch.get('events') or [])]
                + [('action', r) for r in (batch.get('actions') or [])])
        # USER-SUBMITTED CONTENT IS NEVER RELEVANCE-JUDGED — same exemption
        # as judge_consumer (founder 2026-07-30: the judge hid a camp date
        # she had photographed and texted in, so it never reached her
        # digest). The sweep runs the SAME judge over STORED rows, so
        # fixing only the consumer would leave this path able to hide her
        # own submissions hours later.
        _skipped_us = len(rows)
        rows = [(k, r) for k, r in rows if not jc._is_user_submitted(r)]
        _skipped_us -= len(rows)
        if _skipped_us:
            summary['skipped_user_submitted'] = _skipped_us
            print(f"[judge-sweep] skipped {_skipped_us} user-submitted row(s)")
        if not rows:
            print(f"[judge-sweep] user={user_email or user_id} nothing to review")
            return summary

        if judge_fn is None:
            judge_fn = _default_judge_fn(client, model, user_id)

        # ---- BOUNDED PARALLEL judge pool (F8): schedule the network-bound judge
        # calls across a small thread pool; apply verdicts below. Each call
        # fail-opens independently.
        def _judge_one(pair):
            kind, row = pair
            ent, full = jc._entity_in(row, kind == 'event')
            sid = row.get('source_email_id') or ''
            state = {'requested': False, 'body': False}

            def _fetch(_e, _sid=sid):
                # The judge calls this only when pass-1 is NOT self-sufficient,
                # i.e. it REQUESTED enrichment. Record that + whether a body came
                # back so the conservative rule can read both signals.
                state['requested'] = True
                body = ''
                if source_fetcher and _sid:
                    try:
                        body = (source_fetcher(_sid) or '').strip()
                    except Exception as _fe:  # noqa: BLE001
                        print(f"[judge-sweep] source_fetcher failed "
                              f"(non-fatal): {_fe}")
                        body = ''
                state['body'] = bool(body)
                return body

            try:
                v = judge_fn(ent, kids, _fetch)
                return (kind, row, ent, full, v, state, None)
            except Exception as e:          # noqa: BLE001 — fail-open per row
                return (kind, row, ent, full, None, state, e)

        import concurrent.futures as _cf
        try:
            _workers = int(os.environ.get('JUDGE_PARALLELISM', '6'))
        except (TypeError, ValueError):
            _workers = 6
        _workers = max(1, min(_workers, 12, len(rows)))
        results = []
        with _cf.ThreadPoolExecutor(max_workers=_workers) as _ex:
            for _fut in _cf.as_completed([_ex.submit(_judge_one, p) for p in rows]):
                results.append(_fut.result())

        for kind, row, ent, full, verdict, state, err in results:
            summary['reviewed'] += 1
            sid_row = (row.get('event_id') if kind == 'event'
                       else row.get('item_id'))
            title = ent.get('title') or ''

            if err is not None or verdict is None:
                # FAIL-OPEN: a judge error keeps the row (show). Stamp reviewed so
                # a persistently-erroring row doesn't re-cost every day.
                summary['errors'] += 1
                summary['kept'] += 1
                if not dry_run:
                    _mark_reviewed(db, user_id, kind, sid_row)
                if err is not None:
                    print(f"[judge-sweep] judge failed (FAIL-OPEN keep): {err}")
                continue

            rel = verdict.get('relevance', 'show')
            if rel != 'drop':
                summary['kept'] += 1
                if not dry_run:
                    _mark_reviewed(db, user_id, kind, sid_row)
                continue

            # rel == 'drop' — evaluate the conservative rule.
            floored = False
            try:
                floored = jc._has_fulfill_signal(
                    ent.get('title') or '', description=full or '',
                    sender=ent.get('sender') or '', kid_names=kid_first)
            except Exception:              # noqa: BLE001 — fail-open: don't floor
                floored = False
            # ACTIONABLE FLOOR (JUDGE_ACTIONABLE_FLOOR, default OFF) — same
            # keep-only rule as the in-digest consumer: a parent_actionable==1
            # ACTION is the exact membership of the TODO_SURFACE 'Ongoing'
            # section; the sweep must not erase that list either.
            actionable_kept = False
            if (not floored) and kind == 'action':
                try:
                    actionable_kept = (
                        jc._judge_actionable_floor_enabled()
                        and str(row.get('parent_actionable')).strip() == '1')
                except Exception:          # noqa: BLE001 — fail-open: don't floor
                    actionable_kept = False
            participant = ''
            if (not floored) and (not actionable_kept) and participant_floor_on:
                try:
                    participant = jc.participation_reason(
                        ent.get('title') or '', description=full or '',
                        sender=ent.get('sender') or '', kid_names=kid_first,
                        child_name=row.get('child_name') or '',
                        org_names=org_names)
                except Exception:      # noqa: BLE001 — fail-open: don't floor
                    participant = ''
            reg_kid = _child_resolves_registered(row.get('child_name'), children)
            marketing = jc._is_marketing_solicitation(
                ent.get('title') or '', full or '')
            # body available OR the judge did not request enrichment.
            body_ok = state['body'] or (not state['requested'])

            hide = ((not floored) and (not actionable_kept)
                    and (not participant) and body_ok
                    and ((not reg_kid) or marketing))

            if floored:
                summary['fulfill_floor_kept'] += 1
            elif actionable_kept:
                summary['actionable_floor_kept'] += 1
            elif participant:
                summary['participant_floor_kept'] += 1
                print(f"[participant-floor] kept judge_relevance "
                      f"({participant}) {title[:70]}")
            elif not body_ok:
                summary['no_body_kept'] += 1
            elif reg_kid and not marketing:
                summary['registered_kid_kept'] += 1

            if hide:
                summary['would_hide'] += 1
                summary['hide_items'].append(
                    {'kind': kind, 'id': sid_row, 'title': title,
                     'child': row.get('child_name')})
                if not dry_run:
                    if _hide(db, user_id, kind, sid_row):
                        summary['hidden'] += 1
            else:
                summary['kept'] += 1
                if not dry_run:
                    _mark_reviewed(db, user_id, kind, sid_row)

        print(f"[judge-sweep] user={user_email or user_id} "
              f"reviewed={summary['reviewed']} hidden={summary['hidden']} "
              f"would_hide={summary['would_hide']} kept={summary['kept']} "
              f"fulfill_floor_kept={summary['fulfill_floor_kept']} "
              f"participant_floor_kept={summary['participant_floor_kept']} "
              f"registered_kid_kept={summary['registered_kid_kept']} "
              f"no_body_kept={summary['no_body_kept']} "
              f"errors={summary['errors']} dry_run={dry_run}")
    except Exception as e:                  # noqa: BLE001 — never break a run
        print(f"[judge-sweep] FAILED (store unchanged) "
              f"user={user_email or user_id}: {e}")
        summary['errors'] += 1
    return summary


def _hide(db, user_id, kind, sid) -> bool:
    if not sid:
        return False
    if kind == 'event':
        ok = db.mark_event_hidden(user_id, sid, 'judge_relevance')
        db.mark_event_judge_reviewed(user_id, sid)
        return ok
    ok = db.mark_action_hidden(user_id, sid, 'judge_relevance')
    db.mark_action_judge_reviewed(user_id, sid)
    return ok


def _mark_reviewed(db, user_id, kind, sid):
    if not sid:
        return
    if kind == 'event':
        db.mark_event_judge_reviewed(user_id, sid)
    else:
        db.mark_action_judge_reviewed(user_id, sid)
