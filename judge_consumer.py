"""The judge CONSUMER (build-team spec docs/JUDGE_SHIP_READINESS_2026-06-24.md).

Wires the judge into the digest render path SAFELY, behind a default-OFF flag, with
shadow-first rollout. This is the ONE place that turns a judge verdict into a render
action — and it does so under the non-negotiable contract:

  relevance == "drop"     -> db.mark_event_hidden / mark_action_hidden
                             (reason 'judge_relevance') -> the EXISTING recoverable
                             Hidden footer. NEVER delete, NEVER skip silently.
  relevance == "compress" -> kept + logged (v1 shows it; the one-line compressed
                             render is a v1.1 follow-up). Never hidden.
  relevance == "show"     -> render normally.

FAIL-OPEN (non-negotiable):
  * any judge error / timeout / unparseable / missing verdict -> SHOW (never hide).
  * self_sufficient is NOT a drop signal (parse-failure defaults it False) -> only
    relevance == "drop" hides.
  * OVER-BLANK guard: never let the judge ERASE a confident prior kid. The judge may
    ADD/confirm kids and may blank only an item that had no prior confident kid.

Gating (read at call time):
  JUDGE_RENDER_ENABLED  (default OFF) -> the consumer runs at all.
  JUDGE_RENDER_SHADOW   (default ON)  -> shadow (compute + log, change NOTHING).
                                          Set to an off-value to APPLY.

Rollout: shadow across the real sample -> ramp-readiness panel on the before/after
-> flip APPLY for the founder, then fleet, one-switch rollback. Never apply until the
recoverable-hide + fail-open + over-blank guard are all shown green on the sample.
"""
from __future__ import annotations

import os


def render_enabled() -> bool:
    return (os.environ.get("JUDGE_RENDER_ENABLED", "") or "").strip().lower() \
        in ("1", "true", "yes", "on")


def shadow_mode() -> bool:
    """True (default) = shadow (log only). Set JUDGE_RENDER_SHADOW to an off-value
    to APPLY. Default-ON so a consumer that is enabled but not explicitly flipped to
    apply can only ever log."""
    return (os.environ.get("JUDGE_RENDER_SHADOW", "1") or "1").strip().lower() \
        not in ("0", "false", "no", "off")


_LISTS = (
    ("events", "event", True),
    ("coming_up", "event", True),
    ("action_items", "action", False),
    ("items_to_bring", "action", False),
)


def _entity_in(item: dict, is_event: bool) -> dict:
    title = (item.get("title") or item.get("task") or "")
    desc = (item.get("description") or item.get("task") or item.get("title") or "")
    date = (item.get("start_time") or item.get("date") or item.get("deadline") or "")
    return {
        "title": title,
        "sender": item.get("source_sender") or item.get("sender") or "",
        "subject": item.get("source_subject") or "",
        "excerpt": (desc or "")[:1000],
        "date": (date or "")[:10],
    }, desc


def _confident_prior_kid(item: dict) -> str:
    k = (item.get("child_name") or item.get("child") or "").strip()
    if k and k.lower() not in ("family", "both", "unknown", ""):
        return k
    return ""


def _render_priority_key(item):
    """Sort key approximating digest RENDER order: dated items first, soonest
    date first; undated items after. Lets the consumer judge the items most
    likely to actually render before hitting the per-list cap."""
    import datetime
    raw = (item.get("start_time") or item.get("date")
           or item.get("deadline") or "")
    s = str(raw)[:10]
    try:
        return (0, datetime.date.fromisoformat(s).toordinal())
    except Exception:
        return (1, 0)  # undated -> sorts after every dated item


