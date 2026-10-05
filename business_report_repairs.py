"""Source-proven Business Report findings in the existing Digest repair queue.

The receipt review cache remains the evidence source. This module stores only
identifiers, summaries, and hashes in the worklist. A provisional symptom
group is not a claim that the underlying code cause has been diagnosed.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
from datetime import datetime, timezone

import db_portable


_CATEGORIES = frozenset({
    "wrong_date", "missing_date", "wrong_time", "wrong_child", "wrong_location",
    "wrong_action", "unsupported_instruction",
})
_URGENT_CATEGORIES = frozenset({
    "wrong_date", "missing_date", "wrong_time", "wrong_location", "wrong_action",
    "unsupported_instruction",
})


def _now():
    return datetime.now(timezone.utc).isoformat()


def _as_utc(value):
    parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _load_json(value, default):
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        return parsed if isinstance(parsed, type(default)) else default
    except (TypeError, ValueError):
        return default


def _rows(cursor):
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _symptom_key(category, summary):
    normalized = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", summary.casefold())).strip()
    digest = hashlib.sha256(f"{category}\0{normalized}".encode()).hexdigest()[:20]
    return f"business:{digest}"


def _finding_key(receipt_id, category, evidence):
    raw = "\0".join((
        receipt_id, category, evidence["delivered_quote_sha256"],
        evidence["source_quote_sha256"], evidence["source_id"],
    ))
    return hashlib.sha256(raw.encode()).hexdigest()


def _class_counts(conn, class_key):
    return conn.execute(
        "SELECT COUNT(*),COUNT(DISTINCT COALESCE(user_id,user_email)) "
        "FROM qa_findings WHERE class_key=?", (class_key,),
    ).fetchone()


def _proposal_hash(class_key, cause, change, finding_count, affected_count, recipient):
    payload = {
        "class_key": class_key, "cause": cause, "change": change,
        "finding_count": finding_count, "affected_count": affected_count,
        "recipient": recipient,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _source_hash(review, evidence):
    hashes = _load_json(review.get("source_hashes_json"), {})
    source_id = str(evidence.get("source_id") or "")
    mailbox = str(evidence.get("source_mailbox_user_id") or "")
    if mailbox and hashes.get(f"{mailbox}::{source_id}"):
        return hashes[f"{mailbox}::{source_id}"]
    matches = [value for key, value in hashes.items()
               if key == source_id or key.endswith(f"::{source_id}")]
    return matches[0] if len(matches) == 1 else ""


def _class_for_same_source(db, user_id, category, source_id):
    """Keep a reworded recurrence on the class for its exact source."""
    if not user_id or not source_id:
        return None
    with db._connection() as conn:
        rows = _rows(conn.execute("""SELECT f.class_key,f.evidence_json,c.merged_into
            FROM qa_findings f JOIN business_repair_classes c
            ON c.class_key=f.class_key
            WHERE f.origin='business_report' AND f.user_id=? AND f.category=?
            ORDER BY f.id DESC""", (user_id, category)))
    for row in rows:
        if _load_json(row["evidence_json"], {}).get("source_id") == source_id:
            return row["merged_into"] or row["class_key"]
    return None


def _active_class_key(conn, class_key):
    """Follow combined provisional groups to the visible repair class."""
    visited = set()
    while class_key not in visited:
        visited.add(class_key)
        row = conn.execute(
            "SELECT merged_into FROM business_repair_classes WHERE class_key=?",
            (class_key,),
        ).fetchone()
        if not row or not row[0]:
            return class_key
        class_key = row[0]
    raise ValueError("repair class combination cycle")


def ensure_schema(db):
    """Add durable Business Report metadata to the existing QA worklist."""
    with db._connection() as conn:
        pg = db_portable.is_postgres(conn)
        # Postgres already has qa_findings (Alembic 0001); this only matters
        # on SQLite, and the key column is spelled per engine.
        key = db_portable.autoincrement_pk(conn)
        conn.execute(f"""CREATE TABLE IF NOT EXISTS qa_findings (
            id {key}, run_date TEXT NOT NULL,
            user_email TEXT, bucket TEXT, severity TEXT, check_id TEXT,
            message TEXT, digest_date TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        existing = db_portable.table_columns(conn, "qa_findings")
        add_column = "ADD COLUMN IF NOT EXISTS" if pg else "ADD COLUMN"
        for name, definition in (
            ("origin", "TEXT NOT NULL DEFAULT 'digest_qa'"),
            ("finding_key", "TEXT"), ("receipt_id", "TEXT"),
            ("user_id", "TEXT"), ("category", "TEXT"),
            ("evidence_json", "TEXT"), ("class_key", "TEXT"),
            ("delivered_at", "TEXT"),
        ):
            if name not in existing:
                try:
                    conn.execute(f"ALTER TABLE qa_findings {add_column} {name} {definition}")
                except db_portable.operational_errors() as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_business_finding_key "
                     "ON qa_findings(finding_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_business_finding_class "
                     "ON qa_findings(class_key)")
        conn.execute("""CREATE TABLE IF NOT EXISTS business_repair_classes (
            class_key TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'new',
            provisional INTEGER NOT NULL DEFAULT 1,
            cause TEXT,
            proposed_fix TEXT,
            proposal_hash TEXT,
            proposal_email_id TEXT,
            approval_ref TEXT,
            approved_at TEXT,
            task_url TEXT,
            test_evidence TEXT,
            tested_at TEXT,
            merged_sha TEXT,
            merged_at TEXT,
            live_sha TEXT,
            live_at TEXT,
            verified_receipt_id TEXT,
            verified_html_sha256 TEXT,
            verified_source_id TEXT,
            verified_source_hash TEXT,
            proof_note TEXT,
            verified_at TEXT,
            correction_recommended INTEGER NOT NULL DEFAULT 0,
            correction_status TEXT NOT NULL DEFAULT 'none',
            correction_reason TEXT,
            correction_draft TEXT,
            correction_email_id TEXT,
            correction_approval_ref TEXT,
            correction_history_json TEXT NOT NULL DEFAULT '[]',
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            merged_into TEXT
        )""")


