"""
Database module for tracking processed emails and pending calendar events.
Uses SQLite for simplicity - no external database needed.
"""

import sqlite3
import json
from datetime import datetime
from pathlib import Path


class Database:
    def __init__(self, db_path: str = None):
        if db_path is None:
            db_path = Path(__file__).parent / "data" / "parentos.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_connection(self):
        return sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES)

    def _init_db(self):
        """Initialize database tables."""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Table for tracking processed emails
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS processed_emails (
                    email_id TEXT PRIMARY KEY,
                    subject TEXT,
                    sender TEXT,
                    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Table for pending calendar events (awaiting user confirmation)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pending_events (
                    event_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT,
                    start_time TEXT NOT NULL,
                    end_time TEXT,
                    all_day INTEGER DEFAULT 0,
                    child_name TEXT,
                    source_email_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    confirmed INTEGER DEFAULT 0,
                    confirmed_at TIMESTAMP,
                    calendar_event_id TEXT
                )
            """)

            # Table for digest history
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS digest_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    email_count INTEGER,
                    items_extracted INTEGER,
                    digest_content TEXT
                )
            """)

            conn.commit()

    def is_email_processed(self, email_id: str) -> bool:
        """Check if an email has already been processed."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM processed_emails WHERE email_id = ?",
                (email_id,)
            )
            return cursor.fetchone() is not None

    def mark_email_processed(self, email_id: str, subject: str, sender: str):
        """Mark an email as processed."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT OR REPLACE INTO processed_emails
                   (email_id, subject, sender, processed_at)
                   VALUES (?, ?, ?, ?)""",
                (email_id, subject, sender, datetime.now())
            )
            conn.commit()

    def add_pending_event(self, event_id: str, title: str, start_time: str,
                          end_time: str = None, description: str = None,
                          all_day: bool = False, child_name: str = None,
                          source_email_id: str = None) -> str:
        """Add a calendar event pending user confirmation."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO pending_events
                   (event_id, title, description, start_time, end_time,
                    all_day, child_name, source_email_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (event_id, title, description, start_time, end_time,
                 1 if all_day else 0, child_name, source_email_id)
            )
            conn.commit()
            return event_id

    def get_pending_event(self, event_id: str) -> dict:
        """Get a pending event by ID."""
        with self._get_connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM pending_events WHERE event_id = ?",
                (event_id,)
            )
            row = cursor.fetchone()
            if row:
                return dict(row)
            return None

    def confirm_event(self, event_id: str, calendar_event_id: str):
        """Mark an event as confirmed and store the Google Calendar event ID."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE pending_events
                   SET confirmed = 1, confirmed_at = ?, calendar_event_id = ?
                   WHERE event_id = ?""",
                (datetime.now(), calendar_event_id, event_id)
            )
            conn.commit()

    def is_event_confirmed(self, event_id: str) -> bool:
        """Check if an event has already been confirmed."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT confirmed FROM pending_events WHERE event_id = ?",
                (event_id,)
            )
            row = cursor.fetchone()
            return row is not None and row[0] == 1

    def log_digest(self, email_count: int, items_extracted: int, content: str):
        """Log a sent digest for history."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO digest_history
                   (email_count, items_extracted, digest_content)
                   VALUES (?, ?, ?)""",
                (email_count, items_extracted, content)
            )
            conn.commit()

    def cleanup_old_records(self, days: int = 30):
        """Remove records older than specified days."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """DELETE FROM processed_emails
                   WHERE processed_at < datetime('now', ?)""",
                (f'-{days} days',)
            )
            cursor.execute(
                """DELETE FROM pending_events
                   WHERE created_at < datetime('now', ?) AND confirmed = 0""",
                (f'-{days} days',)
            )
            conn.commit()