def _select_judge_ids(parsed_data, per_list):
    """Return the set of id()s the consumer will judge: per LIST, the top
    `per_list` items by render priority. This SCOPES the judge to roughly the
    rendered set (~20-40 items) instead of the customer's ENTIRE merged
    backlog (300-500+ for heavy inboxes), which made each live send minutes of
    sequential AI calls and pinned the worker (2026-06-26 incident). Items
    beyond the cap pass through unjudged (fail-open: shown)."""
    chosen = set()
    for key, _kind, _is_event in _LISTS:
        lst = parsed_data.get(key)
        if not (isinstance(lst, list) and lst):
            continue
        items = [it for it in lst if isinstance(it, dict)]
        items.sort(key=_render_priority_key)
        for it in items[:per_list]:
            chosen.add(id(it))
    return chosen


def apply_judge(db, user_id, parsed_data, kids, client, model, shadow=True):
    """Run the judge over the assembled parsed_data and apply the safe contract.
    Returns a summary dict (counts + a per-item would-do list for the report).
    Mutates parsed_data (hides drops, additive attribution) ONLY when shadow=False.
    Fully fail-open: any per-item error keeps the item (show).

    SCOPED (2026-06-26): only the top render-priority items per list are judged
    (JUDGE_MAX_PER_LIST, default 20 -> <=~80 calls/send worst case), NOT the
    whole backlog. The cap must stay >= the items a digest actually RENDERS per
    section, or junk in the overflow ships unjudged. Empirically the heaviest
    real inbox (Frances ~520 backlog) renders ~21 items total (~10/section), so
    20/list keeps ~2x headroom over the render while still bounding a heavy send
    far below the 300-500 backlog that pinned the worker. Everything past the cap
    passes through untouched (shown)."""
    import judgment_layer as jl

    summary = {"judged": 0, "show": 0, "compress": 0, "drop": 0,
               "hidden": 0, "kept_no_id": 0, "blank_kept_prior": 0,
               "attr_added": 0, "attr_corrected": 0, "errors": 0, "skipped_over_cap": 0,
               "shadow": bool(shadow), "items": []}

    try:
        per_list = max(1, int(os.environ.get("JUDGE_MAX_PER_LIST", "20")))
    except (TypeError, ValueError):
        per_list = 20
    judge_ids = _select_judge_ids(parsed_data, per_list)

    # ---- PHASE 1: judge the in-cap items IN PARALLEL (2026-06-27) ----
    # The model calls are network-bound, so a bounded thread pool gives
    # near-linear speedup despite the GIL. ONLY the scheduling of the calls is
    # parallel — Phase 2 below applies the verdicts SEQUENTIALLY in original
    # order, so every mutation (hide / additive attribution) stays deterministic
    # and the summary counts are identical to the old sequential path. Each call
    # fail-opens independently (an exception -> keep/show, never raised).
    import concurrent.futures as _cf
    _tasks, _seen = [], set()
    for key, kind, is_event in _LISTS:
        lst = parsed_data.get(key)
        if not (isinstance(lst, list) and lst):
            continue
        for item in lst:
            if isinstance(item, dict) and id(item) in judge_ids and id(item) not in _seen:
                _seen.add(id(item))
                ent_i, full_i = _entity_in(item, is_event)
                _tasks.append((id(item), ent_i, full_i))

    verdicts = {}  # id(item) -> (verdict | None, error | None)

    def _judge_one(task):
        iid, ent_i, full_i = task
        try:
            def _fetch(_e, _full=full_i):
                return _full
            v = jl.judge_entity_enriched(
                ent_i, kids, client, model, source_fetcher=_fetch, user_id=user_id)
            return iid, v, None
        except Exception as e:  # noqa: BLE001
            return iid, None, e

    if _tasks:
        try:
            _workers = int(os.environ.get("JUDGE_PARALLELISM", "6"))
        except (TypeError, ValueError):
            _workers = 6
        _workers = max(1, min(_workers, 12, len(_tasks)))
        with _cf.ThreadPoolExecutor(max_workers=_workers) as _ex:
            for _fut in _cf.as_completed([_ex.submit(_judge_one, t) for t in _tasks]):
                _iid, _v, _err = _fut.result()
                verdicts[_iid] = (_v, _err)

    # ---- PHASE 2: apply verdicts SEQUENTIALLY in original order ----
    for key, kind, is_event in _LISTS:
        lst = parsed_data.get(key)
        if not (isinstance(lst, list) and lst):
            continue
        kept = []
        for item in lst:
            if not isinstance(item, dict):
                kept.append(item)
                continue
            # SCOPE: only judge the render-priority head of each list; the rest
            # pass through untouched (fail-open shown). This is the hard cap that
            # keeps a heavy-inbox send at ~20-40 judge calls, not 300+.
            if id(item) not in judge_ids:
                summary["skipped_over_cap"] += 1
                kept.append(item)
                continue
            ent, full = _entity_in(item, is_event)
            verdict, _jerr = verdicts.get(id(item), (None, None))
            if verdict is None:
                # FAIL-OPEN: judge error / missing verdict -> keep (show).
                summary["errors"] += 1
                kept.append(item)
                if _jerr is not None:
                    if "sample_error" not in summary:
                        summary["sample_error"] = repr(_jerr)[:300]
                    print(f"[judge-consumer] judge failed (FAIL-OPEN keep): {_jerr}")
                continue

            rel = verdict.get("relevance", "show")
            summary["judged"] += 1
            summary[rel] = summary.get(rel, 0) + 1
            pid = (item.get("event_id") or item.get("_action_id")
                   or item.get("item_id") or "")
            prior_kid = _confident_prior_kid(item)

            would = {
                "list": key, "title": (ent["title"] or "")[:70],
                "relevance": rel, "prior_kid": prior_kid,
                "judge_kids": verdict.get("attribution_kids") or [],
                "sensitive": verdict.get("privacy_sensitive", False),
                "action": None,
            }

            # ---- RELEVANCE: only 'drop' hides; everything else shows ----
            if rel == "drop":
                if not pid:
                    would["action"] = "would_hide_but_no_id_keep"
                    summary["kept_no_id"] += 1
                    kept.append(item)
                elif shadow:
                    would["action"] = "would_hide"
                    kept.append(item)
                else:
                    try:
                        ok = (db.mark_event_hidden(user_id, pid, "judge_relevance")
                              if is_event else
                              db.mark_action_hidden(user_id, pid, "judge_relevance"))
                        if ok:
                            would["action"] = "hidden"
                            summary["hidden"] += 1
                            # dropped -> NOT appended to kept (recoverable in footer)
                        else:
                            would["action"] = "user_recovered_keep"
                            kept.append(item)
                    except Exception as mh:
                        would["action"] = "hide_failed_keep"
                        kept.append(item)
                        print(f"[judge-consumer] mark_hidden failed {pid}: {mh}")
            else:
                # show or compress -> keep (compress one-line render is v1.1).
                if rel == "compress":
                    would["action"] = "would_compress_kept"
                else:
                    would["action"] = "show"
                # ---- ATTRIBUTION: additive + CORRECTION, OVER-BLANK guarded ----
                jk = verdict.get("attribution_kids") or []
                if verdict.get("attribution_blank") and prior_kid:
                    # OVER-BLANK guard (kept): judge would BLANK a confident prior
                    # kid -> KEEP the prior attribution. The judge may correct a kid
                    # or fill a blank, but may NEVER erase a confident prior kid.
                    summary["blank_kept_prior"] += 1
                    would["attr"] = f"kept_prior:{prior_kid}(judge_blanked)"
                elif jk and len(jk) == 1:
                    if not prior_kid:
                        # ADD a confident single kid to a blank/Family item.
                        summary["attr_added"] += 1
                        would["attr"] = f"add:{jk[0]}"
                        if not shadow:
                            item["child_name"] = jk[0]
                            item["child"] = jk[0]
                    elif jk[0] != prior_kid:
                        # CORRECT a WRONG kid (pattern 4, 2026-06-27): the judge
                        # confidently names a DIFFERENT single kid -> replace the
                        # prior. named->named only; the over-blank guard above still
                        # protects the blank direction (named->blank never happens).
                        summary["attr_corrected"] += 1
                        would["attr"] = f"correct:{prior_kid}->{jk[0]}"
                        if not shadow:
                            item["child_name"] = jk[0]
                            item["child"] = jk[0]
                    # else jk[0] == prior_kid: judge agrees -> no change.
                # multi-kid or no single confident kid -> leave as-is (logged).
                kept.append(item)

            summary["items"].append(would)
        if not shadow:
            parsed_data[key] = kept

    print(f"[judge-consumer] user={(user_id or '')[:8]} shadow={shadow} "
          f"judged={summary['judged']} (cap/list={per_list}) "
          f"skipped_over_cap={summary['skipped_over_cap']} "
          f"show={summary['show']} compress={summary['compress']} "
          f"drop={summary['drop']} hidden={summary['hidden']} "
          f"blank_kept_prior={summary['blank_kept_prior']} "
          f"attr_added={summary['attr_added']} attr_corrected={summary['attr_corrected']} "
          f"errors={summary['errors']}")
    return summary