def sync_quality_reviews(db, since=None, receipt_id=None):
    """Copy persisted, validated receipt findings into the QA worklist once."""
    ensure_schema(db)
    try:
        with db._connection() as conn:
            sql = ("SELECT receipt_id,user_id,email,sent_at,source_hashes_json,"
                   "review_status,findings_json,reviewed_at "
                   "FROM business_report_quality_reviews WHERE review_status IN ('complete','partial')")
            args = []
            if since:
                sql += " AND reviewed_at >= ?"
                args.append(since)
            if receipt_id:
                sql += " AND receipt_id = ?"
                args.append(receipt_id)
            reviews = _rows(conn.execute(sql, args))
    except db_portable.db_errors() as exc:
        if db_portable.is_missing_table_error(exc):
            return {"status": "unavailable", "inserted": 0, "reason": "review cache unavailable"}
        raise
    inserted = 0
    for review in reviews:
        for finding in _load_json(review["findings_json"], []):
            if not isinstance(finding, dict):
                continue
            category = str(finding.get("category") or "").strip()
            summary = str(finding.get("summary") or "").strip()
            evidence = finding.get("evidence") or {}
            if not isinstance(evidence, dict):
                continue
            if (category not in _CATEGORIES or not summary
                    or not evidence.get("source_id")
                    or not evidence.get("delivered_quote_sha256")
                    or not evidence.get("source_quote_sha256")
                    or not _source_hash(review, evidence)):
                continue
            rid = str(review["receipt_id"])
            key = _finding_key(rid, category, evidence)
            class_key = (_class_for_same_source(
                db, review.get("user_id"), category, evidence["source_id"])
                or _symptom_key(category, summary))
            sent_at = str(review.get("sent_at") or "")
            seen_at = _as_utc(sent_at or review.get("reviewed_at") or _now()).isoformat()
            stored_evidence = {
                "source_id": evidence["source_id"],
                "source_mailbox_user_id": evidence.get("source_mailbox_user_id"),
                "source_hash": _source_hash(review, evidence),
                "delivered_quote_sha256": evidence["delivered_quote_sha256"],
                "source_quote_sha256": evidence["source_quote_sha256"],
            }
            with db._connection() as conn:
                db_portable.begin_write(conn, "business_repair_classes")
                class_key = _active_class_key(conn, class_key)
                cursor = conn.execute(
                    """INSERT INTO qa_findings
                    (run_date,user_email,bucket,severity,check_id,message,digest_date,
                     origin,finding_key,receipt_id,user_id,category,evidence_json,class_key,delivered_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(finding_key) DO NOTHING""",
                    (seen_at[:10], review.get("email"), "novel",
                     "high" if category in _URGENT_CATEGORIES else "medium",
                     "business_report", summary, seen_at[:10], "business_report",
                     key, rid, review.get("user_id"), category,
                     json.dumps(stored_evidence, sort_keys=True), class_key,
                     _as_utc(sent_at).isoformat() if sent_at else None),
                )
                if not cursor.rowcount:
                    continue
                inserted += 1
                conn.execute("""INSERT INTO business_repair_classes
                    (class_key,category,title,correction_recommended,
                     correction_status,first_seen,last_seen)
                    VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(class_key) DO NOTHING""",
                    (class_key, category, summary,
                     int(category in _URGENT_CATEGORIES),
                     "needs_review" if category in _URGENT_CATEGORIES else "none",
                     seen_at, seen_at),
                )
                current = conn.execute(
                    "SELECT status,live_at,first_seen,last_seen,correction_status,"
                    "correction_reason,correction_draft,correction_email_id,"
                    "correction_approval_ref,correction_history_json "
                    "FROM business_repair_classes "
                    "WHERE class_key=?", (class_key,),
                ).fetchone()
                (status, live_at, first_seen, last_seen, correction_status,
                 correction_reason, correction_draft, correction_email_id,
                 correction_approval_ref, correction_history_json) = current
                if category in _URGENT_CATEGORIES and correction_status not in ("none", "needs_review"):
                    history = _load_json(correction_history_json, [])
                    history.append({
                        "status": correction_status,
                        "reason": correction_reason,
                        "draft": correction_draft,
                        "email_id": correction_email_id,
                        "approval_ref": correction_approval_ref,
                        "superseded_by_finding_key": key,
                        "superseded_at": _now(),
                    })
                    conn.execute("""UPDATE business_repair_classes SET
                        correction_history_json=?,correction_status='needs_review',
                        correction_reason=NULL,correction_draft=NULL,
                        correction_email_id=NULL,correction_approval_ref=NULL
                        WHERE class_key=?""", (json.dumps(history), class_key))
                if sent_at and live_at and _as_utc(sent_at) > _as_utc(live_at) and status in (
                        "live", "awaiting_proof", "verified"):
                    conn.execute("""UPDATE business_repair_classes SET
                        status='reopened', approval_ref=NULL, approved_at=NULL,
                        proposal_email_id=NULL,
                        correction_status=CASE WHEN correction_recommended=1
                            THEN 'needs_review' ELSE correction_status END,
                        first_seen=?, last_seen=?
                        WHERE class_key=?""",
                        (min(first_seen, seen_at), max(last_seen, seen_at), class_key),
                    )
                else:
                    conn.execute("""UPDATE business_repair_classes SET
                        first_seen=?,last_seen=?,
                        correction_recommended=CASE
                            WHEN correction_recommended>=? THEN correction_recommended
                            ELSE ? END,
                        correction_status=CASE
                            WHEN ?=1 AND correction_status='none' THEN 'needs_review'
                            ELSE correction_status END
                        WHERE class_key=?""",
                        (min(first_seen, seen_at), max(last_seen, seen_at),
                         int(category in _URGENT_CATEGORIES),
                         int(category in _URGENT_CATEGORIES),
                         int(category in _URGENT_CATEGORIES), class_key),
                    )
    return {"status": "complete", "inserted": inserted, "reviewed_receipts": len(reviews)}


