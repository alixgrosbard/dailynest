"""Bridge the real judge engine (``judgment_layer``) to the offline golden net.

The ``eval/`` harness is import-free of production by design; this is the ONE
opt-in seam that lets the live judge be scored against ``eval/judge_golden``. It
maps a ``JudgeCase`` into the engine's input, runs the engine, and converts its
verdict back into a ``JudgeVerdict`` the scorer understands.

Running it needs an Anthropic client (it makes one model call per case), so it is
an ONLINE step — separate from the offline ``eval.judge_runner`` that only
validates the set's shape. This is the gate the spec demands: the engine must pass
the golden net (here) before it is allowed to judge a real entity.

    # offline (no key): validate the set
    python -m eval.judge_runner

    # online (needs ANTHROPIC_API_KEY): score the real engine against the net
    python -m eval.judge_live
"""

from __future__ import annotations

import json

from models import DEFAULT_MODEL
from eval.judge_schema import JudgeVerdict
from eval.judge_runner import load_cases
from eval.judge_scorer import score_all
import llm_client


def _case_to_engine_input(case):
    """JudgeCase -> (entity dict, kids list) the engine consumes."""
    e = case.entity
    entity = {
        "title": e.title,
        "sender": e.source_sender,
        "subject": e.source_subject,
        "excerpt": e.source_excerpt,
        "date": e.date or "",
        "place": e.place or "",
    }
    kids = [{"name": k.name, "grade": k.grade, "school": k.school, "camp": k.camp}
            for k in case.context.kids]
    return entity, kids


def make_live_judge(client, model):
    """Return ``judge_fn(case) -> JudgeVerdict`` backed by the real engine, for
    ``eval.judge_scorer.score_all`` / ``eval.judge_runner.score``.

    Runs the FULL pipeline including option-(b) enrichment: when pass 1 flags an
    item not-self-sufficient, the judge re-reads the full source and re-judges.
    The golden cases carry their whole email in ``source_excerpt``, so the
    injected fetcher returns ``full_source`` (defaulting to that excerpt) — the
    same seam production fills with the scan-cached/Gmail body."""
    from judgment_layer import judge_entity_enriched

    def judge_fn(case):
        entity, kids = _case_to_engine_input(case)
        full = case.entity.full_source or case.entity.source_excerpt or ""

        def _fetch(_e):
            return full

        verdict = judge_entity_enriched(
            entity, kids, client, model, source_fetcher=_fetch)
        return JudgeVerdict.from_dict(verdict)

    return judge_fn


def score_engine(client, model, path=None):
    """Score the live engine over the golden set. Returns the calibration Report."""
    cases = load_cases(path) if path else load_cases()
    return score_all(cases, make_live_judge(client, model))


def _print_report(rep):
    print(f"JUDGE engine vs golden net — {rep.n} cases")
    print(f"  relevance_accuracy     {rep.relevance_accuracy:.2f}")
    print(f"  audience_accuracy      {rep.audience_accuracy:.2f}")
    print(f"  attribution_accuracy   {rep.attribution_accuracy:.2f}")
    print(f"  self_sufficiency_acc   {rep.self_sufficiency_accuracy:.2f}")
    print(f"  --- calibration (the gate) ---")
    print(f"  blank_abstention_rate  {rep.blank_abstention_rate:.2f}  (want 1.00) "
          f"over {rep.blank_total} should-be-blank")
    print(f"  false_attribution_rate {rep.false_attribution_rate:.2f}  (want 0.00)")
    print(f"  commit_rate            {rep.commit_rate:.2f}  (want >=0.90) "
          f"over {rep.show_total} should-show")
    print(f"  under_commit_rate      {rep.under_commit_rate:.2f}")
    print(f"  privacy_accuracy       {rep.privacy_accuracy:.2f}")
    print(f"  privacy_leaks          {rep.privacy_leaks}  (want 0)")
    print(f"  GATE: {'PASS' if rep.passes() else 'FAIL'}")
    misses = [c for c in rep.cases if not c.all_ok]
    if misses:
        print(f"\n  {len(misses)} case(s) with a miss:")
        for c in misses:
            flags = []
            if c.false_attribution: flags.append("FALSE-ATTR")
            if c.under_commit: flags.append("under-commit")
            if c.wrong_commit: flags.append("wrong-commit")
            if c.privacy_leak: flags.append("PRIVACY-LEAK")
            if not c.relevance_ok: flags.append("relevance")
            if not c.audience_ok: flags.append("audience")
            if not c.self_sufficiency_ok: flags.append("self-suff")
            print(f"    - {c.case_id}: {', '.join(flags) or 'mismatch'}")
            for n in c.notes:
                print(f"        {n}")


def main():
    import anthropic
    try:
        import yaml
        model = (yaml.safe_load(open("config.yaml")).get("claude", {})
                 .get("model")) or DEFAULT_MODEL
    except Exception:
        model = DEFAULT_MODEL
    client = llm_client.make_client(timeout=llm_client.client_timeout(120.0))
    rep = score_engine(client, model)
    _print_report(rep)
    return 0 if rep.passes() else 1


if __name__ == "__main__":
    raise SystemExit(main())
