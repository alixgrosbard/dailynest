"""Transactional SQLite state for the isolated Letter Ledger shadow."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Any, Dict, Iterable, List, Optional

from letter_ledger_sources import SourceEnvelope, is_urgent, parse_utc, segment_source, utc_iso


SCHEMA_VERSION = 1


@dataclass
class OpenResult:
    journal: Optional["Journal"]
    failure: Optional[Dict[str, Any]] = None


class Journal:
    def __init__(self, path, household_id=None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self._create_schema()
        if household_id:
            existing = self.connection.execute(
                "SELECT value FROM journal_meta WHERE key='household_id'").fetchone()
            if existing and existing["value"] != str(household_id):
                self.close()
                raise ValueError("journal belongs to a different household")
            with self.connection:
                self.connection.execute(
                    "INSERT OR IGNORE INTO journal_meta(key, value) VALUES ('household_id', ?)",
                    (str(household_id),))

    @classmethod
    def open_checked(cls, path, now=None, *, allow_rebuild=False,
                     household_id=None):
        path = Path(path)
        now = now or datetime.now(timezone.utc)
        marker = Path(f"{path}.quarantined.json")
        if marker.exists() and not allow_rebuild:
            return OpenResult(None, {
                "code": "quarantined_shadow_journal",
                "detail": "explicit rebuild required",
                "marker_path": str(marker),
            })
        if marker.exists() and allow_rebuild:
            stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            os.replace(marker, Path(f"{marker}.cleared-{stamp}"))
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
                sidecars = []
                for suffix in ("-wal", "-shm"):
                    sidecar = Path(f"{path}{suffix}")
                    if sidecar.exists():
                        moved = Path(f"{corrupt}{suffix}")
                        os.replace(sidecar, moved)
                        sidecars.append(str(moved))
                failure = {
                    "code": "corrupt_shadow_journal",
                    "detail": f"{type(error).__name__}: {error}",
                    "quarantined_path": str(corrupt),
                    "sidecars": sidecars,
                }
                marker.write_text(json.dumps(failure, sort_keys=True),
                                  encoding="utf-8")
                return OpenResult(None, failure)
        return OpenResult(cls(path, household_id=household_id))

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
        CREATE TABLE IF NOT EXISTS journal_meta (
          key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS source_checkpoints (
          account_user_id TEXT NOT NULL, kind TEXT NOT NULL,
          enumerated_through TEXT NOT NULL,
          PRIMARY KEY(account_user_id, kind)
        );
        CREATE TABLE IF NOT EXISTS source_scan_checkpoints (
          account_user_id TEXT NOT NULL, kind TEXT NOT NULL,
          state TEXT NOT NULL, updated_at TEXT NOT NULL,
          PRIMARY KEY(account_user_id, kind)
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
          source_ids TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'active',
          recurrence_rule TEXT, recurrence_end TEXT, exception_of TEXT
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
          occurrence_id TEXT REFERENCES occurrences(occurrence_id),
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
        CREATE TABLE IF NOT EXISTS household_day_claims (
          household_id TEXT NOT NULL, day TEXT NOT NULL,
          run_id TEXT NOT NULL, claimed_at TEXT NOT NULL,
          PRIMARY KEY(household_id, day)
        );
        CREATE TABLE IF NOT EXISTS writer_attempts (
          attempt_id TEXT PRIMARY KEY, run_id TEXT,
          source_ids TEXT NOT NULL, writer_model TEXT NOT NULL,
          prompt_version TEXT NOT NULL, schema_version TEXT NOT NULL,
          prompt TEXT NOT NULL, raw_response TEXT NOT NULL,
          validated_ops TEXT NOT NULL, rejected_ops TEXT NOT NULL,
          graph_revision TEXT NOT NULL, created_at TEXT NOT NULL
        );
        """)
        self._ensure_column("occurrences", "status", "TEXT NOT NULL DEFAULT 'active'")
        self._ensure_column("occurrences", "recurrence_rule", "TEXT")
        self._ensure_column("occurrences", "recurrence_end", "TEXT")
        self._ensure_column("occurrences", "exception_of", "TEXT")
        self._ensure_column("field_evidence", "occurrence_id", "TEXT")
        self.connection.commit()

    def _ensure_column(self, table, name, declaration):
        columns = {row["name"] for row in self.connection.execute(
            f"PRAGMA table_info({table})")}
        if name not in columns:
            self.connection.execute(
                f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")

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
                        if source.extraction_status in {"failed", "unsupported", "excluded"}
                        else "pending")
                    self.connection.execute(
                        "INSERT INTO source_queue(source_id, status) VALUES (?, ?)",
                        (source.source_id, queue_status))
                if (source.kind == "gmail" and
                        source.extraction_status == "extracted" and
                        source.gmail_id):
                    self.connection.execute("""
                        UPDATE source_queue SET status='superseded',
                          last_error='recovered by later source revision'
                        WHERE source_id IN (
                          SELECT source_id FROM source_records
                          WHERE account_user_id=? AND gmail_id=?
                            AND kind='gmail' AND extraction_status='failed'
                            AND json_extract(metadata, '$.retry_reason') IS NOT NULL
                            AND source_id != ?
                        ) AND status='failed'
                    """, (source.account_user_id, source.gmail_id,
                          source.source_id))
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
            SELECT enumerated_through value FROM source_checkpoints
            WHERE account_user_id=? AND kind=?
        """, (account_user_id, kind)).fetchone()
        return parse_utc(row["value"]) if row and row["value"] else None

    def set_source_checkpoint(self, account_user_id, kind, enumerated_through):
        with self.connection:
            self.connection.execute("""
                INSERT INTO source_checkpoints(account_user_id, kind, enumerated_through)
                VALUES (?, ?, ?)
                ON CONFLICT(account_user_id, kind) DO UPDATE SET
                  enumerated_through=excluded.enumerated_through
            """, (account_user_id, kind, utc_iso(enumerated_through)))

    def source_scan_state(self, account_user_id, kind="gmail"):
        row = self.connection.execute(
            "SELECT state FROM source_scan_checkpoints WHERE account_user_id=? AND kind=?",
            (account_user_id, kind)).fetchone()
        return json.loads(row["state"]) if row else None

    def set_source_scan_state(self, account_user_id, kind, state, updated_at=None):
        updated_at = updated_at or datetime.now(timezone.utc)
        with self.connection:
            self.connection.execute("""
                INSERT INTO source_scan_checkpoints(account_user_id, kind, state, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(account_user_id, kind) DO UPDATE SET
                  state=excluded.state, updated_at=excluded.updated_at
            """, (account_user_id, kind, json.dumps(state, sort_keys=True),
                   utc_iso(updated_at)))

    def clear_source_scan_state(self, account_user_id, kind="gmail"):
        with self.connection:
            self.connection.execute(
                "DELETE FROM source_scan_checkpoints WHERE account_user_id=? AND kind=?",
                (account_user_id, kind))

    def requeue_source(self, source_id):
        with self.connection:
            self.connection.execute(
                "UPDATE source_queue SET status='pending', claimed_at=NULL, completed_at=NULL, decision_id=NULL WHERE source_id=?",
                (source_id,))
            current = self.source_by_id(source_id)
            while (current and current.kind == "source_segment" and
                   current.parent_source_id):
                self.connection.execute("""
                    UPDATE source_queue SET status='segmented', completed_at=NULL,
                      decision_id=NULL WHERE source_id=? AND status='completed'
                """, (current.parent_source_id,))
                current = self.source_by_id(current.parent_source_id)

    def segment_pending_source(self, source_id, max_body_chars):
        """Persist lossless children and remove their parent from writer eligibility."""
        parent = self.source_by_id(source_id)
        if parent is None:
            raise ValueError("source unavailable")
        existing = [SourceEnvelope.from_record(dict(row)) for row in
                    self.connection.execute("""
                        SELECT s.* FROM source_records s
                        WHERE s.parent_source_id=? AND s.kind='source_segment'
                        ORDER BY CAST(json_extract(s.metadata, '$.segment_index') AS INTEGER)
                    """, (source_id,))]
        if existing:
            return existing
        segments = segment_source(parent, max_body_chars)
        if not segments:
            return []
        with self.connection:
            status = self.queue_status(source_id)
            if status not in {"pending", "claimed", "segmented"}:
                raise ValueError(f"source cannot be segmented from {status}")
            for segment in segments:
                record = segment.to_record()
                columns = ",".join(record)
                marks = ",".join("?" for _ in record)
                self.connection.execute(
                    f"INSERT INTO source_records ({columns}) VALUES ({marks})",
                    tuple(record.values()))
                self.connection.execute(
                    "INSERT INTO source_queue(source_id, status) VALUES (?, 'pending')",
                    (segment.source_id,))
            self.connection.execute(
                "UPDATE source_queue SET status='segmented', claimed_at=NULL, "
                "last_error='losslessly segmented for writer capacity' WHERE source_id=?",
                (source_id,))
        return segments

    def claim_batch(self, limit: int, now: datetime,
                    exclude_source_ids=None, lease_seconds=900) -> List[SourceEnvelope]:
        if limit <= 0:
            return []
        now_text = utc_iso(now)
        half = limit // 2
        excluded = set(exclude_source_ids or [])
        with self.connection:
            lease_cutoff = utc_iso(now - timedelta(seconds=max(1, lease_seconds)))
            self.connection.execute("""
                UPDATE source_queue SET status='pending', claimed_at=NULL,
                  last_error='expired claim recovered'
                WHERE status='claimed' AND claimed_at < ?
            """, (lease_cutoff,))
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
        self.reconcile_segment_parents()

    def reconcile_segment_parents(self):
        """Complete segmented parents after transactional writer updates."""
        with self.connection:
            changed = True
            while changed:
                changed = False
                parents = self.connection.execute("""
                    SELECT s.* FROM source_records s JOIN source_queue q USING(source_id)
                    WHERE q.status='segmented'
                """).fetchall()
                for parent_row in parents:
                    parent = SourceEnvelope.from_record(dict(parent_row))
                    children = []
                    for row in self.connection.execute("""
                            SELECT s.*, q.status queue_status FROM source_records s
                            JOIN source_queue q USING(source_id)
                            WHERE s.parent_source_id=? AND s.kind='source_segment'
                            ORDER BY CAST(json_extract(s.metadata, '$.segment_index') AS INTEGER)
                        """, (parent.source_id,)):
                        record = dict(row)
                        status = record.pop("queue_status")
                        children.append((SourceEnvelope.from_record(record), status))
                    if not children or any(status != "completed"
                                           for _, status in children):
                        continue
                    expected_count = children[0][0].metadata.get("segment_count")
                    offsets = [(child.metadata.get("core_start"),
                                child.metadata.get("core_end"))
                               for child, _ in children]
                    valid_manifest = (
                        expected_count == len(children) and
                        all(child.metadata.get("segment_count") == expected_count
                            and child.metadata.get("parent_content_digest") ==
                            parent.content_digest for child, _ in children) and
                        offsets and offsets[0][0] == 0 and
                        offsets[-1][1] == len(parent.body) and
                        all(offsets[index][1] == offsets[index + 1][0]
                            for index in range(len(offsets) - 1)) and
                        "".join(child.body for child, _ in children) == parent.body)
                    if not valid_manifest:
                        continue
                    cursor = self.connection.execute("""
                        UPDATE source_queue SET status='completed', completed_at=?,
                          decision_id='segmented:all-decisions-complete'
                        WHERE source_id=? AND status='segmented'
                    """, (utc_iso(datetime.now(timezone.utc)), parent.source_id))
                    changed = changed or bool(cursor.rowcount)

    def release_source(self, source_id: str, error: Optional[str] = None):
        with self.connection:
            self.connection.execute(
                "UPDATE source_queue SET status='pending', claimed_at=NULL, last_error=? WHERE source_id=?",
                (error, source_id))

    def claim_specific(self, source_ids, now: datetime) -> List[SourceEnvelope]:
        """Re-claim named pending sources, e.g. the surviving half of a shrunk batch."""
        source_ids = list(source_ids)
        if not source_ids:
            return []
        now_text = utc_iso(now)
        with self.connection:
            claimed_ids = []
            for source_id in source_ids:
                cursor = self.connection.execute(
                    "UPDATE source_queue SET status='claimed', claimed_at=? "
                    "WHERE source_id=? AND status='pending'",
                    (now_text, source_id))
                if cursor.rowcount:
                    claimed_ids.append(source_id)
            if not claimed_ids:
                return []
            rows = {
                row["source_id"]: row for row in self.connection.execute(
                    f"SELECT * FROM source_records WHERE source_id IN "
                    f"({','.join('?' for _ in claimed_ids)})",
                    tuple(claimed_ids))
            }
        return [SourceEnvelope.from_record(dict(rows[source_id]))
                for source_id in claimed_ids if source_id in rows]

    def migrate_legacy_link_inventory(self) -> Dict[str, int]:
        """Fold retired html-link-inventory-v1 rows into the parent's metadata.

        These rows predate the switch to recording unfetched HTML links as
        parent metadata instead of one journal row per unused link. This never
        touches camp-link-fetcher-v1 pages, extracted pages, attachments, ICS,
        or gmail roots.
        """
        migrated = 0
        excluded_orphans = 0
        parents_touched = set()
        rows = [dict(row) for row in self.connection.execute("""
            SELECT source_id, parent_source_id, source_url, title
            FROM source_records
            WHERE kind='linked_page' AND extractor_version='html-link-inventory-v1'
        """)]
        with self.connection:
            for row in rows:
                source_id = row["source_id"]
                parent_id = row["parent_source_id"]
                url = row["source_url"] or row["title"] or ""
                parent_row = (
                    self.connection.execute(
                        "SELECT metadata FROM source_records WHERE source_id=?",
                        (parent_id,)).fetchone()
                    if parent_id else None)
                if not parent_id or parent_row is None:
                    self.connection.execute("""
                        UPDATE source_queue SET status='excluded',
                          last_error='legacy unused page link with no parent'
                        WHERE source_id=?
                    """, (source_id,))
                    excluded_orphans += 1
                    continue
                metadata = json.loads(parent_row["metadata"] or "{}")
                inventory = dict(metadata.get("source_link_inventory") or {})
                urls = list(inventory.get("unfetched_urls") or [])
                if url and url not in urls:
                    urls.append(url)
                inventory["unfetched_urls"] = urls
                inventory["unfetched_count"] = len(urls)
                metadata["source_link_inventory"] = inventory
                self.connection.execute(
                    "UPDATE source_records SET metadata=? WHERE source_id=?",
                    (json.dumps(metadata, sort_keys=True), parent_id))
                parents_touched.add(parent_id)
                self.connection.execute(
                    "DELETE FROM source_queue WHERE source_id=?", (source_id,))
                self.connection.execute(
                    "DELETE FROM source_records WHERE source_id=?", (source_id,))
                migrated += 1
        return {"migrated": migrated, "excluded_orphans": excluded_orphans,
                "parents_updated": len(parents_touched)}

    def queue_progress(self, now: datetime) -> Dict[str, Any]:
        counts = {row["status"]: row["n"] for row in self.connection.execute(
            "SELECT status, COUNT(*) n FROM source_queue GROUP BY status")}
        oldest = self.connection.execute("""
            SELECT MIN(s.observed_at) oldest FROM source_records s
            JOIN source_queue q USING(source_id)
            WHERE q.status IN ('pending', 'claimed')
        """).fetchone()["oldest"]
        pending = counts.get("pending", 0) + counts.get("segmented", 0)
        return {
            "pending": pending,
            "claimed": counts.get("claimed", 0),
            "completed": counts.get("completed", 0),
            "failed": counts.get("failed", 0),
            "unsupported": counts.get("unsupported", 0),
            "excluded": counts.get("excluded", 0),
            "superseded": counts.get("superseded", 0),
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

    def start_run(self, run_id, household_id, day, now, *,
                  allow_interrupted=False):
        with self.connection:
            existing = self.connection.execute("""
                SELECT c.run_id, r.status FROM household_day_claims c
                LEFT JOIN runs r ON r.run_id=c.run_id
                WHERE c.household_id=? AND c.day=?
            """, (household_id, day)).fetchone()
            if existing:
                resumable = {"incomplete", "failed"}
                if allow_interrupted:
                    resumable.add("running")
                if existing["status"] not in resumable:
                    return False
                self.connection.execute("""
                    UPDATE household_day_claims SET run_id=?, claimed_at=?
                    WHERE household_id=? AND day=?
                """, (run_id, utc_iso(now), household_id, day))
            else:
                self.connection.execute("""
                    INSERT INTO household_day_claims(
                      household_id, day, run_id, claimed_at) VALUES (?, ?, ?, ?)
                """, (household_id, day, run_id, utc_iso(now)))
            self.connection.execute("""
                INSERT INTO runs(run_id, household_id, day, status, started_at)
                VALUES (?, ?, ?, 'running', ?)
            """, (run_id, household_id, day, utc_iso(now)))
        return True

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

    def record_writer_attempt(self, *, attempt_id, run_id, source_ids,
                              writer_model, prompt_version, schema_version,
                              prompt, raw_response, validated_ops, rejected_ops,
                              graph_revision, created_at):
        with self.connection:
            self.connection.execute("""
                INSERT OR REPLACE INTO writer_attempts(
                  attempt_id, run_id, source_ids, writer_model, prompt_version,
                  schema_version, prompt, raw_response, validated_ops,
                  rejected_ops, graph_revision, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (attempt_id, run_id, json.dumps(list(source_ids)), writer_model,
                  prompt_version, schema_version, prompt, raw_response,
                  json.dumps(validated_ops, sort_keys=True, default=str),
                  json.dumps(rejected_ops, sort_keys=True, default=str),
                  graph_revision, utc_iso(created_at)))

    def writer_attempt_rows(self):
        return [dict(row) for row in self.connection.execute(
            "SELECT * FROM writer_attempts ORDER BY created_at, attempt_id")]