def list_business_repair_classes(db):
    ensure_schema(db)
    with db._connection() as conn:
        return _rows(conn.execute("""SELECT c.*,
            COUNT(f.id) AS finding_count,
            COUNT(DISTINCT COALESCE(f.user_id,f.user_email)) AS affected_count
            FROM business_repair_classes c
            LEFT JOIN qa_findings f ON f.class_key=c.class_key
            WHERE c.merged_into IS NULL
            GROUP BY c.class_key ORDER BY c.first_seen,c.class_key"""))


def _class(db, class_key):
    ensure_schema(db)
    with db._connection() as conn:
        rows = _rows(conn.execute(
            "SELECT * FROM business_repair_classes WHERE class_key=? AND merged_into IS NULL",
            (class_key,),
        ))
    if not rows:
        raise ValueError("repair class not found")
    return rows[0]


def class_findings(db, class_key):
    """Receipt-level, source-linked proof for an authorized repair builder."""
    _class(db, class_key)
    with db._connection() as conn:
        rows = _rows(conn.execute("""SELECT id,receipt_id,user_id,user_email,
            category,message,delivered_at,evidence_json,finding_key
            FROM qa_findings WHERE class_key=? AND origin='business_report'
            ORDER BY delivered_at,id""", (class_key,)))
    for row in rows:
        row["evidence"] = _load_json(row.pop("evidence_json"), {})
    return rows


