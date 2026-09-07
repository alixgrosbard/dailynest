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

from letter_ledger_sources import SourceEnvelope, is_urgent, parse_utc, utc_iso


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
          relationship_id TEXT PRIMARY KEY,
          from_fact_id TEXT NOT NULL REFERENCES facts(fact_id),
          from_occurrence_id TEXT REFERENCES occurrences(occurrence_id),
          to_fact_id TEXT NOT NULL REFERENCES facts(fact_id),
          to_occurrence_id TEXT REFERENCES occurrences(occurrence_id),
          relationship_type TEXT NOT NULL,
          source_ids TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS field_evidence (
          evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
          fact_id TEXT NOT NULL REFERENCES facts(fact_id),
          field_name TEXT NOT NULL, value TEXT, prior_value TEXT,
          source_id TEXT NOT NULL REFERENCES source_records(source_id),
          quote TEXT NOT NULL,
          decision_id TEXT NOT NULL REFERENCES decisions(decision_id),
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS fact_aliases (
          alias_fact_id TEXT PRIMARY KEY REFERENCES facts(fact_id),
          merged_into TEXT NOT NULL REFERENCES facts(fact_id),
          decision_id TEXT NOT NULL REFERENCES decisions(decision_id),
          created_at TEXT NOT NULL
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
        CREATE TABLE IF NOT EXISTS decision_sources (
          decision_id TEXT NOT NULL REFERENCES decisions(decision_id),
          source_id TEXT NOT NULL REFERENCES source_records(source_id),
          PRIMARY KEY(decision_id, source_id)
        );
        CREATE TABLE IF NOT EXISTS runs (
          run_id TEXT PRIMARY KEY, household_id TEXT NOT NULL, day TEXT NOT NULL,
          status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
          batch_count INTEGER NOT NULL DEFAULT 0, stop_reason TEXT,
          report TEXT NOT NULL DEFAULT '{}'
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
                    queue_status = (
                        source.extraction_status
                        if source.extraction_status in {"failed", "unsupported"}
                        else "pending")
                    self.connection.execute(
                        "INSERT INTO source_queue(source_id, status) VALUES (?, ?)",
                        (source.source_id, queue_status))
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

    def visible_graph(self):
        facts = self.fact_rows()
        for fact in facts:
            fact["fields"] = json.loads(fact.get("fields") or "{}")
            fact["source_ids"] = json.loads(fact.get("source_ids") or "[]")
            links = []
            seen_urls = set()
            for source_id in fact["source_ids"]:
                source = self.source_by_id(source_id)
                link_source = source
                while (link_source and not link_source.source_url and
                       link_source.parent_source_id):
                    link_source = self.source_by_id(link_source.parent_source_id)
                if (link_source and link_source.source_url and
                        link_source.source_url not in seen_urls):
                    seen_urls.add(link_source.source_url)
                    links.append({
                        "label": "See email" if link_source.gmail_id else "See source",
                        "url": link_source.source_url,
                        "source_id": source.source_id,
                    })
            fact["source_links"] = links
        occurrences = self.occurrence_rows()
        for occurrence in occurrences:
            occurrence["source_ids"] = json.loads(
                occurrence.get("source_ids") or "[]")
        relationships = self.relationship_rows()
        for relation in relationships:
            relation["source_ids"] = json.loads(
                relation.get("source_ids") or "[]")
        return {"facts": facts, "occurrences": occurrences,
                "relationships": relationships, "aliases": self.alias_rows()}

    def source_by_id(self, source_id):
        row = self.connection.execute(
            "SELECT * FROM source_records WHERE source_id=?", (source_id,)).fetchone()
        return SourceEnvelope.from_record(dict(row)) if row else None

    def source_cursor(self, account_user_id, kind="gmail"):
        row = self.connection.execute("""
            SELECT MAX(observed_at) value FROM source_records
            WHERE account_user_id=? AND kind=?
        """, (account_user_id, kind)).fetchone()
        return parse_utc(row["value"]) if row and row["value"] else None

    def requeue_source(self, source_id):
        with self.connection:
            self.connection.execute(
                "UPDATE source_queue SET status='pending', claimed_at=NULL, completed_at=NULL, decision_id=NULL WHERE source_id=?",
                (source_id,))

    def claim_batch(self, limit: int, now: datetime,
                    exclude_source_ids=None) -> List[SourceEnvelope]:
        if limit <= 0:
            return []
        now_text = utc_iso(now)
        half = limit // 2
        excluded = set(exclude_source_ids or [])
        with self.connection:
            candidates = [
                SourceEnvelope.from_record(dict(row))
                for row in self.connection.execute("""
                    SELECT s.* FROM source_records s
                    JOIN source_queue q USING(source_id)
                    WHERE q.status='pending'
                """) if row["source_id"] not in excluded]
            newest = sorted(
                candidates,
                key=lambda source: (
                    0 if is_urgent(source, now) else 1,
                    -source.observed_at.timestamp(), source.source_id))[:half]
            selected = {source.source_id for source in newest}
            oldest = sorted(
                (source for source in candidates
                 if source.source_id not in selected),
                key=lambda source: (source.observed_at, source.source_id))[
                    :limit - len(newest)]
            batch = newest + oldest
            for source in batch:
                self.connection.execute(
                    "UPDATE source_queue SET status='claimed', claimed_at=? WHERE source_id=? AND status='pending'",
                    (now_text, source.source_id))
        return batch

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
            "failed": counts.get("failed", 0),
            "unsupported": counts.get("unsupported", 0),
            "oldest_pending_age_seconds": (
                max(0, int((now - parse_utc(oldest)).total_seconds()))
                if oldest else None),
            "estimated_batches_remaining": math.ceil(pending / 40),
        }

    def decision_counts(self):
        return {row["operation"]: row["n"] for row in self.connection.execute(
            "SELECT operation, COUNT(*) n FROM decisions GROUP BY operation")}

    def source_kind_counts(self):
        return {row["kind"]: row["n"] for row in self.connection.execute(
            "SELECT kind, COUNT(*) n FROM source_records GROUP BY kind")}

    def preserve_plain_artifact(self, old_path, now: datetime):
        old_path = Path(old_path)
        if not old_path.exists():
            return None
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        artifact = Path(f"{old_path}.artifact-{stamp}")
        os.replace(old_path, artifact)
        return str(artifact)

    def preserve_for_rebuild(self, now: datetime):
        self.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.close()
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        artifact = Path(f"{self.path}.rebuild-artifact-{stamp}")
        os.replace(self.path, artifact)
        return str(artifact)

    def start_run(self, run_id, household_id, day, now):
        with self.connection:
            self.connection.execute("""
                INSERT INTO runs(run_id, household_id, day, status, started_at)
                VALUES (?, ?, ?, 'running', ?)
            """, (run_id, household_id, day, utc_iso(now)))

    def finish_run(self, run_id, status, now, batch_count, stop_reason, report):
        with self.connection:
            self.connection.execute("""
                UPDATE runs SET status=?, finished_at=?, batch_count=?,
                  stop_reason=?, report=? WHERE run_id=?
            """, (status, utc_iso(now), batch_count, stop_reason,
                  json.dumps(report, sort_keys=True, default=str), run_id))

    def run_rows(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM runs ORDER BY started_at, run_id")]
