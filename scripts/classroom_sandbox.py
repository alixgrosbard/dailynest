"""Bounded local classroom end-to-end rehearsal.

The source side uses GmailClient's real MIME decoder and the production
one-shot gather. The model is a deterministic fixture by default. The send
side is always a capture transport, so this proves rendering and persistence,
never Gmail, Resend, or email deliverability.
"""
from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import tempfile
import sys
import time
import signal
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from email.utils import parsedate_to_datetime
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

CAPTURE_RECIPIENT = "sandbox-parent@invalid.example"
SANDBOX_NOW = datetime(2026, 9, 14, 12, tzinfo=timezone.utc)


@dataclass(frozen=True)
class SyntheticEmail:
    message_id: str
    sender: str
    subject: str
    date: str
    body: str


def synthetic_emails():
    from scripts.classroom_sandbox_cases import get_synthetic_emails
    return tuple(SyntheticEmail(item["message_id"], item["sender"], item["subject"], item["date"], item["body"]) for item in get_synthetic_emails())


def model_fixture(source_refs=None):
    source_refs = source_refs or {}
    return {
        "summary": "Maya tested bridges and Leo read aloud.",
        "events": [],
        "action_items": [],
        "items_to_bring": [], "schedule_changes": [], "coming_up": [],
        "source_groups": [
            {"source_ref": source_refs.get("Willow: forms, photos, dismissal, and attendance", ""), "events": [], "action_items": [
                {"task": "Return the field-trip form by Friday if it is not already returned", "deadline": "2026-09-18", "child": "Family", "urgency": "high", "description": "Return the field-trip form by Friday if it is not already returned.", "source_evidence": {"identity": "Return the field-trip form", "date": "by Friday"}},
                {"task": "Send two family photos if they are still needed", "deadline": None, "child": "Family", "urgency": "medium", "description": "Send two family photos if they are still needed.", "source_evidence": {"identity": "Send two family photos", "date": ""}},
                {"task": "Keep the dismissal plan permanent; email Ms. Chen about later changes", "deadline": None, "child": "Family", "urgency": "low", "description": "The dismissal plan is permanent; email Ms. Chen about later changes.", "source_evidence": {"identity": "dismissal plan is permanent", "date": ""}},
                {"task": "Ask the office about attendance and the bus", "deadline": None, "child": "Family", "urgency": "low", "description": "Ask the office about attendance and the bus.", "source_evidence": {"identity": "attendance and the bus", "date": ""}},
                {"task": "Send medical questions to the nurse", "deadline": None, "child": "Family", "urgency": "low", "description": "Send medical questions to the nurse.", "source_evidence": {"identity": "medical questions to the nurse", "date": ""}},
            ]},
        ],
        "classroom_openings": [
            {"paragraph": "Maya tested bridge designs with blocks and explained why her strongest bridge worked.", "child": "Maya", "source_subject": "Willow class: building bridges", "source_email_num": 1, "source_quote": synthetic_emails()[0].body},
            {"paragraph": "Maya drafted a story and revised the opening to make the sequence clear.", "child": "Maya", "source_subject": "Willow class: Maya's writing", "source_email_num": 2, "source_quote": synthetic_emails()[1].body},
            {"paragraph": "Leo read aloud to the group and used picture clues to explain a new word.", "child": "Leo", "source_subject": "Willow class: Leo reads aloud", "source_email_num": 3, "source_quote": synthetic_emails()[2].body},
        ],
    }


class _Request:
    def __init__(self, value): self.value = value
    def execute(self): return self.value


class FakeGmailService:
    def __init__(self, emails):
        self.emails = {e.message_id: e for e in emails}
        self.message_ids = [e.message_id for e in emails]
        self.list_calls, self.get_calls = [], []
    def users(self): return self
    def messages(self): return self
    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        return _Request({"messages": [{"id": i} for i in self.message_ids]})
    def get(self, userId="me", id=None, format="full"):
        self.get_calls.append(id)
        e = self.emails[id]
        encoded = base64.urlsafe_b64encode(e.body.encode()).decode()
        payload = {"mimeType": "text/plain", "headers": [
            {"name": "From", "value": e.sender}, {"name": "Subject", "value": e.subject},
            {"name": "Date", "value": e.date}, {"name": "To", "value": CAPTURE_RECIPIENT}],
            "body": {"data": encoded}, "parts": []}
        stamp = int(parsedate_to_datetime(e.date).timestamp() * 1000)
        return _Request({"id": id, "threadId": "thread-" + id, "internalDate": str(stamp), "snippet": e.body[:120], "payload": payload})