def combine_classes(db, source_key, target_key):
    """Combine two provisional symptoms after a builder confirms a shared cause."""
    if source_key == target_key:
        raise ValueError("source and target must differ")
    source, target = _class(db, source_key), _class(db, target_key)
    if source["status"] not in ("new", "reopened") or target["status"] not in ("new", "reopened"):
        raise ValueError("only unapproved repair groups may be combined")
    if any(group["correction_status"] in ("draft_ready", "awaiting_approval", "approved")
           for group in (source, target)):
        raise ValueError("resolve each parent correction draft before combining groups")
    title = (target["title"] if source["category"] == target["category"]
             else "Related Digest details do not match their sources")
    with db._connection() as conn:
        conn.execute("UPDATE qa_findings SET class_key=? WHERE class_key=?",
                     (target_key, source_key))
        conn.execute("""UPDATE business_repair_classes SET
            first_seen=?,last_seen=?,title=?,correction_recommended=?,
            correction_status=CASE WHEN ?=1 AND correction_status='none'
                THEN 'needs_review' ELSE correction_status END
            WHERE class_key=?""",
            (min(source["first_seen"], target["first_seen"]),
             max(source["last_seen"], target["last_seen"]),
             title,
             max(source["correction_recommended"], target["correction_recommended"]),
             max(source["correction_recommended"], target["correction_recommended"]),
             target_key),
        )
        conn.execute("UPDATE business_repair_classes SET merged_into=?,status='grouped' "
                     "WHERE class_key=?", (target_key, source_key))
    return _class(db, target_key)


def record_correction_review(db, class_key, needed, reason, draft=None):
    """Prepare or dismiss a possible parent correction; never send it."""
    if not isinstance(needed, bool):
        raise ValueError("needed must be a boolean")
    repair = _class(db, class_key)
    if not repair["correction_recommended"]:
        raise ValueError("this class has no correction recommendation")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("a reason is required")
    if needed:
        draft = str(draft or "").strip()
        if not draft:
            raise ValueError("a customer correction draft is required")
        status = "draft_ready"
    else:
        draft = None
        status = "not_needed"
    with db._connection() as conn:
        conn.execute("""UPDATE business_repair_classes SET
            correction_status=?,correction_reason=?,correction_draft=?,
            correction_email_id=NULL,correction_approval_ref=NULL
            WHERE class_key=?""", (status, reason, draft, class_key))
    return {"class_key": class_key, "correction_status": status}


