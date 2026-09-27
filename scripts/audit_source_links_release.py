#!/usr/bin/env python3
"""Audit stored See email links without sends or web-worker side effects.

Example (use a private directory outside the checkout):
  python scripts/audit_source_links_release.py --report-dir /var/data/link-audit-sep09

The same directory resumes bounded read-only pages. --execute is rejected.
Mutations require the separate apply_source_links_audit.py adapter and its
private, individually reviewed decisions file. A new directory starts fresh coverage,
including sources that were unreadable or rows added since a previous snapshot.
Each Gmail request has a timeout; an in-flight request may exceed max-seconds.
The reports distinguish traversal completion from source support. No emails,
reconnect notices, subscriptions, background jobs, or flags are sent/changed.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source_link_release_audit import run_page


def message_text(message):
    """Same light text evidence as the existing admin content repair reader."""
    payload = message.get('payload') or {}
    headers = {str(h.get('name') or '').lower(): h.get('value') or ''
               for h in payload.get('headers') or []}
    chunks = []
    def walk(part):
        data = (part.get('body') or {}).get('data') or ''
        if str(part.get('mimeType') or '').lower().startswith('text/') and data:
            try:
                chunks.append(base64.urlsafe_b64decode(data + '=' * (-len(data) % 4)).decode('utf-8', 'replace'))
            except (ValueError, TypeError):
                pass
        for child in part.get('parts') or []:
            walk(child)
    walk(payload)
    text = '\n'.join(chunks) or message.get('snippet') or ''
    return headers.get('subject', ''), re.sub(r'<[^>]+>', ' ', text), headers.get('from', '')


def gmail_reader_factory(database_path):
    """Read/refresh credentials in memory only, avoiding notify/delete hooks."""
    def for_user(uid):
        from token_manager import decrypt_token
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from google_auth_httplib2 import AuthorizedHttp
        from googleapiclient.discovery import build
        import httplib2
        if not os.environ.get('ENCRYPTION_KEY'):
            return None
        with sqlite3.connect(Path(database_path).resolve().as_uri() + '?mode=ro', uri=True) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute('SELECT * FROM user_tokens WHERE user_id=?', (uid,)).fetchone()
        if not row:
            return None
        row = dict(row)
        expiry = datetime.fromisoformat(row['token_expiry']) if row.get('token_expiry') else None
        creds = Credentials(
            token=decrypt_token(row.get('access_token')),
            refresh_token=decrypt_token(row.get('refresh_token')),
            token_uri='https://oauth2.googleapis.com/token',
            client_id=os.environ.get('GOOGLE_CLIENT_ID'),
            client_secret=os.environ.get('GOOGLE_CLIENT_SECRET'), scopes=None, expiry=expiry)
        if creds.expired or (expiry is None and creds.refresh_token):
            request = Request()
            def bounded_request(*args, **kwargs):
                kwargs['timeout'] = 20
                return request(*args, **kwargs)
            creds.refresh(bounded_request)
        service = build('gmail', 'v1', http=AuthorizedHttp(creds, http=httplib2.Http(timeout=20)),
                        cache_discovery=False)
        def read(gid):
            message = service.users().messages().get(userId='me', id=gid, format='full').execute(num_retries=0)
            return message_text(message)
        return read
    return for_user


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', default=os.environ.get('DATABASE_PATH', '/var/data/dailynest.db'))
    parser.add_argument('--report-dir', required=True, help='Private directory outside the checkout; reuse to resume')
    parser.add_argument('--max-sources', type=int, default=100)
    parser.add_argument('--max-seconds', type=float, default=60)
    parser.add_argument('--execute', action='store_true', help='Disabled; use the reviewed apply adapter')
    args = parser.parse_args(argv)
    if args.execute:
        print('Execute mode is disabled; use the reviewed source-link apply adapter.', file=sys.stderr)
        return 2
    try:
        report = run_page(args.database, args.report_dir, gmail_reader_factory(args.database),
                          max_sources=args.max_sources, max_seconds=args.max_seconds, execute=args.execute)
    except Exception as exc:
        # Exception messages from providers can expose credentials or content.
        print(json.dumps({'error': type(exc).__name__, 'report_written': False}), file=sys.stderr)
        return 1
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
