"""Narrow, query-only access to customer data for Ledger shadows."""

from pathlib import Path
import sqlite3
from urllib.parse import quote


class ShadowCustomerReader:
    def __init__(self, database_path):
        self.database_path = Path(database_path).resolve()
        uri = "file:" + quote(str(self.database_path)) + "?mode=ro"
        self.connection = sqlite3.connect(uri, uri=True)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA query_only=ON")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        self.connection.close()

    def household_members(self, household_id):
        rows = self.connection.execute(
            "SELECT id, email, household_id FROM users WHERE household_id=? ORDER BY id",
            (household_id,))
        return [dict(row) for row in rows]

    def user(self, user_id):
        row = self.connection.execute(
            "SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    def children(self, user_id):
        rows = self.connection.execute(
            "SELECT * FROM children WHERE user_id=? ORDER BY id", (user_id,))
        return [dict(row) for row in rows]

    def oauth_token(self, user_id):
        row = self.connection.execute(
            "SELECT * FROM oauth_tokens WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    def published_calendars(self, household_id):
        rows = self.connection.execute(
            "SELECT * FROM school_calendars WHERE household_id=? ORDER BY id",
            (household_id,))
        return [dict(row) for row in rows]