def request_correction_approval(db, class_key, sender=None):
    """Email an unsent parent correction draft to Alix for separate review."""
    repair = _class(db, class_key)
    if repair["correction_status"] == "awaiting_approval" and repair["correction_email_id"]:
        return {"status": "awaiting_approval", "email_id": repair["correction_email_id"]}
    if repair["correction_status"] != "draft_ready" or not repair["correction_draft"]:
        raise ValueError("a parent correction draft is required before email")
    recipient = (os.environ.get("NOTIFY_EMAIL") or "alixgrosbard@gmail.com").strip()
    draft = repair["correction_draft"]
    counts = next(g for g in list_business_repair_classes(db)
                  if g["class_key"] == class_key)
    households = counts["affected_count"]
    household_label = "household" if households == 1 else "households"
    text_body = (
        "Decision needed: Reply OK to approve this parent correction draft.\n\n"
        f"Mistake: {repair['title']}\n"
        f"Why a correction is needed: {repair['correction_reason']}\n"
        f"Affected so far: {households} {household_label}.\n\n"
        f"Proposed message to parents:\n{draft}\n\n"
        "Your OK approves the draft only. No parent email will be sent automatically. "
        "We will ask for a separate OK before sending anything to parents.\n"
        "Repair queue: https://dailynest.io/admin/qa/findings\n"
    )
    html_body = "<p>" + html.escape(text_body).replace("\n\n", "</p><p>").replace("\n", "<br>") + "</p>"
    proposal_hash = hashlib.sha256(
        f"{class_key}\0{recipient}\0{draft}".encode()).hexdigest()
    if sender is None:
        from email_service import send_email
        sender = send_email
    result = sender(
        to=recipient,
        subject=f"DailyNest decision needed: approve parent correction draft for {repair['title']}",
        html_body=html_body, text_body=text_body,
        idempotency_key=f"business-correction-proposal-{proposal_hash}",
    )
    email_id = (result or {}).get("id") if isinstance(result, dict) else None
    if not email_id:
        raise RuntimeError("parent correction approval email has no provider receipt")
    with db._connection() as conn:
        db_portable.begin_write(conn, "business_repair_classes")
        current = conn.execute(
            "SELECT correction_status,correction_draft FROM business_repair_classes "
            "WHERE class_key=?", (class_key,),
        ).fetchone()
        if current != ("draft_ready", draft):
            raise ValueError("parent correction scope changed during email; review it again")
        conn.execute("""UPDATE business_repair_classes SET
            correction_status='awaiting_approval',correction_email_id=?
            WHERE class_key=? AND correction_status='draft_ready'""", (email_id, class_key))
    return {"status": "awaiting_approval", "email_id": email_id}


def approve_correction_draft(db, class_key, approval_ref):
    """Record approval of a draft only; customer sending is outside this path."""
    approval_ref = str(approval_ref or "").strip()
    if not approval_ref:
        raise ValueError("approval reference is required")
    repair = _class(db, class_key)
    if repair["correction_status"] != "awaiting_approval" or not repair["correction_email_id"]:
        raise ValueError("parent correction approval email must be sent first")
    with db._connection() as conn:
        conn.execute("""UPDATE business_repair_classes SET
            correction_status='approved',correction_approval_ref=?
            WHERE class_key=?""", (approval_ref, class_key))
    return {"status": "approved", "class_key": class_key}


def propose_fix(db, class_key, cause, change, sender=None):
    """Email a concrete proposal to Alix; do not begin the repair."""
    cause, change = str(cause or "").strip(), str(change or "").strip()
    if not cause or not change:
        raise ValueError("cause and proposed change are required")
    repair = _class(db, class_key)
    if repair["status"] not in ("new", "reopened", "awaiting_approval"):
        raise ValueError("this repair is already approved or in progress")
    counts = next(g for g in list_business_repair_classes(db)
                  if g["class_key"] == class_key)
    recipient = (os.environ.get("NOTIFY_EMAIL") or "alixgrosbard@gmail.com").strip()
    proposal_hash = _proposal_hash(
        class_key, cause, change, counts["finding_count"],
        counts["affected_count"], recipient,
    )
    if repair["proposal_hash"] == proposal_hash and repair["proposal_email_id"]:
        return {"status": "awaiting_approval", "email_id": repair["proposal_email_id"]}
    correction = ("A parent correction may be needed. It will need separate approval."
                  if repair["correction_recommended"] else
                  "No immediate parent correction is recommended yet.")
    households = counts["affected_count"]
    findings = counts["finding_count"]
    text_body = (
        "Decision needed: Reply OK to approve work on this shared Digest fix.\n\n"
        f"Mistake: {repair['title']}\n"
        f"Cause: {cause}\n"
        f"Proposed shared fix: {change}\n"
        f"Affected so far: {households} {'household' if households == 1 else 'households'} "
        f"across {findings} {'finding' if findings == 1 else 'findings'}.\n\n"
        "Your OK lets work start on this fix. It does not send anything to parents. "
        "If a parent correction is needed, we will ask for your separate OK on its draft.\n"
        f"{correction}\n"
        "Repair queue: https://dailynest.io/admin/qa/findings\n"
    )
    html_body = "<p>" + html.escape(text_body).replace("\n\n", "</p><p>").replace("\n", "<br>") + "</p>"
    if sender is None:
        from email_service import send_email
        sender = send_email
    result = sender(
        to=recipient,
        subject=f"DailyNest decision needed: approve Digest fix for {repair['title']}",
        html_body=html_body, text_body=text_body,
        idempotency_key=f"business-repair-proposal-{proposal_hash}",
    )
    email_id = (result or {}).get("id") if isinstance(result, dict) else None
    if not email_id:
        raise RuntimeError("founder proposal email has no provider receipt")
    with db._connection() as conn:
        db_portable.begin_write(conn, "business_repair_classes")
        if _class_counts(conn, class_key) != (
                counts["finding_count"], counts["affected_count"]):
            raise ValueError("repair scope changed during email; send a fresh proposal")
        conn.execute("""UPDATE business_repair_classes SET
            cause=?,proposed_fix=?,proposal_hash=?,proposal_email_id=?,
            approval_ref=NULL,approved_at=NULL,status='awaiting_approval',provisional=0
            WHERE class_key=?""",
            (cause, change, proposal_hash, email_id, class_key),
        )
    return {"status": "awaiting_approval", "email_id": email_id}