def maybe_run_consumer(db, user_id, parsed_data, user_email=None):
    """Entry point for main.run_digest_for_user. No-op unless JUDGE_RENDER_ENABLED.
    Builds the kids context + Anthropic client, then runs apply_judge in shadow or
    apply mode. Fully fail-open — never raises into the digest pipeline. In shadow
    mode it changes nothing; in apply mode it mutates parsed_data (recoverable
    hides + additive attribution)."""
    if not render_enabled():
        return None
    try:
        import yaml
        import anthropic
        import judgment_layer  # noqa: F401 (ensure importable before the LLM call)
        model = (yaml.safe_load(open("config.yaml")).get("claude", {}).get("model")) \
            or "claude-sonnet-4-6"
        client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"),
                                     timeout=60.0)
        kids = []
        for c in (db.get_user_children(user_id) or []):
            kids.append({"name": c.get("name"),
                         "grade": str(c.get("grade") or c.get("current_grade") or ""),
                         "school": c.get("school") or "", "camp": c.get("camp") or ""})
        # PATTERN 3 (2026-06-27): most parents never fill children.camp, so an
        # enrolled-camp item reads as un-attributable. Feed the DETECTED camps
        # (camp_detection) into the camp context the judge reasons over. Detected
        # camps are household-level, so fold their names into every roster kid's
        # camp field. Fail-open — any error just leaves the roster field as-is.
        try:
            _detected = []
            if hasattr(db, "get_detected_camps"):
                for dc in (db.get_detected_camps(user_id) or []):
                    nm = (dc.get("camp_name") if isinstance(dc, dict)
                          else (dc[1] if isinstance(dc, (list, tuple)) and len(dc) > 1 else "")) or ""
                    nm = str(nm).strip()
                    if nm:
                        _detected.append(nm)
            if _detected:
                _extra = "; ".join(dict.fromkeys(_detected))
                for k in kids:
                    k["camp"] = (k["camp"] + "; " + _extra) if k.get("camp") else _extra
        except Exception as _dce:  # noqa: BLE001
            print(f"[judge-consumer] detected-camps context skipped: {_dce}")
        _summary = apply_judge(db, user_id, parsed_data, kids, client, model,
                               shadow=shadow_mode())
        globals()["LAST_CONSUMER_RUN"] = {
            "ok": True, "user": (user_email or str(user_id))[:40],
            "shadow": _summary.get("shadow"), "judged": _summary.get("judged"),
            "drop": _summary.get("drop"), "hidden": _summary.get("hidden"),
            "errors": _summary.get("errors"),
            "kept_no_id": _summary.get("kept_no_id"),
            "skipped_over_cap": _summary.get("skipped_over_cap"),
            "sample_error": _summary.get("sample_error"),
        }
        return _summary
    except Exception as e:
        import traceback as _tb
        globals()["LAST_CONSUMER_RUN"] = {
            "ok": False, "user": (user_email or str(user_id))[:40],
            "error": repr(e)[:300], "tb": _tb.format_exc()[-700:]}
        print(f"[judge-consumer] skipped (non-fatal, FAIL-OPEN): {e}")
        return None
