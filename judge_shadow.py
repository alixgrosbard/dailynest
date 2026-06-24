"""Judge SHADOW hook (Track A4, 2026-06-23) — default-OFF, log-only.

When ``JUDGE_SHADOW`` is enabled, the digest render path calls
``maybe_run_judge_shadow`` once per send. It runs the judge over the digest's
final items IN A DAEMON THREAD and logs, per item, what the judge WOULD do
(show / compress / drop, the kid-set or BLANK, sensitive). It changes NOTHING
about the customer's digest — the send has already been built; this only emits
``[judge-shadow]`` log lines so the judge-vs-current diff can be audited from
real sends before any flip.

This is the staged integration point for the eventual judge flip. The reviewable
EVIDENCE the founder reads comes from ``/admin/judge/dry-run-live`` (controllable,
read-only); this hook proves the render-path seam exists and is safe (threaded,
fail-open, never blocks or mutates the send).

Roll back = unset JUDGE_SHADOW (default-OFF). Never raises into the caller.
"""
from __future__ import annotations

import os
import threading


def judge_shadow_enabled() -> bool:
    return (os.environ.get("JUDGE_SHADOW", "") or "").strip().lower() \
        in ("1", "true", "yes", "on")


def _items_from_parsed(parsed_data: dict):
    """Flatten the final digest items into (kind, entity_in) for the judge."""
    out = []
    for ev in (parsed_data.get("events") or []) + (parsed_data.get("coming_up") or []):
        if not isinstance(ev, dict):
            continue
        out.append(("event", {
            "title": ev.get("title") or "",
            "sender": ev.get("source_sender") or ev.get("sender") or "",
            "subject": ev.get("source_subject") or "",
            "excerpt": (ev.get("description") or ev.get("title") or "")[:1000],
            "date": (ev.get("start_time") or ev.get("date") or "")[:10],
        }))
    for ac in (parsed_data.get("action_items") or []):
        if not isinstance(ac, dict):
            continue
        out.append(("action", {
            "title": ac.get("task") or ac.get("title") or "",
            "sender": ac.get("source_sender") or "",
            "subject": ac.get("source_subject") or "",
            "excerpt": (ac.get("task") or "")[:1000],
            "date": (ac.get("deadline") or "")[:10],
        }))
    return out


def _run(db, user_id, parsed_data):
    try:
        import judgment_layer as jl
        import yaml
        import anthropic
        model = (yaml.safe_load(open("config.yaml")).get("claude", {}).get("model")) \
            or "claude-sonnet-4-6"
        client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"),
                                     timeout=60.0)
        kids = []
        try:
            for c in (db.get_user_children(user_id) or []):
                kids.append({"name": c.get("name"),
                             "grade": str(c.get("grade") or c.get("current_grade") or ""),
                             "school": c.get("school") or "", "camp": c.get("camp") or ""})
        except Exception:
            pass
        items = _items_from_parsed(parsed_data)
        would = {"show": 0, "compress": 0, "drop": 0, "blank": 0}
        for kind, ent in items:
            try:
                v = jl.judge_entity_enriched(ent, kids, client, model,
                                             source_fetcher=lambda e, _x=ent: _x.get("excerpt"))
            except Exception as e:
                print(f"[judge-shadow] item judge failed (non-fatal): {e}")
                continue
            would[v["relevance"]] = would.get(v["relevance"], 0) + 1
            if v["attribution_blank"]:
                would["blank"] += 1
            print(f"[judge-shadow] user={(user_id or '')[:8]} kind={kind} "
                  f"rel={v['relevance']} kids={v['attribution_kids']} "
                  f"blank={v['attribution_blank']} sens={v['privacy_sensitive']} "
                  f"title={ent['title'][:60]!r}")
        print(f"[judge-shadow] SUMMARY user={(user_id or '')[:8]} "
              f"items={len(items)} would={would}")
    except Exception as e:
        print(f"[judge-shadow] run failed (non-fatal): {e}")


def maybe_run_judge_shadow(db, user_id, parsed_data):
    """Fire the shadow judge in a daemon thread iff JUDGE_SHADOW is on. Returns
    immediately; never blocks the send, never raises."""
    if not judge_shadow_enabled():
        return
    try:
        threading.Thread(target=_run, args=(db, user_id, dict(parsed_data or {})),
                         daemon=True).start()
    except Exception as e:
        print(f"[judge-shadow] could not start (non-fatal): {e}")
