"""Transactional SQLite state for the isolated Letter Ledger shadow."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Any, Dict, Iterable, List, Optional

from letter_ledger_sources import SourceEnvelope, parse_utc, utc_iso


SCHEMA_VERSION = 1


@dataclass
class OpenResult:
    journal: Optional["Journal"]
    failure: Optional[Dict[str, Any]] = None


class Journal:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self._create_schema()

    @classmethod
    def open_checked(cls, path, now=None):
        path = Path(path)
        now = now or datetime.now(timezone.utc)
        if path.exists():
            try:
                conn = sqlite3.connect(str(path))
                check = conn.execute("PRAGMA quick_check").fetchone()[0]
                conn.close()
                if check != "ok":
                    raise sqlite3.DatabaseError(check)
            except (sqlite3.DatabaseError, OSError) as error:
                stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                corrupt = Path(f"{path}.corrupt-{stamp}")
                os.replace(path, corrupt)
                return OpenResult(None, {
                    "code": "corrupt_shadow_journal",
                    "detail": f"{type(error).__name__}: {error}",
                    "quarantined_path": str(corrupt),
                })
        return OpenResult(cls(path))

    def close(self):
        self.connection.close()

    def _create_schema(self):
        self.connection.executescript("""
        CREATE TABLE IF NOT EXISTS source_records (
          source_id TEXT PRIMARY KEY,
          source_family_id TEXT NOT NULL,
          parent_source_id TEXT REFERENCES source_records(source_id),
          household_id TEXT NOT NULL,
          account_user_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          observed_at TEXT NOT NULL,
          source_date TEXT,
          title TEXT NOT NULL,
          body TEXT NOT NULL,
          gmail_id TEXT,
          thread_id TEXT,
          source_url TEXT,
          content_digest TEXT NOT NULL,
          extraction_status TEXT NOT NULL,
          extractor_version TEXT NOT NULL,
          metadata TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS source_queue (
          source_id TEXT PRIMARY KEY REFERENCES source_records(source_id),
          status TEXT NOT NULL DEFAULT 'pending',
          claimed_at TEXT,
          completed_at TEXT,
          decision_id TEXT,
          last_error TEXT
        );
        CREATE TABLE IF NOT EXISTS facts (
          fact_id TEXT PRIMARY KEY, fact_type TEXT NOT NULL, title TEXT NOT NULL,
          child TEXT, visibility TEXT NOT NULL DEFAULT 'show',
          fields TEXT NOT NULL DEFAULT '{}', source_ids TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS occurrences (
          occurrence_id TEXT PRIMARY KEY, fact_id TEXT NOT NULL REFERENCES facts(fact_id),
          date TEXT, time TEXT, location TEXT, recurrence_source_id TEXT,
          source_ids TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS relationships (
          relationship_id TEXT PRIMARY KEY, from_fact_id TEXT NOT NULL,
          from_occurrence_id TEXT, to_fact_id TEXT NOT NULL,
          to_occurrence_id TEXT, relationship_type TEXT NOT NULL,
          source_ids TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS field_evidence (
          evidence_id INTEGER PRIMARY KEY AUTOINCREMENT, fact_id TEXT NOT NULL,
          field_name TEXT NOT NULL, value TEXT, prior_value TEXT,
          source_id TEXT NOT NULL, quote TEXT NOT NULL, decision_id TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS fact_aliases (
          alias_fact_id TEXT PRIMARY KEY, merged_into TEXT NOT NULL,
          decision_id TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS decisions (
          decision_id TEXT PRIMARY KEY, operation TEXT NOT NULL,
          writer_model TEXT NOT NULL, prompt_version TEXT NOT NULL,
          schema_version TEXT NOT NULL, source_ids TEXT NOT NULL,
          linked_fact_ids TEXT NOT NULL DEFAULT '[]',
          linked_occurrence_ids TEXT NOT NULL DEFAULT '[]',
          evidence_quotes TEXT NOT NULL DEFAULT '{}', payload TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS runs (
          run_id TEXT PRIMARY KEY, household_id TEXT NOT NULL, day TEXT NOT NULL,
          status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
          batch_count INTEGER NOT NULL DEFAULT 0, stop_reason TEXT,
          report TEXT NOT NULL DEFAULT '{}', UNIQUE(household_id, day)
        );
        """)
        self.connection.commit()

    def journal_sources(self, sources: Iterable[SourceEnvelope]) -> int:
        inserted = 0
        with self.connection:
            for source in sources:
                record = source.to_record()
                columns = ",".join(record)
                marks = ",".join("?" for _ in record)
                cursor = self.connection.execute(
                    f"INSERT OR IGNORE INTO source_records ({columns}) VALUES ({marks})",
                    tuple(record.values()))
                if cursor.rowcount:
                    inserted += 1
                    self.connection.execute(
                        "INSERT INTO source_queue(source_id, status) VALUES (?, 'pending')",
                        (source.source_id,))
        return inserted

    def source_rows(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM source_records ORDER BY rowid")]

    def fact_rows(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM facts ORDER BY created_at, fact_id")]

    def queue_status(self, source_id):
        row = self.connection.execute(
            "SELECT status FROM source_queue WHERE source_id=?", (source_id,)).fetchone()
        return row["status"] if row else None

    def decision_rows(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM decisions ORDER BY created_at, decision_id")]

    def occurrence_rows(self, fact_id=None):
        if fact_id:
            rows = self.connection.execute(
                "SELECT * FROM occurrences WHERE fact_id=? ORDER BY date, time, occurrence_id",
                (fact_id,))
        else:
            rows = self.connection.execute(
                "SELECT * FROM occurrences ORDER BY date, time, occurrence_id")
        return [dict(row) for row in rows]

    def relationship_rows(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM relationships ORDER BY relationship_id")]

    def evidence_rows(self, fact_id, field_name=None):
        if field_name:
            rows = self.connection.execute(
                "SELECT * FROM field_evidence WHERE fact_id=? AND field_name=? ORDER BY evidence_id",
                (fact_id, field_name))
        else:
            rows = self.connection.execute(
                "SELECT * FROM field_evidence WHERE fact_id=? ORDER BY evidence_id",
                (fact_id,))
        return [dict(row) for row in rows]

    def alias_rows(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM fact_aliases ORDER BY alias_fact_id")]

    def source_by_id(self, source_id):
        row = self.connection.execute(
            "SELECT * FROM source_records WHERE source_id=?", (source_id,)).fetchone()
        return SourceEnvelope.from_record(dict(row)) if row else None

    def requeue_source(self, source_id):
        with self.connection:
            self.connection.execute(
                "UPDATE source_queue SET status='pending', claimed_at=NULL, completed_at=NULL, decision_id=NULL WHERE source_id=?",
                (source_id,))

    def claim_batch(self, limit: int, now: datetime) -> List[SourceEnvelope]:
        if limit <= 0:
            return []
        now_text = utc_iso(now)
        urgent_cutoff = utc_iso(now.replace(microsecond=0))
        from datetime import timedelta
        urgent_end = utc_iso(now + timedelta(days=14))
        urgent_start = utc_iso(now - timedelta(days=1))
        half = limit // 2
        with self.connection:
            urgent = list(self.connection.execute("""
                SELECT s.* FROM source_records s JOIN source_queue q USING(source_id)
                WHERE q.status='pending' AND s.source_date BETWEEN ? AND ?
                ORDER BY s.source_date ASC, s.observed_at DESC LIMIT ?
            """, (urgent_start, urgent_end, half)))
            selected = {row["source_id"] for row in urgent}
            old_limit = limit - len(urgent)
            old = list(self.connection.execute("""
                SELECT s.* FROM source_records s JOIN source_queue q USING(source_id)
                WHERE q.status='pending' AND s.source_id NOT IN (
                  SELECT s2.source_id FROM source_records s2 JOIN source_queue q2 USING(source_id)
                  WHERE q2.status='pending' AND s2.source_date BETWEEN ? AND ?
                  ORDER BY s2.source_date ASC, s2.observed_at DESC LIMIT ?
                )
                ORDER BY s.observed_at ASC, s.source_id ASC LIMIT ?
            """, (urgent_start, urgent_end, half, old_limit)))
            rows = urgent + old
            if len(rows) < limit:
                selected.update(row["source_id"] for row in rows)
                marks = ",".join("?" for _ in selected) or "''"
                spill = list(self.connection.execute(
                    f"SELECT s.* FROM source_records s JOIN source_queue q USING(source_id) "
                    f"WHERE q.status='pending' AND s.source_id NOT IN ({marks}) "
                    "ORDER BY s.observed_at ASC LIMIT ?",
                    (*selected, limit - len(rows))))
                rows.extend(spill)
            for row in rows:
                self.connection.execute(
                    "UPDATE source_queue SET status='claimed', claimed_at=? WHERE source_id=? AND status='pending'",
                    (now_text, row["source_id"]))
        return [SourceEnvelope.from_record(dict(row)) for row in rows]

    def finish_source(self, source_id: str, decision_id: str):
        with self.connection:
            self.connection.execute(
                "UPDATE source_queue SET status='completed', completed_at=?, decision_id=? WHERE source_id=?",
                (utc_iso(datetime.now(timezone.utc)), decision_id, source_id))

    def release_source(self, source_id: str, error: Optional[str] = None):
        with self.connection:
            self.connection.execute(
                "UPDATE source_queue SET status='pending', claimed_at=NULL, last_error=? WHERE source_id=?",
                (error, source_id))

    def queue_progress(self, now: datetime) -> Dict[str, Any]:
        counts = {row["status"]: row["n"] for row in self.connection.execute(
            "SELECT status, COUNT(*) n FROM source_queue GROUP BY status")}
        oldest = self.connection.execute("""
            SELECT MIN(s.observed_at) oldest FROM source_records s
            JOIN source_queue q USING(source_id) WHERE q.status='pending'
        """).fetchone()["oldest"]
        pending = counts.get("pending", 0)
        return {
            "pending": pending,
            "claimed": counts.get("claimed", 0),
            "completed": counts.get("completed", 0),
            "oldest_pending_age_seconds": (
                max(0, int((now - parse_utc(oldest)).total_seconds()))
                if oldest else None),
            "estimated_batches_remaining": math.ceil(pending / 40),
        }

    def preserve_plain_artifact(self, old_path, now: datetime):
        old_path = Path(old_path)
        if not old_path.exists():
            return None
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        artifact = Path(f"{old_path}.artifact-{stamp}")
        os.replace(old_path, artifact)
        return str(artifact)