def approve_fix(db, class_key, approval_ref):
    """Record Alix's explicit OK, identified by her reply or decision record."""
    approval_ref = str(approval_ref or "").strip()
    if not approval_ref:
        raise ValueError("approval reference is required")
    repair = _class(db, class_key)
    if not repair["proposal_email_id"] or repair["status"] != "awaiting_approval":
        raise ValueError("proposal email must be sent before approval")
    with db._connection() as conn:
        db_portable.begin_write(conn, "business_repair_classes")
        counts = _class_counts(conn, class_key)
        expected_hash = _proposal_hash(
            class_key, repair["cause"], repair["proposed_fix"],
            *counts, (os.environ.get("NOTIFY_EMAIL") or "alixgrosbard@gmail.com").strip(),
        )
        if expected_hash != repair["proposal_hash"]:
            raise ValueError("repair scope changed after email; send a fresh proposal")
        conn.execute("""UPDATE business_repair_classes SET
            approval_ref=?,approved_at=?,status='approved'
            WHERE class_key=? AND status='awaiting_approval'""",
            (approval_ref, _now(), class_key),
        )
    return {"status": "approved", "class_key": class_key}


def advance_repair(db, class_key, stage, evidence=None, ancestry_checker=None):
    """Record an approved repair's work, merge, and release milestones."""
    repair = _class(db, class_key)
    evidence = evidence or {}
    if stage == "building":
        if repair["status"] != "approved" or not repair["approval_ref"]:
            raise ValueError("repair must be approved before building")
        task_url = str(evidence.get("task_url") or "").strip()
        if not task_url.startswith("https://app.notion.com/p/"):
            raise ValueError("a linked Cursor task link is required")
        with db._connection() as conn:
            conn.execute("UPDATE business_repair_classes SET status='building',task_url=? "
                         "WHERE class_key=?", (task_url, class_key))
        return {"status": "building", "class_key": class_key}
    if stage == "tested":
        tests = str(evidence.get("tests") or "").strip()
        if repair["status"] != "building" or not tests:
            raise ValueError("building state and test evidence are required")
        with db._connection() as conn:
            conn.execute("""UPDATE business_repair_classes SET
                status='tested',test_evidence=?,tested_at=? WHERE class_key=?""",
                (tests, _now(), class_key),
            )
        return {"status": "tested", "class_key": class_key}
    if stage in ("merged", "live"):
        sha = str(evidence.get("sha") or "").lower().strip()
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("exact 40-character commit SHA is required")
        if stage == "merged":
            if repair["status"] != "tested":
                raise ValueError("repair must be tested before merge")
            with db._connection() as conn:
                conn.execute("""UPDATE business_repair_classes SET
                    status='merged',merged_sha=?,merged_at=? WHERE class_key=?""",
                    (sha, _now(), class_key),
                )
            return {"status": "merged", "class_key": class_key}
        if repair["status"] != "merged":
            raise ValueError("repair must be merged before live")
        if (os.environ.get("RENDER_GIT_COMMIT") or "").lower().strip() != sha:
            raise ValueError("live commit does not match this running release")
        if sha != repair["merged_sha"]:
            if ancestry_checker is None:
                from board_sweep import is_ancestor_anywhere
                ancestry_checker = is_ancestor_anywhere
            if ancestry_checker(repair["merged_sha"], sha) is not True:
                raise ValueError("live commit must contain the merged repair commit")
        with db._connection() as conn:
            conn.execute("""UPDATE business_repair_classes SET
                status='awaiting_proof',live_sha=?,live_at=? WHERE class_key=?""",
                (sha, _now(), class_key),
            )
        return {"status": "awaiting_proof", "class_key": class_key}
    raise ValueError("unsupported repair stage")


