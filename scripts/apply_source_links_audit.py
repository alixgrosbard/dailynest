#!/usr/bin/env python3
"""Apply a completed dry-run source audit without Gmail reads or sends.

Requires separate private --audit-dir and --report-dir. Default is preview;
--execute requires --review-decisions and performs bounded CAS repairs only
for individually confirmed mismatches during the existing quiet window.
Reuse the output directory to resume the same mode/plan. Use a different
output directory to execute after preview. The original audit is never edited.

The private review JSON (mode 0600, outside this repository) has schema=1,
original_bytes_sha256 bound to the audit cursor.json bytes, and decisions with
exact user_id, kind, row_id, disposition, and a nonblank reason. Dispositions
are confirmed_mismatch, keep, or unresolved. Missing rows remain unreviewed
and cannot be written. Resuming requires the identical review file bytes.
"""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source_link_audit_apply import apply_page


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', default=os.environ.get('DATABASE_PATH', '/var/data/dailynest.db'))
    parser.add_argument('--audit-dir', required=True)
    parser.add_argument('--report-dir', required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--review-decisions', help='Private JSON review manifest bound to the original audit')
    parser.add_argument('--max-rows', type=int, default=100)
    parser.add_argument('--max-seconds', type=float, default=60)
    args = parser.parse_args(argv)
    try:
        report = apply_page(args.database, args.audit_dir, args.report_dir,
                            execute=args.execute, max_rows=args.max_rows, max_seconds=args.max_seconds,
                            review_decisions=args.review_decisions)
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__, 'report_written': False}), file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
