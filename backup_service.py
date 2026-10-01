"""Off-site encrypted database backup (DARK behind BACKUP_ENABLED).

Prod DB is SQLite on the web service's Render persistent disk
(DATABASE_PATH, e.g. /var/data/dailynest.db). Cron services have no disk
access, so this MUST run inside the web service — it's wired into the
in-process APScheduler in web_server.py:_start_scheduler, dispatched through
the _threaded(...) wrapper so a hung upload can't wedge the scheduler slot.

Pipeline (run_backup):
  (a) consistent snapshot via sqlite3's online backup API (conn.backup) into
      a temp file on the same disk dir — never a raw copy of the live file;
  (b) gzip;
  (c) encrypt with Fernet using BACKUP_ENCRYPTION_KEY;
  (d) upload to Cloudflare R2 (S3-compatible) via boto3;
  (e) verify the uploaded object exists and size > 0;
  (f) retention: delete objects older than RETENTION_DAYS by key date;
  (g) always clean up temp files (finally);
  (h) return a summary dict.

Everything is env-gated and read at call time (house idiom) so a Render
env flip needs no redeploy. Restore is documented in docs/RESTORE_DRILL.md;
this module never restores.
"""

import os
import gzip
import json
import time
import sqlite3
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Object key layout: dailynest/dailynest-YYYY-MM-DD.db.gz.enc
KEY_PREFIX = 'dailynest/'
KEY_TEMPLATE = KEY_PREFIX + 'dailynest-{date}.db.gz.enc'
RETENTION_DAYS = 30