def verify_repair(db, class_key, receipt_id, source_id, delivered_quote,
                  source_quote, common_fact, proof_note, fetch_email=None,
                  source_loader=None):
    """Close only after a later natural delivery and an exact source comparison."""
    repair = _class(db, class_key)
    if repair["status"] != "awaiting_proof" or not repair["live_at"]:
        raise ValueError("repair is not live and awaiting proof")
    receipt_id, source_id = str(receipt_id or "").strip(), str(source_id or "").strip()
    delivered_quote = str(delivered_quote or "").strip()
    source_quote = str(source_quote or "").strip()
    common_fact = str(common_fact or "").strip()
    proof_note = str(proof_note or "").strip()
    if not all((receipt_id, source_id, delivered_quote, source_quote, common_fact, proof_note)):
        raise ValueError("exact delivery, source, fact, and comparison note are required")
    with db._connection() as conn:
        review_rows = _rows(conn.execute(
            "SELECT * FROM business_report_quality_reviews WHERE receipt_id=?",
            (receipt_id,),
        ))
        originals = _rows(conn.execute(
            "SELECT user_id,evidence_json FROM qa_findings "
            "WHERE class_key=? AND origin='business_report'", (class_key,),
        ))
        recurrence = conn.execute(
            "SELECT 1 FROM qa_findings WHERE class_key=? AND receipt_id=? LIMIT 1",
            (class_key, receipt_id),
        ).fetchone()
        same_receipt_findings = _rows(conn.execute(
            "SELECT evidence_json FROM qa_findings "
            "WHERE receipt_id=? AND origin='business_report'", (receipt_id,),
        ))
    if not review_rows:
        raise ValueError("later delivered review is missing")
    review = review_rows[0]
    if not review.get("sent_at") or _as_utc(review["sent_at"]) <= _as_utc(repair["live_at"]):
        raise ValueError("proof must be a later delivered Digest")
    if review["review_status"] not in ("complete", "partial") or recurrence:
        raise ValueError("later review has not cleared this repair class")
    if any(_load_json(row["evidence_json"], {}).get("source_id") == source_id
           for row in same_receipt_findings):
        raise ValueError("the later Digest's source still has a finding")
    if not any(row["user_id"] == review["user_id"]
               and _load_json(row["evidence_json"], {}).get("source_id") == source_id
               for row in originals):
        raise ValueError("source is not an affected household's original evidence")
    import business_report_quality as quality

    provider = quality._fetch_receipt(fetch_email, receipt_id, time.monotonic() + 30)
    facts, recipients, event = quality._provider_facts(provider)
    html_body = quality._provider_html(provider)
    if (facts.get("id") != receipt_id or
            quality._normal_email(review.get("email")) not in
            {quality._normal_email(address) for address in recipients} or
            event not in {"delivered", "opened", "clicked", "email.delivered",
                          "email.opened", "email.clicked"} or
            not html_body or quality._sha256(html_body) != review["html_sha256"]):
        raise ValueError("exact delivered HTML could not be confirmed")
    if delivered_quote not in quality._visible_text(html_body):
        raise ValueError("corrected quote is absent from delivered HTML")
    links, _ = quality._source_links(html_body, str(review["user_id"]))
    if source_loader is None:
        source_loader = quality._load_sources
    sources, _ = source_loader(db, str(review["user_id"]), links, review["sent_at"])
    matches = [source for source in sources.values()
               if source.get("source_id") == source_id]
    if len(matches) != 1:
        raise ValueError("exact authorized source could not be confirmed")
    source = matches[0]
    expected_hash = _source_hash(review, {
        "source_id": source_id,
        "source_mailbox_user_id": source.get("mailbox_user_id"),
    })
    if not expected_hash or source.get("hash") != expected_hash:
        raise ValueError("source evidence hash does not match the review")
    if source_quote not in str(source.get("quote_text") or ""):
        raise ValueError("source quote is absent from the authorized source")
    if common_fact not in delivered_quote or common_fact not in source_quote:
        raise ValueError("delivered and source quotes do not share the checked fact")
    with db._connection() as conn:
        db_portable.begin_write(conn, "business_repair_classes")
        current = conn.execute(
            "SELECT status,live_at,live_sha FROM business_repair_classes WHERE class_key=?",
            (class_key,),
        ).fetchone()
        if current != ("awaiting_proof", repair["live_at"], repair["live_sha"]):
            raise ValueError("repair reopened or release changed during proof check")
        if conn.execute(
                "SELECT 1 FROM qa_findings WHERE class_key=? AND receipt_id=? LIMIT 1",
                (class_key, receipt_id),
        ).fetchone():
            raise ValueError("later review has not cleared this repair class")
        receipt_findings = _rows(conn.execute(
            "SELECT evidence_json FROM qa_findings WHERE receipt_id=? "
            "AND origin='business_report'", (receipt_id,),
        ))
        if any(_load_json(row["evidence_json"], {}).get("source_id") == source_id
               for row in receipt_findings):
            raise ValueError("the later Digest's source still has a finding")
        later_findings = conn.execute(
            "SELECT 1 FROM qa_findings WHERE class_key=? AND origin='business_report' "
            "AND delivered_at>? LIMIT 1",
            (class_key, repair["live_at"]),
        ).fetchone()
        if later_findings:
            raise ValueError("repair reopened during proof check")
        conn.execute("""UPDATE business_repair_classes SET
            status='verified',verified_receipt_id=?,verified_html_sha256=?,
            verified_source_id=?,verified_source_hash=?,proof_note=?,verified_at=?
            WHERE class_key=? AND status='awaiting_proof' AND live_at=? AND live_sha=?""",
            (receipt_id, review["html_sha256"], source_id, expected_hash,
             proof_note, _now(), class_key, repair["live_at"], repair["live_sha"]),
        )
    return {"status": "verified", "class_key": class_key,
            "receipt_id": receipt_id}


