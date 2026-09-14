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

    def user_by_email(self, email):
        row = self.connection.execute(
            "SELECT * FROM users WHERE lower(email)=lower(?)", (email,)).fetchone()
        return dict(row) if row else None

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
            "SELECT * FROM user_tokens WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    def google_scopes(self, user_id):
        token = self.oauth_token(user_id) or {}
        return token.get("scopes") or ""

    def google_credentials(self, user_id):
        """Build credentials in memory. Refreshes are never persisted."""
        from datetime import datetime
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from token_manager import decrypt_token
        import os

        token = self.oauth_token(user_id)
        if not token:
            return None
        expiry = token.get("token_expiry")
        if isinstance(expiry, str) and expiry:
            try:
                expiry = datetime.fromisoformat(expiry)
            except ValueError:
                expiry = None
        credentials = Credentials(
            token=decrypt_token(token["access_token"]),
            refresh_token=(decrypt_token(token["refresh_token"])
                           if token.get("refresh_token") else None),
            token_uri="https://oauth2.googleapis.com/token",
            client_id=os.environ.get("GOOGLE_CLIENT_ID"),
            client_secret=os.environ.get("GOOGLE_CLIENT_SECRET"),
            scopes=None,
            expiry=expiry,
        )
        if credentials.expired and credentials.refresh_token:
            # Request accepts timeout on invocation, not construction.
            request = Request()
            def bounded_request(*args, **kwargs):
                kwargs.setdefault("timeout", 30)
                return request(*args, **kwargs)
            credentials.refresh(bounded_request)
        return credentials

    def published_calendars(self, household_id):
        rows = self.connection.execute("""
            SELECT DISTINCT sc.* FROM school_calendars sc
            JOIN children c ON (
              lower(trim(c.school)) = lower(trim(sc.school_name)) OR
              lower(trim(c.school)) = lower(trim(sc.school_key)))
            JOIN users u ON u.id=c.user_id
            WHERE u.household_id=? ORDER BY sc.id
        """, (household_id,))
        result = []
        for row in rows:
            calendar = dict(row)
            events = self.connection.execute("""
                SELECT * FROM school_calendar_events
                WHERE calendar_id=? ORDER BY date, title
            """, (calendar["id"],))
            calendar["events"] = [dict(item) for item in events]
            result.append(calendar)
        return result