def backup_enabled() -> bool:
    """True when BACKUP_ENABLED is truthy. Read at call time so a Render
    env-var flip takes effect on the next scheduled run — no redeploy."""
    return (os.environ.get('BACKUP_ENABLED', '') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _db_path() -> str:
    """Same resolution order Database() uses (DATABASE_PATH, then the
    packaged data/ dir), so a backup always targets the live prod DB."""
    return os.environ.get(
        'DATABASE_PATH',
        str(Path(__file__).parent / 'data' / 'dailynest.db'))


def _r2_config() -> dict:
    """Collect the R2 (S3-compatible) connection env. Missing values come
    back empty so callers can report exactly what's unset without raising."""
    return {
        'endpoint_url': (os.environ.get('R2_ENDPOINT_URL') or '').strip(),
        'bucket': (os.environ.get('R2_BUCKET') or '').strip(),
        'access_key_id': (os.environ.get('R2_ACCESS_KEY_ID') or '').strip(),
        'secret_access_key': (
            os.environ.get('R2_SECRET_ACCESS_KEY') or '').strip(),
    }


def missing_config() -> list:
    """Return the names of any required env vars that are unset/blank. Empty
    list == fully configured. Used by the dry-run admin path and run_backup's
    preflight."""
    missing = []
    cfg = _r2_config()
    if not (os.environ.get('BACKUP_ENCRYPTION_KEY') or '').strip():
        missing.append('BACKUP_ENCRYPTION_KEY')
    if not cfg['endpoint_url']:
        missing.append('R2_ENDPOINT_URL')
    if not cfg['bucket']:
        missing.append('R2_BUCKET')
    if not cfg['access_key_id']:
        missing.append('R2_ACCESS_KEY_ID')
    if not cfg['secret_access_key']:
        missing.append('R2_SECRET_ACCESS_KEY')
    return missing


def _s3_client():
    """Build a boto3 S3 client pointed at R2. Imports boto3 lazily so the
    module (and the test suite) load without the dependency present."""
    import boto3
    from botocore.config import Config as _BotoConfig
    cfg = _r2_config()
    return boto3.client(
        's3',
        endpoint_url=cfg['endpoint_url'],
        aws_access_key_id=cfg['access_key_id'],
        aws_secret_access_key=cfg['secret_access_key'],
        config=_BotoConfig(signature_version='s3v4',
                           retries={'max_attempts': 3, 'mode': 'standard'}),
    )


def _snapshot(src_path: str, dst_path: str) -> None:
    """Consistent point-in-time snapshot via SQLite's online backup API.
    Never copies the live file (that races WAL writes and can corrupt)."""
    src = sqlite3.connect(src_path, timeout=30)
    try:
        dst = sqlite3.connect(dst_path, timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def _gzip_file(src_path: str, dst_path: str) -> None:
    with open(src_path, 'rb') as fin, gzip.open(dst_path, 'wb') as fout:
        while True:
            chunk = fin.read(1024 * 1024)
            if not chunk:
                break
            fout.write(chunk)


def _encrypt_file(src_path: str, dst_path: str, key: str) -> None:
    """Fernet-encrypt the whole gzip blob. DB backups are small enough to
    hold in memory for a single-shot encrypt; keeps the format trivially
    decryptable in the restore drill (one Fernet.decrypt call)."""
    from cryptography.fernet import Fernet
    f = Fernet(key.encode() if isinstance(key, str) else key)
    with open(src_path, 'rb') as fin:
        data = fin.read()
    token = f.encrypt(data)
    with open(dst_path, 'wb') as fout:
        fout.write(token)


def _key_date(key: str):
    """Parse the UTC date out of a backup object key, or None if it doesn't
    match our naming (so unrelated objects are never touched by retention)."""
    name = key[len(KEY_PREFIX):] if key.startswith(KEY_PREFIX) else key
    if not (name.startswith('dailynest-') and name.endswith('.db.gz.enc')):
        return None
    stamp = name[len('dailynest-'):-len('.db.gz.enc')]
    try:
        return datetime.strptime(stamp, '%Y-%m-%d').date()
    except ValueError:
        return None


def _retention_victims(keys, today, retention_days=RETENTION_DAYS):
    """Given all bucket keys, return the ones older than retention_days by
    their encoded date. Pure function — unit-tested without any network."""
    cutoff = today - timedelta(days=retention_days)
    victims = []
    for k in keys:
        d = _key_date(k)
        if d is not None and d < cutoff:
            victims.append(k)
    return victims


def _apply_retention(client, bucket, today) -> list:
    """List the backup prefix, delete objects older than RETENTION_DAYS.
    Fail-soft: retention problems never fail the backup itself."""
    keys = []
    try:
        paginator = client.get_paginator('list_objects_v2')
        for page in paginator.paginate(Bucket=bucket, Prefix=KEY_PREFIX):
            for obj in page.get('Contents', []) or []:
                keys.append(obj['Key'])
    except Exception as e:                              # noqa: BLE001
        print(f"[backup] retention list failed (non-fatal): {e}")
        return []
    victims = _retention_victims(keys, today)
    deleted = []
    for k in victims:
        try:
            client.delete_object(Bucket=bucket, Key=k)
            deleted.append(k)
        except Exception as e:                          # noqa: BLE001
            print(f"[backup] retention delete failed for {k} (non-fatal): {e}")
    return deleted


def run_backup() -> dict:
    """Execute one full backup cycle. Returns a summary dict:
      {ok, key, bytes, duration_s, deleted_old, error}
    Never raises — any failure is captured in the returned dict (ok=False,
    error=...) so the scheduler wrapper and admin endpoint stay simple."""
    started = time.time()
    now = datetime.now(timezone.utc)
    key = KEY_TEMPLATE.format(date=now.strftime('%Y-%m-%d'))
    summary = {'ok': False, 'key': key, 'bytes': 0, 'duration_s': 0.0,
               'deleted_old': [], 'error': None}

    # With the Postgres backend the SQLite file is a stale copy of the
    # pre-cutover data, so it is never what gets backed up. Postgres is
    # exported into a SQLite file with the app's own schema instead
    # (pg_export.py): same object name, same encryption, same restore drill.
    import db_backend
    from_postgres = db_backend.is_postgres()
    summary['source'] = 'postgres' if from_postgres else 'sqlite'

    missing = missing_config()
    if missing:
        summary['error'] = 'missing config: ' + ', '.join(missing)
        summary['duration_s'] = round(time.time() - started, 3)
        return summary

    src_path = None
    if from_postgres:
        # No disk once Postgres is live: work in the temp directory.
        work_dir = tempfile.gettempdir()
    else:
        src_path = _db_path()
        if not os.path.exists(src_path):
            summary['error'] = f'db not found at {src_path}'
            summary['duration_s'] = round(time.time() - started, 3)
            return summary
        # Temp files live in the same disk dir as the DB so the snapshot
        # never crosses a filesystem boundary and always has room next to
        # the source.
        work_dir = os.path.dirname(os.path.abspath(src_path)) or '.'
    snap_path = gz_path = enc_path = None
    try:
        fd, snap_path = tempfile.mkstemp(suffix='.db', dir=work_dir,
                                         prefix='.backup-snap-')
        os.close(fd)
        fd, gz_path = tempfile.mkstemp(suffix='.db.gz', dir=work_dir,
                                       prefix='.backup-gz-')
        os.close(fd)
        fd, enc_path = tempfile.mkstemp(suffix='.db.gz.enc', dir=work_dir,
                                        prefix='.backup-enc-')
        os.close(fd)

        if from_postgres:
            import pg_export
            os.remove(snap_path)  # the export refuses to write over a file
            exported = pg_export.export_to_sqlite(snap_path)
            summary['tables'] = exported['tables']
            summary['rows'] = exported['rows']
        else:
            _snapshot(src_path, snap_path)
        _gzip_file(snap_path, gz_path)
        _encrypt_file(gz_path, enc_path,
                      os.environ['BACKUP_ENCRYPTION_KEY'].strip())

        cfg = _r2_config()
        client = _s3_client()
        with open(enc_path, 'rb') as fin:
            client.put_object(Bucket=cfg['bucket'], Key=key, Body=fin.read())

        # Verify: HEAD the object we just wrote and confirm a non-zero size.
        head = client.head_object(Bucket=cfg['bucket'], Key=key)
        size = int(head.get('ContentLength', 0) or 0)
        if size <= 0:
            summary['error'] = 'verify failed: uploaded object is empty'
            summary['duration_s'] = round(time.time() - started, 3)
            return summary
        summary['bytes'] = size

        summary['deleted_old'] = _apply_retention(client, cfg['bucket'],
                                                   now.date())
        summary['ok'] = True
    except Exception as e:                              # noqa: BLE001
        summary['error'] = f'{type(e).__name__}: {e}'
    finally:
        for p in (snap_path, gz_path, enc_path):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError as e:
                    print(f"[backup] temp cleanup failed for {p}: {e}")
        summary['duration_s'] = round(time.time() - started, 3)
    return summary


def record_backup_event(db, summary: dict) -> None:
    """Append one db_backup row to digest_quality_events so the morning
    report can read backup health without a new table. severity 'info' on
    success, 'error' on failure; detail is the JSON summary. Fail-soft."""
    try:
        detail = json.dumps(summary, default=str)
    except Exception:                                   # noqa: BLE001
        detail = str(summary)
    severity = 'info' if summary.get('ok') else 'error'
    try:
        db.log_quality_event(kind='db_backup', detail=detail,
                             severity=severity)
    except Exception as e:                              # noqa: BLE001 — fail-soft
        print(f"[backup] event log skipped (non-fatal): {e}")


def latest_backup_event(db):
    """Return the most recent db_backup event as a dict
    {created_at, severity, summary} or None. Reads digest_quality_events
    directly. Fail-open: any error returns None."""
    try:
        # 2026-09-11: was a raw SELECT against a raw SQLite handle; now a
        # real method on both backends.
        row = db.get_latest_quality_event_by_kind('db_backup')
    except Exception as e:                              # noqa: BLE001 — fail-open
        print(f"[backup] latest-event read failed (fail-open): {e}")
        return None
    if not row:
        return None
    created_at, severity, detail = row
    try:
        parsed = json.loads(detail) if detail else {}
    except (ValueError, TypeError):
        parsed = {}
    return {'created_at': created_at, 'severity': severity,
            'summary': parsed}


def recent_backup_events(db, limit: int = 10):
    """Return the last `limit` db_backup events (newest first) as dicts for
    the /admin/backup/status endpoint. Fail-open: any error returns []."""
    limit = max(1, min(int(limit or 10), 100))
    out = []
    try:
        # 2026-09-11: was a raw SELECT against a raw SQLite handle; now a
        # real method on both backends.
        rows = db.get_recent_quality_events_by_kind('db_backup', limit)
    except Exception as e:                              # noqa: BLE001 — fail-open
        print(f"[backup] recent-events read failed (fail-open): {e}")
        return []
    for created_at, severity, detail in rows:
        try:
            parsed = json.loads(detail) if detail else {}
        except (ValueError, TypeError):
            parsed = {}
        out.append({'created_at': created_at, 'severity': severity,
                    'summary': parsed})
    return out


def run_restore_drill(key: str = None) -> dict:
    """Prove a backup is actually restorable (principal standard: an untested
    backup is a lottery ticket). Downloads the named object (default: today's
    key, falling back to the newest object under the prefix), decrypts with
    BACKUP_ENCRYPTION_KEY, gunzips, opens the result with sqlite, and runs
    PRAGMA integrity_check plus a users row count. Everything happens in temp
    files that are always deleted; the live DB at DATABASE_PATH is never
    opened, never locked, never touched. Never raises.

    Returns {ok, key, restored_bytes, integrity, users_count, duration_s,
    error}."""
    import gzip as _gzip
    import sqlite3 as _sq
    from cryptography.fernet import Fernet as _Fernet

    started = time.time()
    out = {'ok': False, 'key': key, 'restored_bytes': 0, 'integrity': None,
           'users_count': None, 'duration_s': 0.0, 'error': None}
    try:
        missing = missing_config()
        if missing:
            out['error'] = 'missing config: ' + ', '.join(missing)
            return out
        cfg = _r2_config()
        client = _s3_client()
        if not key:
            today_key = KEY_TEMPLATE.format(
                date=datetime.now(timezone.utc).strftime('%Y-%m-%d'))
            try:
                client.head_object(Bucket=cfg['bucket'], Key=today_key)
                key = today_key
            except Exception:
                listed = client.list_objects_v2(
                    Bucket=cfg['bucket'], Prefix=KEY_PREFIX)
                objs = sorted(listed.get('Contents') or [],
                              key=lambda o: o.get('Key', ''))
                if not objs:
                    out['error'] = 'no backup objects found under prefix'
                    return out
                key = objs[-1]['Key']
        out['key'] = key

        obj = client.get_object(Bucket=cfg['bucket'], Key=key)
        enc_bytes = obj['Body'].read()
        plain_gz = _Fernet(
            os.environ['BACKUP_ENCRYPTION_KEY'].strip().encode()
        ).decrypt(enc_bytes)
        db_bytes = _gzip.decompress(plain_gz)
        out['restored_bytes'] = len(db_bytes)

        fd, tmp_path = tempfile.mkstemp(suffix='.restored.db')
        os.close(fd)
        try:
            with open(tmp_path, 'wb') as f:
                f.write(db_bytes)
            conn = _sq.connect(f'file:{tmp_path}?mode=ro', uri=True,
                               timeout=10)
            try:
                out['integrity'] = conn.execute(
                    'PRAGMA integrity_check').fetchone()[0]
                out['users_count'] = int(conn.execute(
                    'SELECT COUNT(*) FROM users').fetchone()[0])
            finally:
                conn.close()
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

        out['ok'] = (out['integrity'] == 'ok'
                     and (out['users_count'] or 0) > 0)
        if not out['ok'] and not out['error']:
            out['error'] = (f"integrity={out['integrity']!r} "
                            f"users={out['users_count']}")
    except Exception as e:                              # noqa: BLE001
        out['error'] = f'{type(e).__name__}: {e}'
    finally:
        out['duration_s'] = round(time.time() - started, 3)
    return out
