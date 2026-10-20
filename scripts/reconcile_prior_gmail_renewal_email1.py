"""Verify and optionally ledger Gmail renewal Email 1 sends made before automation.

Manifest JSON is private and must not be committed. Each item needs user_id,
expiry_date, and provider_message_id. Dry-run is the default; --execute is
required to write. This script never sends customer email.
"""

import argparse
import json
import sys

from database import Database
from gmail_renewal_outreach import reconcile_prior_email_1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', help='private JSON file of provider receipts')
    parser.add_argument('--execute', action='store_true', help='write verified receipts')
    args = parser.parse_args(argv)
    with open(args.manifest) as source:
        rows = json.load(source)
    if not isinstance(rows, list) or not rows:
        raise ValueError('manifest must be a nonempty JSON list')
    db = Database()
    counts = {}
    for row in rows:
        result = reconcile_prior_email_1(
            db, user_id=row['user_id'], expiry_date=row['expiry_date'],
            provider_message_id=row['provider_message_id'], execute=args.execute)
        status = result['status']
        counts[status] = counts.get(status, 0) + 1
    print(json.dumps({'execute': args.execute, 'counts': counts}, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
