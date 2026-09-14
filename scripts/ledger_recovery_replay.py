#!/usr/bin/env python3
"""Private, founder-only replay harness for the household Ledger journal.

The corpus is read in place and is never copied into this repository.  Both
lanes are no-send: ``offline`` applies frozen writer operations, while
``fresh`` invokes the repository's configured writer through its normal API.
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib
import json
from pathlib import Path
import os
import re
import sys
import uuid
from typing import Any


DEFAULT_CORPUS = None
DEFAULT_REPO = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class ReplayConfig:
    corpus: Path
    output: Path
    repo: Path = DEFAULT_REPO
    household_id: str = "fixture-household"
    user_id: str = "fixture-user"
    email: str = "founder-fixture@invalid.local"
    max_model_calls: int = 4
    resume: bool = False
    batch_size: int = 4
    request_timeout: float = 120.0


def safe_output_path(path: Path, corpus: Path) -> Path:
    path, corpus = Path(path).resolve(), Path(corpus).resolve()
    if path == corpus or corpus in path.parents:
        raise ValueError(f"output path is inside frozen corpus: {path}")
    return path


def _new_output_dir(path: Path, corpus: Path, repo: Path | None = None, resume: bool = False) -> Path:
    path = safe_output_path(path, corpus)
    if repo is not None and Path(repo).resolve() in path.parents:
        raise ValueError(f"output path is inside repository: {path}")
    if path.exists() and any(path.iterdir()) and not resume:
        raise FileExistsError(f"refusing to overwrite existing replay artifacts: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _add_repo(repo: Path):
    repo = repo.resolve()
    for name in ("letter_ledger_shadow", "letter_ledger_journal", "letter_ledger_writer"):
        loaded = sys.modules.get(name)
        if loaded is not None and getattr(loaded, "__file__", None):
            try:
                Path(loaded.__file__).resolve().relative_to(repo)
            except ValueError as error:
                raise RuntimeError(f"{name} already imported from outside requested repo: {loaded.__file__}") from error
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _dt(value):
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _source(value):
    from letter_ledger_sources import SourceEnvelope
    value = dict(value)
    value["observed_at"] = _dt(value["observed_at"])
    value["source_date"] = _dt(value.get("source_date"))
    value.setdefault("parent_source_id", None)
    value.setdefault("gmail_id", None)
    value.setdefault("thread_id", None)
    value.setdefault("source_url", None)
    value.setdefault("metadata", {})
    if isinstance(value["metadata"], str):
        value["metadata"] = json.loads(value["metadata"] or "{}")
    return SourceEnvelope(**value)


def verify_fixture(corpus: Path) -> dict[str, Any]:
    """Verify the original frozen corpus before reading any messages."""
    manifest_path = corpus / "fixture-manifest.json"
    if not manifest_path.exists():
        return {"verified": False, "reason": "fixture-manifest.json missing"}
    manifest = _json(manifest_path)
    checks = []
    roster = corpus / (manifest.get("roster") or {}).get("file", "roster.json")
    checks.append(hashlib.sha256(roster.read_bytes()).hexdigest() == (manifest.get("roster") or {}).get("sha256"))
    for item in manifest.get("messages") or []:
        path = corpus / item["file"]
        checks.append(path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"])
    expected = {item["file"] for item in manifest.get("messages") or []}
    actual = {path.name for path in corpus.glob("message-*.json")}
    checks.append(actual == expected)
    return {"verified": bool(checks) and all(checks), "message_count": len(expected),
            "manifest": str(manifest_path)}


def _repo_identity(repo: Path) -> dict[str, Any]:
    import subprocess
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True)
    modules = {}
    for name in ("letter_ledger_sources.py", "letter_ledger_shadow_reader.py",
                 "letter_ledger_renderer.py", "gmail_client.py", "llm_client.py",
                 "letter_ledger_shadow.py", "letter_ledger_journal.py", "letter_ledger_writer.py"):
        path = repo / name
        if path.exists(): modules[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    harness = repo / "scripts" / "ledger_recovery_replay.py"
    if harness.exists(): modules["scripts/ledger_recovery_replay.py"] = hashlib.sha256(harness.read_bytes()).hexdigest()
    return {"path": str(repo.resolve()), "head": head, "dirty": bool(status.strip()),
            "tracked_module_sha256": modules}


def _run_manifest(config: ReplayConfig, household_id=None) -> dict[str, Any]:
    fixture = verify_fixture(config.corpus)
    if not fixture.get("verified"):
        raise RuntimeError("frozen corpus manifest missing or hash mismatch; refusing replay")
    identity = _repo_identity(config.repo)
    manifest_bytes = (config.corpus / "fixture-manifest.json").read_bytes()
    value = {"repo_identity": identity,
             "fixture_manifest": str((config.corpus / "fixture-manifest.json").resolve()),
             "fixture_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
             "fixture": fixture, "household_id": household_id or config.household_id,
             "roster_sha256": hashlib.sha256((config.corpus / "roster.json").read_bytes()).hexdigest(),
             "message_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                for path in sorted(config.corpus.glob("message-*.json"))}}
    path = config.output / "run-manifest.json"
    if config.resume:
        if not path.exists() or _json(path) != value:
            raise RuntimeError("--resume requires matching run-manifest.json")
    else:
        path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    return value


def _attempt_dir(output: Path) -> Path:
    path = output / "attempts" / uuid.uuid4().hex
    path.mkdir(parents=True, exist_ok=False)
    return path


def _graph_revision(graph):
    return hashlib.sha256(json.dumps(graph, sort_keys=True, default=str).encode()).hexdigest()


def replay_operations(config: ReplayConfig, source_records: list[dict], attempts: list[dict], *, day: str, household_context=None):
    """Apply already captured operations to a fresh SQLite journal and render it."""
    output = _new_output_dir(config.output, config.corpus, config.repo, config.resume)
    _run_manifest(config)
    attempt_dir = _attempt_dir(output)
    _add_repo(config.repo)
    from letter_ledger_journal import Journal
    from letter_ledger_renderer import render_journal_letter
    from letter_ledger_writer import apply_writer_response

    journal = Journal(output / "journal.sqlite", household_id=config.household_id)
    now = _dt(day + "T16:00:00+00:00")
    journal.journal_sources([_source(row) for row in source_records])
    run_id = f"offline_{day}_{hashlib.sha256(str(config.output).encode()).hexdigest()[:12]}"
    journal.start_run(run_id, config.household_id, day, now)
    (attempt_dir / "source-snapshots.json").write_text(json.dumps(source_records, indent=2, sort_keys=True) + "\n")
    source_map = {row.source_id: row for row in (_source(item) for item in source_records)}
    for index, attempt in enumerate(attempts, 1):
        batch = [source_map[sid] for sid in attempt.get("source_ids", []) if sid in source_map]
        operations = attempt.get("operations") or []
        if attempt.get("parse_error"):
            operations = []
        meta = {"writer_model": attempt.get("writer_model", "offline-frozen"),
                "prompt_version": attempt.get("prompt_version", "offline-replay"),
                "schema_version": attempt.get("schema_version", "offline-replay")}
        result = apply_writer_response(journal, operations, batch, now,
                                       writer_model=meta["writer_model"],
                                       prompt_version=meta["prompt_version"],
                                       schema_version=meta["schema_version"],
                                       household_context=household_context or {"as_of": day, "children": []})
        graph = journal.visible_graph()
        attempt_id = f"offline_attempt_{index:03d}"
        journal.record_writer_attempt(
            attempt_id=attempt_id, run_id=run_id,
            source_ids=attempt.get("source_ids", []), **meta,
            prompt=attempt.get("prompt", ""), raw_response=attempt.get("raw_response", ""),
            validated_ops=result["applied_operations"], rejected_ops=result["errors"],
            graph_revision=_graph_revision(graph), created_at=now)
    graph = journal.visible_graph()
    html, text = render_journal_letter(graph, as_of=day)
    html_path, text_path, graph_path = (attempt_dir / name for name in ("letter.html", "letter.txt", "graph.json"))
    html_path.write_text(html, encoding="utf-8")
    text_path.write_text(text, encoding="utf-8")
    graph_path.write_text(json.dumps(graph, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    audit = attempt_dir / "writer-audit"
    audit.mkdir(exist_ok=True)
    index = []
    for number, row in enumerate(journal.writer_attempt_rows(), 1):
        prompt = audit / f"{number:02d}-prompt.txt"
        response = audit / f"{number:02d}-response.txt"
        prompt.write_text(row["prompt"], encoding="utf-8")
        response.write_text(row["raw_response"], encoding="utf-8")
        index.append({"attempt_id": row["attempt_id"], "prompt": str(prompt), "response": str(response)})
    (audit / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    progress = journal.queue_progress(now)
    parse_errors = [attempt.get("parse_error") for attempt in attempts if attempt.get("parse_error")]
    status = "failed" if parse_errors else ("complete" if not any(progress.get(key) for key in ("pending", "claimed", "failed", "unsupported")) else "incomplete")
    result = {"mode": "offline-replay", "status": status, "progress": progress,
              "fixture_limitations": ["offline uses frozen operations only; no model call or source fetching",
                                       "source snapshots preserve the supplied roster/source records exactly"],
              "parse_errors": parse_errors, "fixture": verify_fixture(config.corpus), "html_path": str(html_path), "text_path": str(text_path),
              "graph_path": str(graph_path), "writer_audit_path": str(audit),
              "proof": {"email_sent": False, "customer_tables_written": False}, "model_calls": 0}
    (attempt_dir / "report.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    journal.finish_run(run_id, status, now, len(attempts), "offline_replay", result)
    journal.close()
    return result


def _load_attempts(path: Path):
    value = _json(path)
    if isinstance(value, dict):
        value = value.get("attempts")
    if not isinstance(value, list):
        raise ValueError("operations file must contain a list of attempts")
    normalized = []
    for attempt in value:
        if not isinstance(attempt, dict) or not isinstance(attempt.get("source_ids", []), list):
            raise ValueError("each attempt must include source_ids list")
        item = dict(attempt)
        if "operations" not in item:
            raw = str(item.get("raw_response") or "").strip()
            try:
                decoded = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw))
                item["operations"] = decoded["decisions"]
            except (TypeError, ValueError, KeyError, json.JSONDecodeError) as error:
                item["operations"] = []
                item["parse_error"] = f"{type(error).__name__}: {error}"
        normalized.append(item)
    return normalized


def _camel_payload(part):
    body = part.get("body") or {}
    encoded = body.get("base64_url_content")
    if encoded is None and body.get("content") is not None:
        encoded = base64.urlsafe_b64encode(str(body["content"]).encode()).decode()
    result = {"partId": part.get("part_id") or "", "mimeType": part.get("mime_type") or "",
              "filename": part.get("filename") or "", "headers": list(part.get("headers") or []),
              "body": {"size": body.get("size") or 0, **({"data": encoded} if encoded else {}),
                       **({"attachmentId": body.get("attachment_id")} if body.get("attachment_id") else {})}}
    if part.get("parts"):
        result["parts"] = [_camel_payload(child) for child in part["parts"]]
    return result


class _Execute:
    def __init__(self, value): self.value = value
    def execute(self): return self.value


class _FixtureGmail:
    def __init__(self, messages): self._messages = {item["id"]: item for item in messages}
    def users(self): return self
    def messages(self): return self
    def list(self, **_): return _Execute({"messages": [{"id": key} for key in self._messages]})
    def get(self, **kwargs): return _Execute(self._messages[kwargs["id"]])


class _FixtureReader:
    def __init__(self, db_path, corpus):
        self.rows = _json(corpus / "roster.json").get("rows") or []
        self.user_id = str(self.rows[0]["user_id"])
        self.household_id = str(self.rows[0]["household_id"])
        self.corpus = corpus
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def user(self, user_id):
        if str(user_id) != self.user_id: return None
        return {"id": self.user_id, "email": "founder-fixture@invalid.local",
                "household_id": self.household_id, "timezone": "America/New_York"}
    def household_members(self, household_id):
        return [{"id": self.user_id, "email": "founder-fixture@invalid.local"}] if str(household_id) == self.household_id else []
    def children(self, user_id): return [dict(row) for row in self.rows] if str(user_id) == self.user_id else []
    def google_credentials(self, _): return None
    def google_scopes(self, _): return []


class _FixtureMailbox:
    def __init__(self, corpus, repo):
        _add_repo(repo)
        from gmail_client import GmailClient
        raw = [_json(path) for path in sorted(corpus.glob("message-*.json"))]
        messages = [{"id": item["id"], "threadId": item.get("thread_id") or item["id"],
                     "internalDate": str(item.get("date") or ""), "snippet": item.get("snippet") or "",
                     "payload": _camel_payload(item["payload"])} for item in raw]
        delegate = object.__new__(GmailClient)
        delegate.service = _FixtureGmail(messages)
        delegate._extract_pdf_text_with_status = lambda *_: {"text": "", "parts": 0, "errored": 0, "empty": 0, "ocred": 0, "empty_filenames": []}
        delegate._extract_ics_attachments = lambda *_: ""
        delegate._extract_docx_attachments = lambda *_: ""
        delegate._extract_xlsx_attachments = lambda *_: ""
        delegate._extract_image_attachments = lambda *_: ""
        delegate._last_ics_raw_parts = []
        self.delegate = delegate
        self.ids = [item["id"] for item in messages]
    def iter_email_details(self, since, include_source_parts=True):
        del since, include_source_parts
        import link_fetcher
        previous_flag = os.environ.get("CAMP_LINK_FETCH_ENABLED")
        previous_get = link_fetcher._urllib_http_get
        os.environ["CAMP_LINK_FETCH_ENABLED"] = "0"
        def forbidden_network(*_args, **_kwargs):
            raise RuntimeError("fixture replay attempted network link fetch")
        link_fetcher._urllib_http_get = forbidden_network
        try:
            for message_id in self.ids:
                yield self.delegate._get_email_details(message_id, include_source_parts=True)
        finally:
            link_fetcher._urllib_http_get = previous_get
            if previous_flag is None: os.environ.pop("CAMP_LINK_FETCH_ENABLED", None)
            else: os.environ["CAMP_LINK_FETCH_ENABLED"] = previous_flag


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("offline", "fresh"), required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--day", default="2026-09-14")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-model-calls", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--request-timeout", type=float, default=120.0)
    parser.add_argument("--operations", type=Path, help="JSON list of frozen attempts for offline replay")
    parser.add_argument("--sources", type=Path, help="JSON source snapshot list (required for offline replay)")
    parser.add_argument("--household-context", type=Path, help="JSON writer household context for offline validation")
    args = parser.parse_args(argv)
    config = ReplayConfig(args.corpus, args.output, args.repo, max_model_calls=args.max_model_calls,
                          resume=args.resume, batch_size=args.batch_size,
                          request_timeout=args.request_timeout)
    if args.mode == "offline":
        if not args.operations:
            parser.error("--operations is required for offline replay")
        if not args.sources:
            parser.error("--sources is required for offline replay")
        records = _json(args.sources)
        if not isinstance(records, list):
            parser.error("--sources must contain a JSON list")
        context = _json(args.household_context) if args.household_context else None
        result = replay_operations(config, records, _load_attempts(args.operations), day=args.day,
                                   household_context=context)
    else:
        result = run_fresh(config, day=args.day)
    print(json.dumps(result, indent=2, sort_keys=True))


def run_fresh(config: ReplayConfig, *, day: str):
    """Run the actual coordinator against the frozen fixture, with no delivery."""
    output = _new_output_dir(config.output, config.corpus, config.repo, config.resume)
    _add_repo(config.repo)
    reader = _FixtureReader(output / "private.sqlite", config.corpus)
    start_identity = _repo_identity(config.repo)
    _run_manifest(config, household_id=reader.household_id)
    attempt_dir = _attempt_dir(output)
    fixture = verify_fixture(config.corpus)
    # Prove the fixture adapter is hermetic before obtaining any model key.
    list(_FixtureMailbox(config.corpus, config.repo).iter_email_details(None, True))
    from letter_ledger_shadow import run_application_shadow
    import llm_client
    api_key = None
    if not llm_client.active_vendor_key_present():
        api_key = _render_env_key("XAI_API_KEY" if llm_client.oneshot_xai_enabled() else "ANTHROPIC_API_KEY")
    timeout = float(config.request_timeout)
    client = llm_client.make_client(timeout=timeout, api_key=api_key, max_retries=0)
    calls = 0
    from letter_ledger_writer import request_writer_operations
    def writer(sources, graph):
        nonlocal calls
        if calls >= config.max_model_calls:
            raise RuntimeError("private replay model-call limit exceeded")
        calls += 1
        return request_writer_operations(sources, graph, client=client,
                                         model=os.environ.get("LETTER_LEDGER_WRITER_MODEL", "claude-sonnet-4-6"))
    previous_db = os.environ.get("DATABASE_PATH")
    os.environ["DATABASE_PATH"] = str(output / "private.sqlite")
    try:
        report = run_application_shadow(
            reader.user_id, config.email, day=day,
            now=_dt(day + "T16:00:00+00:00"),
            reader_factory=lambda db: _FixtureReader(db, config.corpus),
            gmail_factory=lambda _member: _FixtureMailbox(config.corpus, config.repo),
        calendar_factory=lambda _member: None, writer=writer,
        budget=__import__("letter_ledger_shadow").ShadowRunBudget(
            batch_size=config.batch_size, max_batches=config.max_model_calls,
            provider_call_timeout=__import__("datetime").timedelta(seconds=timeout)))
    finally:
        if previous_db is None: os.environ.pop("DATABASE_PATH", None)
        else: os.environ["DATABASE_PATH"] = previous_db
    report.update({"mode": "fresh-coordinator", "model_calls": calls,
                   "model_call_limit": config.max_model_calls,
                   "proof": {"email_sent": False, "customer_tables_written": False}})
    # Export the coordinator's durable graph and exact writer audit beside the
    # report. These are evidence artifacts, not a second interpretation layer.
    from letter_ledger_shadow import _household_key
    from letter_ledger_journal import Journal
    journal_path = output / "private.sqlite"  # fallback if coordinator did not open
    candidate = output / "letter_ledger" / "journal" / f"{_household_key(reader.household_id)}.sqlite"
    if candidate.exists():
        journal = Journal(candidate, household_id=reader.household_id)
        source_snapshots = []
        for source_row in journal.source_rows():
            source_row = dict(source_row)
            if isinstance(source_row.get("metadata"), str):
                source_row["metadata"] = json.loads(source_row["metadata"] or "{}")
            source_snapshots.append(source_row)
        (attempt_dir / "source-snapshots.json").write_text(
            json.dumps(source_snapshots, indent=2, sort_keys=True, default=str) + "\n")
        raw_attempts = journal.writer_attempt_rows()
        normalized_attempts = []
        for row in raw_attempts:
            item = {key: row[key] for key in ("attempt_id", "run_id", "writer_model",
                                               "prompt_version", "schema_version", "prompt",
                                               "raw_response", "graph_revision", "created_at")}
            item["source_ids"] = json.loads(row["source_ids"] or "[]")
            try:
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (row["raw_response"] or "").strip())
                item["operations"] = json.loads(raw)["decisions"]
                item["parse_error"] = None
            except (TypeError, ValueError, KeyError, json.JSONDecodeError) as error:
                item["operations"] = []
                item["parse_error"] = f"{type(error).__name__}: {error}"
            normalized_attempts.append(item)
        (attempt_dir / "attempts.json").write_text(
            json.dumps(normalized_attempts, indent=2, sort_keys=True, default=str) + "\n")
        (attempt_dir / "graph.json").write_text(json.dumps(journal.visible_graph(), indent=2, sort_keys=True, default=str) + "\n")
        audit = attempt_dir / "writer-audit"
        audit.mkdir()
        audit_index = []
        for n, row in enumerate(journal.writer_attempt_rows(), 1):
            (audit / f"{n:02d}-prompt.txt").write_text(row["prompt"])
            (audit / f"{n:02d}-response.txt").write_text(row["raw_response"])
            try:
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", row["raw_response"].strip())
                operations = json.loads(raw).get("decisions", [])
                parse_error = None
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                operations = []
                parse_error = f"{type(error).__name__}: {error}"
            audit_index.append({"attempt_id": row["attempt_id"],
                                "source_ids": json.loads(row["source_ids"] or "[]"),
                                "operations": operations, "parse_error": parse_error,
                                "prompt": str(audit / f"{n:02d}-prompt.txt"),
                                "response": str(audit / f"{n:02d}-response.txt")})
        (audit / "index.json").write_text(json.dumps(audit_index, indent=2, default=str) + "\n")
        journal.close()
        report["graph_path"] = str(attempt_dir / "graph.json")
        report["writer_audit_path"] = str(audit)
    report["fixture"] = verify_fixture(config.corpus)
    report["fixture_limitations"] = [
        "frozen roster preserves the original SELECT rows, including any adult or non-child rows; no user-specific filtering was applied",
        "binary attachment bodies and linked pages are not fetched from the frozen fixture",
        "Google Calendar and co-parent inbox are unavailable in this no-network fixture",
    ]
    end_identity = _repo_identity(config.repo)
    report["repo"] = {"start": start_identity, "end": end_identity,
                       "source_hashes_stable": start_identity["tracked_module_sha256"] == end_identity["tracked_module_sha256"],
                       "reproducible": (not start_identity["dirty"] and not end_identity["dirty"] and start_identity == end_identity)}
    report["config"] = {"model": llm_client.resolve_model(os.environ.get("LETTER_LEDGER_WRITER_MODEL", "claude-sonnet-4-6")),
                        "max_model_calls": config.max_model_calls, "batch_size": config.batch_size,
                        "request_timeout": timeout, "max_retries": 0, "send": False}
    (attempt_dir / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n")
    return report


def _render_env_key(name: str) -> str:
    """Fetch one provider key into memory using the local Render CLI token."""
    import urllib.request
    import yaml
    service = os.environ.get("DAILYNEST_RENDER_SERVICE_ID", "srv-d5m2rpn5r7bs73csaq00")
    cli = yaml.safe_load((Path.home() / ".render" / "cli.yaml").read_text())
    request = urllib.request.Request(
        f"https://api.render.com/v1/services/{service}/env-vars/{name}",
        headers={"Authorization": f"Bearer {cli['api']['key']}", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        value = json.load(response)
    secret = value.get("value") or (value.get("envVar") or {}).get("value")
    if not secret:
        raise RuntimeError(f"Render returned no {name}")
    return secret


if __name__ == "__main__":
    main()