class FakeModelClient:
    def __init__(self, output=None): self.messages, self.calls, self.output = self, [], output or model_fixture()
    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(self.output))], usage=SimpleNamespace(input_tokens=1, output_tokens=1))


class BoundedModelClient:
    """Provider adapter with a hard pre-call count/deadline and raw journal."""
    def __init__(self, client, output_dir, max_calls=3, max_seconds=600):
        self._client, self._started = client, time.monotonic()
        self._max_calls, self._max_seconds = max_calls, max_seconds
        self.calls = []
        self.messages = self
        self.output_dir = Path(output_dir)
    def create(self, **kwargs):
        if len(self.calls) >= self._max_calls:
            raise RuntimeError("sandbox provider call budget exceeded")
        if time.monotonic() - self._started >= self._max_seconds:
            raise TimeoutError("sandbox provider wall-time budget exceeded")
        attempt = len(self.calls) + 1
        started = datetime.now(timezone.utc).isoformat()
        self.calls.append(kwargs)
        (self.output_dir / ("model-attempt-%02d.json" % attempt)).write_text(json.dumps({
            "attempt": attempt, "model": kwargs.get("model"),
            "max_tokens": kwargs.get("max_tokens"), "started_at": started,
        }, sort_keys=True) + "\n")
        try:
            response = self._client.messages.create(**kwargs)
        except Exception as exc:
            (self.output_dir / ("model-response-%02d.error.json" % attempt)).write_text(json.dumps({
                "attempt": attempt, "error_type": type(exc).__name__,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }, sort_keys=True) + "\n")
            raise
        text = "".join(getattr(block, "text", "") or "" for block in (getattr(response, "content", None) or []))
        (self.output_dir / ("model-response-%02d.txt" % len(self.calls))).write_text(text)
        return response


class CaptureTransport:
    def __init__(self): self.calls = []
    def __call__(self, **kwargs):
        if kwargs.get("to") != CAPTURE_RECIPIENT:
            raise PermissionError("sandbox transport rejects non-synthetic recipients")
        self.calls.append({"to": kwargs["to"], "subject": kwargs["subject"], "html": kwargs.get("html_body", ""), "text": kwargs.get("text_body", ""), "idempotency_key": kwargs.get("idempotency_key")})
        return {"id": "capture-%d" % len(self.calls)}


