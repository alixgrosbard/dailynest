"""Build a no-send current-engine prompt from a verified frozen corpus.

This diagnostic stops before provider construction or invocation. It exists to
review the exact prompt inputs before authorizing a model call.
"""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path

from scripts.ledger_recovery_replay import verify_fixture
from oneshot_digest import build_oneshot_prompt


def build_frozen_prompt(corpus: Path, output: Path, day: str):
    corpus, output = Path(corpus).resolve(), Path(output).resolve()
    if output == corpus or corpus in output.parents:
        raise ValueError("output must be outside frozen corpus")
    if output.exists() and any(output.iterdir()):
        raise FileExistsError("refusing to overwrite diagnostic output")
    fixture = verify_fixture(corpus)
    if not fixture.get("verified"):
        raise RuntimeError("frozen corpus manifest missing or hash mismatch")
    manifest = json.loads((corpus / "fixture-manifest.json").read_text())
    roster = json.loads((corpus / (manifest.get("roster") or {}).get("file", "roster.json")).read_text())
    rows = roster.get("rows") or []
    if not rows:
        raise ValueError("frozen roster has no rows")
    owner = {"id": rows[0].get("user_id"), "email": "frozen@example.invalid",
             "timezone": "America/New_York"}
    children = [{key: row[key] for key in ("id", "name", "grade", "school") if row.get(key)}
                for row in rows]
    emails = []
    for item in manifest.get("messages") or []:
        raw = json.loads((corpus / item["file"]).read_text())
        headers = {h.get("name", "").lower(): h.get("value", "")
                   for h in (raw.get("payload") or {}).get("headers", [])}
        body = ((raw.get("payload") or {}).get("body") or {}).get("content", "")
        emails.append({"id": raw.get("id"), "subject": headers.get("subject", ""),
                       "sender": headers.get("from", ""), "date": headers.get("date", ""),
                       "body": body, "source_id": item.get("file")})
    prompt = build_oneshot_prompt(owner, children, emails, day,
                                  remember_block="[FROZEN MEMORY OVERRIDE: no live DB read]")
    output.mkdir(parents=True)
    (output / "source-snapshots.json").write_text(json.dumps(emails, indent=2, sort_keys=True) + "\n")
    (output / "prompt.txt").write_text(prompt)
    (output / "dryrun.json").write_text(json.dumps({
        "mode": "prompt-only", "provider_calls": 0, "fixture": fixture,
        "source_count": len(emails), "prompt_chars": len(prompt),
        "day": day, "persist": False, "delivery": False,
        "input_digest": hashlib.sha256(prompt.encode()).hexdigest(),
    }, indent=2, sort_keys=True) + "\n")
    return {"output": str(output), "source_count": len(emails),
            "prompt_chars": len(prompt), "provider_calls": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--day", required=True)
    args = parser.parse_args()
    print(json.dumps(build_frozen_prompt(args.corpus, args.output, args.day), indent=2))
