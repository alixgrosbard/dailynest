#!/usr/bin/env python3
"""Private, default-read-only preview; execution requires exact approved inputs.

Never run alongside manual admin/QA access-email sends. Existing automatic
renewal/recovery writers share the account reservation. Nothing schedules help.
"""
import argparse
import hashlib
import inspect
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


class ReadOnlyDatabase:
    """Bind existing backend read methods without constructing/migrating a DB."""
    def __init__(self,path=None):
        import db_portable
        self.path=path or os.environ.get('DATABASE_PATH') or str(Path(__file__).resolve().parents[1]/'data'/'dailynest.db')
        self.postgres=db_portable.is_postgres()

    @contextmanager
    def _connection(self):
        import db_portable
        conn=db_portable.open_readonly_main(self.path)
        try:
            yield conn
        finally:
            conn.close()

    def __getattr__(self,name):
        if name.startswith(('insert','update','create','delete','mark','record','set','clear','upsert')):
            raise AttributeError('Read-only preview cannot mutate the database')
        if self.postgres:
            from database_pg import PostgresDatabase as Backend
        else:
            from database import Database as Backend
        descriptor=inspect.getattr_static(Backend,name)
        return descriptor.__get__(self,Backend) if hasattr(descriptor,'__get__') else descriptor


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',required=True)
    parser.add_argument('--recipient',required=True)
    parser.add_argument('--database-path')
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--approved-manifest-sha256')
    parser.add_argument('--approved-recipient')
    parser.add_argument('--approved-copy-sha256')
    args=parser.parse_args(argv)
    if args.execute and not all((args.approved_manifest_sha256,args.approved_recipient,args.approved_copy_sha256)):
        parser.error('Execution requires the exact approved manifest, recipient and copy hashes')
    raw=Path(args.manifest).read_bytes()
    if args.execute:
        from gmail_renewal_personal_help import _selection,copy_sha256
        manifest,action=_selection(raw,args.recipient)
        if (manifest.get('schema_version')!=1 or action.get('send_approval')!='approved'
                or not action.get('user_id') or not action.get('episode_id')
                or hashlib.sha256(raw).hexdigest()!=args.approved_manifest_sha256
                or copy_sha256(action['draft'])!=args.approved_copy_sha256
                or args.approved_recipient.strip().lower()!=args.recipient.strip().lower()):
            parser.error('Exact frozen recipient/episode, approved manifest and copy hashes are required')
        from database import Database
        db=Database(db_path=args.database_path) if args.database_path else Database()
    else:
        db=ReadOnlyDatabase(args.database_path)
    from gmail_renewal_personal_help import deliver_personal_help
    result=deliver_personal_help(db,raw,recipient=args.recipient,execute=args.execute,
        approved_manifest_sha256=args.approved_manifest_sha256,approved_recipient=args.approved_recipient,
        approved_copy_sha256=args.approved_copy_sha256)
    print(json.dumps(result,indent=2,default=str))
    return 0 if not args.execute or result['status']=='sent' else 1


if __name__=='__main__':
    raise SystemExit(main())