@contextmanager
def sandbox_environment(db_path, live_model=False):
    keys = {"DATABASE_PATH": str(db_path), "CLASSROOM_OPENINGS_ENABLED": "1", "ONESHOT_ONE_BRAIN_TWO_LAYER": "1", "ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS": CAPTURE_RECIPIENT, "MODEL_CHECK_ENABLED": "0", "ONESHOT_XAI_ENABLED": "0", "RESEND_API_KEY": "", "GOOGLE_TOKEN_JSON": "", "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "", "DATABASE_URL": "", "SUPABASE_URL": "", "SUPABASE_KEY": "", "RENDER_API_KEY": "", "RENDER_SERVICE_ID": ""}
    keys["ONESHOT_XAI_ENABLED"] = "1" if live_model else "0"
    # Since 2026-09-18 the send path refuses signed "See email" links with no
    # signing key and parks the letter instead. A throwaway per-run key keeps
    # the rehearsal on the real send path; it is never the production key.
    import secrets
    keys["SECRET_KEY"] = "sandbox-" + secrets.token_urlsafe(24)
    old = {k: os.environ.get(k) for k in keys}
    os.environ.update(keys)
    try: yield
    finally:
        for k, v in old.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v


class ClassroomSandbox:
    def __init__(self, output_dir=None, live_model=False):
        if live_model and not os.environ.get("XAI_API_KEY"):
            raise ValueError("--live-model requires XAI_API_KEY")
        self.output_dir = Path(output_dir or tempfile.mkdtemp(prefix="classroom-sandbox-"))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.output_dir / "sandbox.sqlite3"
        if self.db_path.exists():
            raise FileExistsError("sandbox database path already exists; use a fresh output directory")
        self.live_model = live_model
        self.service = FakeGmailService(synthetic_emails())
        self.gmail = None
        self.model = None if live_model else BoundedModelClient(FakeModelClient(), self.output_dir)
        self.transport = CaptureTransport()
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
        self.manifest = {"version": 1, "case": "classroom-core", "repository_commit": commit, "writer_model": "pending", "checker": "disabled (check=False)", "source_ids": [e.message_id for e in synthetic_emails()], "fixture_source_ids": ["synthetic-" + e.message_id for e in synthetic_emails()], "provider_budget": {"max_calls": 3, "max_seconds": 600}, "boundaries": {"prod_writes": False, "gmail_delivery": False, "provider_credentials": bool(live_model), "resend_delivery": False}, "stages": {"production_fetch": False, "gmail_get_calls": 0, "model_calls": 0, "capture_calls": 0}, "assertions": {}}

    def fetch_source_window(self):
        from scripts.classroom_sandbox_safety import sandbox_safety
        with sandbox_safety(self.output_dir, local_test_flags={"DATABASE_PATH": str(self.db_path), "CLASSROOM_OPENINGS_ENABLED": "1"}), sandbox_environment(self.db_path):
            import oneshot_digest
            self._ensure_gmail()
            rows = oneshot_digest._fetch_window_emails("sandbox-user", days=2, gmail_client=self.gmail, now=SANDBOX_NOW)
        self.manifest["stages"].update(production_fetch=True, gmail_get_calls=len(self.service.get_calls))
        return rows

    def _ensure_gmail(self):
        if self.gmail is None:
            import importlib, gmail_client
            GmailClient = importlib.reload(gmail_client).GmailClient
            self.gmail = GmailClient.__new__(GmailClient)
            self.gmail.service, self.gmail.creds = self.service, None

    def run(self):
        from scripts.classroom_sandbox_safety import sandbox_safety
        with sandbox_safety(self.output_dir, live_model=self.live_model, local_test_flags={"DATABASE_PATH": str(self.db_path)}), sandbox_environment(self.db_path, self.live_model):
            import database, digest_sender, email_service, oneshot_digest
            self._ensure_gmail()
            db = database.Database(str(self.db_path))
            uid = db.create_user(CAPTURE_RECIPIENT, "synthetic-google-id", "Sandbox Parent")
            db.add_child(uid, "Maya", school="Willow School", grade=2)
            db.add_child(uid, "Leo", school="Willow School", grade=1)
            def loader(mode, today):
                rows = oneshot_digest._fetch_window_emails(uid, days=2, gmail_client=self.gmail, now=SANDBOX_NOW)
                (self.output_dir / "decoded-sources.json").write_text(json.dumps(rows, indent=2, sort_keys=True, default=str) + "\n")
                self.manifest["stages"].update(production_fetch=True, gmail_get_calls=len(self.service.get_calls))
                if not self.live_model:
                    from oneshot_source_binding import build_registry
                    registry = build_registry(rows, CAPTURE_RECIPIENT, mailbox_user_id=uid)
                    refs = {entry.subject: entry.source_ref for entry in registry.entries}
                    self.model._client.output = model_fixture(refs)
                return rows
            old_send = email_service.send_email
            email_service.send_email = self.transport
            old_fallback = oneshot_digest._ship_without_proven_links
            fallback_calls = []
            def observe_fallback(parsed_value, error):
                fallback_calls.append(str(error))
                return old_fallback(parsed_value, error)
            oneshot_digest._ship_without_proven_links = observe_fallback
            model_client = self.model
            try:
                model_client = self.model
                if self.live_model:
                    resolved = oneshot_digest._oneshot_model(None)
                    self.manifest["writer_model"] = resolved
                    model_client = BoundedModelClient(oneshot_digest._oneshot_client(resolved), self.output_dir)
                    self.model = model_client
                else:
                    self.manifest["writer_model"] = "deterministic-fixture"
                parsed = oneshot_digest.run_oneshot_digest(db, uid, emails=None, live_source_loader=loader, persist=True, client=model_client, model=(None if self.live_model else "claude-sonnet-4-6"), check=False, as_of=SANDBOX_NOW.date().isoformat(), base_url="https://sandbox.invalid")
                if parsed.get("error"):
                    (self.output_dir / "parsed.json").write_text(json.dumps(parsed, indent=2, sort_keys=True, default=str) + "\n")
                    raise RuntimeError(parsed["error"])
                (self.output_dir / "parsed.json").write_text(json.dumps(parsed, indent=2, sort_keys=True, default=str) + "\n")
                self.manifest["assertions"]["source_binding_fallback_calls"] = len(fallback_calls)
                self.manifest["assertions"]["classroom_group_counts"] = {kid: sum(1 for row in parsed.get("_classroom_openings", []) if str(row.get("child", "")).casefold() == kid.casefold()) for kid in ("Maya", "Leo")}
                if fallback_calls:
                    raise AssertionError("source binding fallback occurred")
                self.manifest["stages"]["model_calls"] = len(model_client.calls)
                if len(model_client.calls) > self.manifest["provider_budget"]["max_calls"]:
                    raise RuntimeError("sandbox provider call budget exceeded")
                for trigger in ("sandbox", "sandbox-repeat"):
                    sender = digest_sender.DigestSender(self.gmail, "https://sandbox.invalid", db, uid)
                    sender._oneshot_path, sender._trigger_source = True, trigger
                    sender._v2_local_now_cache = SANDBOX_NOW.astimezone(ZoneInfo("America/New_York"))
                    sender.generate_and_send([CAPTURE_RECIPIENT], parsed, parsed.get("_email_count", 0))
            finally:
                self.manifest["stages"]["model_calls"] = len(getattr(model_client, "calls", []) or [])
                try:
                    email_service.send_email = old_send
                finally:
                    oneshot_digest._ship_without_proven_links = old_fallback
            self.manifest["stages"]["capture_calls"] = len(self.transport.calls)
            first, second = self.transport.calls
            with db._connection() as conn:
                receipt_count = conn.execute("SELECT COUNT(*) FROM classroom_opening_receipts WHERE user_id = ?", (uid,)).fetchone()[0]
            self.manifest["assertions"].update(first_opening_rendered='data-dn-classroom-opening="1"' in first["html"], second_opening_omitted='data-dn-classroom-opening="1"' not in second["html"], logistics_preserved="field-trip form" in first["html"].lower(), persisted_temp_db=self.db_path.exists(), receipt_count=receipt_count, receipts_persisted=receipt_count >= 3)
            from scripts.classroom_sandbox_cases import validate_result
            decoded_ids = [row.get("gmail_id") or row.get("id") for row in json.loads((self.output_dir / "decoded-sources.json").read_text())]
            checks = validate_result(parsed, first["html"], second["html"], receipt_count, decoded_ids)
            self.manifest["quality_checks"] = checks
            if not all(checks.values()):
                failed = ", ".join(key for key, value in checks.items() if not value)
                raise AssertionError("classroom sandbox quality checks failed: " + failed)
        return {"manifest": self.manifest, "captured": self.transport.calls}


def run_sandbox(output_dir=None, live_model=False):
    sandbox = ClassroomSandbox(output_dir, live_model)
    out = Path(output_dir or sandbox.output_dir)
    try:
        if live_model:
            signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError("sandbox total wall-time budget exceeded")))
            signal.alarm(600)
        result = sandbox.run()
    except Exception as exc:
        sandbox.manifest["failure"] = {"type": type(exc).__name__, "message": str(exc)}
        result = {"manifest": sandbox.manifest, "captured": sandbox.transport.calls}
        (out / "manifest.json").write_text(json.dumps(result["manifest"], indent=2, sort_keys=True) + "\n")
        _save_captures(out, result["captured"])
        raise
    finally:
        if live_model:
            signal.alarm(0)
    (out / "manifest.json").write_text(json.dumps(result["manifest"], indent=2, sort_keys=True) + "\n")
    _save_captures(out, result["captured"])
    return result


def _save_captures(out, captured):
    for i, item in enumerate(captured, 1):
        (out / f"capture-{i}.html").write_text(item["html"])
        (out / f"capture-{i}.txt").write_text(item["text"])
        message = EmailMessage()
        message["To"], message["Subject"] = item["to"], item["subject"]
        message.set_content(item["text"] or "")
        message.add_alternative(item["html"] or "", subtype="html")
        (out / f"capture-{i}.eml").write_bytes(bytes(message))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output-dir", type=Path)
    p.add_argument("--live-model", action="store_true")
    args = p.parse_args(argv)
    result = run_sandbox(args.output_dir, args.live_model)
    print(json.dumps(result["manifest"], indent=2, sort_keys=True))
    print("Capture only: no Gmail delivery or email-provider delivery occurred.")


if __name__ == "__main__": main()
