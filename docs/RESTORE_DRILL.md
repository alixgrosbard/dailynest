# DailyNest DB Restore Drill

This is the exact recipe for recovering the production database from an
off-site backup. The backup system (`backup_service.py`) writes one encrypted,
gzipped SQLite snapshot per day to Cloudflare R2. This doc is the other half:
how to get one of those files back into a working database.

Read the whole thing once before you need it. Restoring is a hands-on Render
shell operation — nothing here runs automatically.

## What a backup file is

Each daily object in the R2 bucket is named:

```
dailynest/dailynest-YYYY-MM-DD.db.gz.enc
```

and is the live SQLite DB, in this order:

1. a consistent snapshot (taken with SQLite's online backup API, never a raw
   file copy),
2. gzipped,
3. Fernet-encrypted with the `BACKUP_ENCRYPTION_KEY`.

So restoring is: download → decrypt → gunzip → verify → swap into place.

## What you need

- The R2 credentials (`R2_ENDPOINT_URL`, `R2_BUCKET`, `R2_ACCESS_KEY_ID`,
  `R2_SECRET_ACCESS_KEY`) — same values set on the web service in Render.
- The `BACKUP_ENCRYPTION_KEY` — the Fernet key the backups were encrypted with.
  Without this key the backups are unrecoverable. Keep a copy in the password
  manager, not only in Render.
- A shell on the Render web service (Render dashboard → the `dailynest`
  service → "Shell" tab). This is where `/var/data/dailynest.db` lives.

## Step 0 — Find the backup you want

List what's in the bucket. From any machine with the R2 creds and the AWS CLI
(or from the Render shell if the CLI is available):

```
aws s3 ls s3://$R2_BUCKET/dailynest/ \
  --endpoint-url $R2_ENDPOINT_URL
```

Pick the date you want to restore (usually the most recent). You can also check
the last few backup runs and their health from the admin endpoint:

```
https://dailynest.io/admin/backup/status?key=$ADMIN_KEY
```

## Step 1 — Download the encrypted backup

On the Render shell (or any box with the R2 creds), into a scratch dir:

```
cd /tmp
aws s3 cp \
  s3://$R2_BUCKET/dailynest/dailynest-2026-07-15.db.gz.enc \
  ./restore.db.gz.enc \
  --endpoint-url $R2_ENDPOINT_URL
```

(Replace the date with the one you picked.)

## Step 2 — Decrypt

Decryption is a single Fernet call. Run this Python one-liner (Python 3 with
the `cryptography` package is already installed on the web service):

```
python3 - <<'PY'
from cryptography.fernet import Fernet
import os
key = os.environ["BACKUP_ENCRYPTION_KEY"].strip().encode()
with open("restore.db.gz.enc", "rb") as f:
    token = f.read()
with open("restore.db.gz", "wb") as f:
    f.write(Fernet(key).decrypt(token))
print("decrypted -> restore.db.gz")
PY
```

If this raises `InvalidToken`, the `BACKUP_ENCRYPTION_KEY` in the environment
does not match the one the file was encrypted with. Stop and find the right
key — there is no other way to read the file.

## Step 3 — Gunzip

```
gunzip -k restore.db.gz     # -k keeps the .gz around; produces restore.db
```

You now have `restore.db`, a plain SQLite file.

## Step 4 — Verify BEFORE you swap anything

Never overwrite the live DB with a file you haven't checked. Confirm integrity
and that the data is actually there:

```
python3 - <<'PY'
import sqlite3
conn = sqlite3.connect("restore.db")
print("integrity_check:", conn.execute("PRAGMA integrity_check").fetchone()[0])
for t in ("users", "pending_events"):
    n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"{t}: {n} rows")
conn.close()
PY
```

You want:

- `integrity_check: ok`
- `users` row count in the right ballpark (roughly your customer count — if it
  says 0 or 3 when you have dozens of customers, something is wrong, stop).
- `pending_events` a plausible non-trivial number.

If integrity check fails or the counts look wrong, do NOT proceed. Try the
previous day's backup instead.

## Step 5 — Swap into place

Only after Step 4 passes. The live DB is at `/var/data/dailynest.db`
(the value of `DATABASE_PATH`).

Keep the current file rather than deleting it — if the restore turns out wrong
you want to be able to go back:

```
cp /var/data/dailynest.db /var/data/dailynest.db.pre-restore-$(date +%s)
cp /tmp/restore.db /var/data/dailynest.db
```

Then restart the web service from the Render dashboard (Manual Deploy →
"Restart service") so the app reopens the fresh file with a clean connection
pool. APScheduler will re-initialize on boot.

## Step 6 — Confirm the app is healthy

```
https://dailynest.io/health
https://dailynest.io/admin/health?key=$ADMIN_KEY
```

Then spot-check the dashboard for a known customer.

## Notes

- **Retention:** backups older than 30 days are deleted automatically. If you
  need a point further back than 30 days, you don't have it — the window is 30
  days by design.
- **The encryption key is the single point of failure.** If it is ever lost,
  every backup becomes unreadable. It lives in the founder's password manager
  in addition to Render. Do not rotate it without keeping the old key long
  enough to still read old backups.
- **Cleanup:** remove `/tmp/restore.*` when you're done so the decrypted DB
  doesn't linger on disk.
