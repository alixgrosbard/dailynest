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
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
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
    return (
        SyntheticEmail("teacher-1", "Ms. Chen <chen@class.invalid>", "Willow class: building bridges", "Mon, 14 Sep 2026 08:00:00 +0000", "This week Maya tested bridge designs with blocks, measured which spans held, and explained why her strongest bridge worked."),
        SyntheticEmail("teacher-2", "Ms. Chen <chen@class.invalid>", "Willow class: Leo reads aloud", "Mon, 14 Sep 2026 09:00:00 +0000", "Leo read a page from our class book aloud to the group and used picture clues to explain a new word."),
        SyntheticEmail("logistics-1", "Willow School <office@school.invalid>", "Willow: forms and photo permission", "Mon, 14 Sep 2026 10:00:00 +0000", "Please return the field-trip form by Friday. Optional classroom photos are here: https://photos.invalid/willow-week. Contact the front office with questions."),
        SyntheticEmail("welcome-1", "Willow School <office@school.invalid>", "Welcome to Willow", "Mon, 14 Sep 2026 11:00:00 +0000", "Welcome to the school community. Read the family portal here: https://school.invalid/portal."),
    )


def model_fixture():
    return {
        "summary": "Maya tested bridges and Leo read aloud.",
        "events": [{"title": "Return Willow field-trip form", "date": "2026-09-18", "time": "", "child": "Family", "description": "Please return the field-trip form by Friday.", "source_subject": "Willow: forms and photo permission", "source_email_num": 3, "source_quote": "Please return the field-trip form by Friday."}],
        "action_items": [{"task": "Return the Willow field-trip form", "deadline": "2026-09-18", "child": "Family", "urgency": "HIGH", "source_subject": "Willow: forms and photo permission", "source_email_num": 3, "source_quote": "Please return the field-trip form by Friday."}],
        "items_to_bring": [], "schedule_changes": [], "coming_up": [],
        "classroom_openings": [
            {"paragraph": "Maya tested bridge designs with blocks and explained why her strongest bridge worked.", "child": "Maya", "source_subject": "Willow class: building bridges", "source_email_num": 1, "source_quote": synthetic_emails()[0].body},
            {"paragraph": "Leo read aloud to the group and used picture clues to explain a new word.", "child": "Leo", "source_subject": "Willow class: Leo reads aloud", "source_email_num": 2, "source_quote": synthetic_emails()[1].body},
        ],
    }


class _Request:
    def __init__(self, value): self.value = value
    def execute(self): return self.value


class FakeGmailService:
    def __init__(self, emails):
        self.emails = {e.message_id: e for e in emails}
        self.list_calls, self.get_calls = [], []
    def users(self): return self
    def messages(self): return self
    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        return _Request({"messages": [{"id": i} for i in self.emails]})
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
    def __init__(self): self.messages, self.calls = self, []
    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(model_fixture()))], usage=SimpleNamespace(input_tokens=1, output_tokens=1))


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
        import importlib, gmail_client
        GmailClient = importlib.reload(gmail_client).GmailClient
        self.gmail = GmailClient.__new__(GmailClient)
        self.gmail.service, self.gmail.creds = self.service, None
        self.model = None if live_model else FakeModelClient()
        self.transport = CaptureTransport()
        self.manifest = {"version": 1, "case": "classroom-core", "source_ids": [e.message_id for e in synthetic_emails()], "fixture_source_ids": ["synthetic-" + e.message_id for e in synthetic_emails()], "provider_budget": {"max_calls": 3, "max_seconds": 600}, "boundaries": {"prod_writes": False, "gmail_delivery": False, "provider_credentials": bool(live_model), "resend_delivery": False}, "stages": {"production_fetch": False, "gmail_get_calls": 0, "model_calls": 0, "capture_calls": 0}, "assertions": {}}

    def fetch_source_window(self):
        import oneshot_digest
        rows = oneshot_digest._fetch_window_emails("sandbox-user", days=2, gmail_client=self.gmail, now=SANDBOX_NOW, allow_social=True)
        self.manifest["stages"].update(production_fetch=True, gmail_get_calls=len(self.service.get_calls))
        return rows

    def run(self):
        import database, digest_sender, email_service, oneshot_digest
        from scripts.classroom_sandbox_safety import sandbox_safety
        with sandbox_safety(self.output_dir, live_model=self.live_model, local_test_flags={"DATABASE_PATH": str(self.db_path)}), sandbox_environment(self.db_path, self.live_model):
            db = database.Database(str(self.db_path))
            uid = db.create_user(CAPTURE_RECIPIENT, "synthetic-google-id", "Sandbox Parent")
            db.add_child(uid, "Maya", school="Willow School", grade=2)
            db.add_child(uid, "Leo", school="Willow School", grade=1)
            def loader(mode, today):
                rows = oneshot_digest._fetch_window_emails(uid, days=2, gmail_client=self.gmail, now=SANDBOX_NOW, allow_social=True)
                self.manifest["stages"].update(production_fetch=True, gmail_get_calls=len(self.service.get_calls))
                return rows
            old_send = email_service.send_email
            email_service.send_email = self.transport
            try:
                parsed = oneshot_digest.run_oneshot_digest(db, uid, emails=None, live_source_loader=loader, persist=True, client=self.model, model=(None if self.live_model else "claude-sonnet-4-6"), check=False, as_of=SANDBOX_NOW.date().isoformat(), base_url="https://sandbox.invalid")
                if parsed.get("error"): raise RuntimeError(parsed["error"])
                self.manifest["stages"]["model_calls"] = len(self.model.calls)
                if len(self.model.calls) > self.manifest["provider_budget"]["max_calls"]:
                    raise RuntimeError("sandbox provider call budget exceeded")
                for trigger in ("sandbox", "sandbox-repeat"):
                    sender = digest_sender.DigestSender(self.gmail, "https://sandbox.invalid", db, uid)
                    sender._oneshot_path, sender._trigger_source = True, trigger
                    sender.generate_and_send([CAPTURE_RECIPIENT], parsed, parsed.get("_email_count", 0))
            finally: email_service.send_email = old_send
            self.manifest["stages"]["capture_calls"] = len(self.transport.calls)
            first, second = self.transport.calls
            self.manifest["assertions"].update(second_opening_omitted='data-dn-classroom-opening="1"' not in second["html"], logistics_preserved="field-trip form" in first["html"].lower(), persisted_temp_db=self.db_path.exists())
        return {"manifest": self.manifest, "captured": self.transport.calls}


def run_sandbox(output_dir=None, live_model=False):
    sandbox = ClassroomSandbox(output_dir, live_model)
    result = sandbox.run()
    out = Path(output_dir or sandbox.output_dir)
    (out / "manifest.json").write_text(json.dumps(result["manifest"], indent=2, sort_keys=True) + "\n")
    for i, item in enumerate(result["captured"], 1):
        (out / f"capture-{i}.html").write_text(item["html"])
        (out / f"capture-{i}.txt").write_text(item["text"])
        message = EmailMessage()
        message["To"], message["Subject"] = item["to"], item["subject"]
        message.set_content(item["text"] or "")
        message.add_alternative(item["html"] or "", subtype="html")
        (out / f"capture-{i}.eml").write_bytes(bytes(message))
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output-dir", type=Path)
    p.add_argument("--live-model", action="store_true")
    args = p.parse_args(argv)
    result = run_sandbox(args.output_dir, args.live_model)
    print(json.dumps(result["manifest"], indent=2, sort_keys=True))
    print("Capture only: no Gmail delivery or email-provider delivery occurred.")


if __name__ == "__main__": main()
