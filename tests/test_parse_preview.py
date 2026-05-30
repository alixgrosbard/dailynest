"""Test the side-effect-free parser title preview (main.dry_run_parse_titles).

The whole point of the tool is QA with ZERO side effects, so the test pins
both: (1) correct raw->sanitized title shaping, and (2) that nothing is
persisted. Gmail / Anthropic / OAuth are all mocked so it runs offline.
"""
import tempfile

import main
import auth
import smart_scanner
import claude_parser
from database import Database


def test_parse_preview_shapes_titles_and_writes_nothing(monkeypatch):
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/pp.db")
    uid = db.create_user("preview@x.com", "g-prev", "Pat")

    # No real OAuth / Gmail / Anthropic.
    monkeypatch.setattr(main, "Database", lambda: db)
    monkeypatch.setattr(auth, "get_user_credentials", lambda u: object())
    monkeypatch.setattr(main, "_build_gmail_client_from_creds", lambda c: object())
    monkeypatch.setattr(smart_scanner.SmartScanner, "__init__", lambda self, **k: None)
    monkeypatch.setattr(smart_scanner.SmartScanner, "_fetch_email_metadata",
                        lambda self, h: [{"id": "e1", "subject": "S", "sender": "a@s.edu"}])
    monkeypatch.setattr(smart_scanner.SmartScanner, "_exclude_own_emails", lambda self, m: m)
    monkeypatch.setattr(smart_scanner.SmartScanner, "_keyword_pre_filter",
                        lambda self, m: (["e1"], []))
    monkeypatch.setattr(smart_scanner.SmartScanner, "_fetch_full_emails",
                        lambda self, ids: [{"id": "e1", "subject": "S",
                                            "sender": "a@s.edu", "body": "x"}])
    monkeypatch.setattr(claude_parser.ClaudeParser, "__init__", lambda self, **k: None)
    monkeypatch.setattr(claude_parser.ClaudeParser, "_parse_batch", lambda self, emails: {
        "events": [{"title": "LITTLE CHAMPS", "child": "Jack",
                    "date": "2026-06-01", "source_subject": "S"}],
        "action_items": [{"task": "send checks to Camp Cedar, 1758 Beacon Street, "
                                  "Brookline, MA 02445 (before this date)",
                          "child": "Family", "deadline": "", "source_subject": "S"}],
    })

    res = main.dry_run_parse_titles(uid, hours_back=72, max_emails=12)

    # shaping: raw straight from parser, sanitized = render-time cleanup
    assert res["email_count"] == 1
    by_raw = {i["raw_title"]: i for i in res["items"]}
    assert by_raw["LITTLE CHAMPS"]["sanitized_title"] == "Little Champs"
    camp = next(i for i in res["items"] if i["type"] == "action")
    assert camp["sanitized_title"] == "send checks to Camp Cedar (before this date)"

    # SIDE-EFFECT-FREE: nothing persisted by the preview path.
    with db._connection() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM processed_emails")
        assert c.fetchone()[0] == 0
        c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='learned_senders'")
        if c.fetchone():
            c.execute("SELECT COUNT(*) FROM learned_senders")
            assert c.fetchone()[0] == 0