def repair_snapshot(db, quality=None):
    """Read the four founder-facing repair counts without changing state."""
    try:
        with db._connection() as conn:
            if not db_portable.table_exists(conn, "business_repair_classes"):
                return {"status": "unavailable"}
            rows = _rows(conn.execute(
                "SELECT class_key,status,correction_status FROM business_repair_classes "
                "WHERE merged_into IS NULL"
            ))
            required = set()
            for finding in (quality or {}).get("findings") or []:
                if not isinstance(finding, dict):
                    continue
                evidence = finding.get("evidence") or {}
                if all(evidence.get(name) for name in (
                        "delivered_quote_sha256", "source_quote_sha256", "source_id")):
                    required.add(_finding_key(
                        str(finding.get("receipt_id") or ""),
                        str(finding.get("category") or ""), evidence,
                    ))
            if required:
                marks = ",".join("?" for _ in required)
                found = {row[0] for row in conn.execute(
                    f"SELECT finding_key FROM qa_findings WHERE finding_key IN ({marks})",
                    tuple(required),
                )}
                if found != required:
                    status = "partial"
                else:
                    status = "complete"
            else:
                status = "complete"
    except Exception:
        return {"status": "unavailable"}
    statuses = [row["status"] for row in rows]
    return {
        "status": status,
        "needs_ok": statuses.count("awaiting_approval"),
        "new": statuses.count("new"),
        "active": sum(item in ("approved", "building", "tested", "merged",
                               "live", "awaiting_proof") for item in statuses),
        "repeated": statuses.count("reopened"),
        "proven": statuses.count("verified"),
        "correction_pending": sum(row["correction_status"] in (
            "needs_review", "draft_ready", "awaiting_approval") for row in rows),
        "correction_approval_pending": sum(
            row["correction_status"] == "awaiting_approval" for row in rows),
    }
