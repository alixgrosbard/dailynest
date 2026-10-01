import ast
import sqlite3
from pathlib import Path

import pytest

from letter_ledger_shadow_reader import ShadowCustomerReader
from delivery_guard import assert_delivery_allowed, forbid_delivery


SHADOW_MODULES = (
    "letter_ledger_journal.py",
    "letter_ledger_sources.py",
    "letter_ledger_shadow_reader.py",
    "letter_ledger_shadow.py",
    "letter_ledger_writer.py",
    "letter_ledger_renderer.py",
)


def test_shadow_modules_do_not_import_delivery_dependencies():
    forbidden = {"email_service", "digest_sender", "notification_service"}
    for filename in SHADOW_MODULES:
        tree = ast.parse(Path(filename).read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert not imported & forbidden, (filename, imported & forbidden)


@pytest.mark.sqlite_only("opens a standalone SQLite customer file read-only and expects sqlite3's 'readonly database' error")
def test_customer_reader_is_query_only(tmp_path):
    path = tmp_path / "customer.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u1', 'a@example.com', 'h1')")
    connection.commit()
    connection.close()

    with ShadowCustomerReader(path) as reader:
        assert reader.household_members("h1") == [
            {"id": "u1", "email": "a@example.com", "household_id": "h1"}
        ]
        with pytest.raises(sqlite3.OperationalError):
            reader.connection.execute("UPDATE users SET email='x'")


def test_runtime_delivery_guard_fails_closed():
    with forbid_delivery():
        with pytest.raises(RuntimeError, match="delivery call reached"):
            assert_delivery_allowed()
    assert_delivery_allowed()


def test_gmail_transport_is_blocked_by_shadow_guard():
    import importlib.util
    path = Path(__file__).parent.parent / "gmail_client.py"
    spec = importlib.util.spec_from_file_location("gmail_client_guard_test", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except ImportError as error:
        pytest.skip(f"real Gmail client dependencies unavailable: {error}")

    client = object.__new__(module.GmailClient)
    with forbid_delivery():
        with pytest.raises(RuntimeError, match="delivery call reached"):
            client.send_email("x@example.com", "subject", "<p>body</p>")
