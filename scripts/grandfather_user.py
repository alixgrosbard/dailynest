#!/usr/bin/env python3
"""Flag a DailyNest user as grandfathered so they skip Stripe checkout.

Used to prep an account for the Google OAuth verification review: a reviewer
(or anyone internal) can sign in with Google once to create the user row,
then this script flips that row to grandfathered=1 so the onboarding flow
lands them on the dashboard instead of bouncing them to Stripe.

Usage:
    python scripts/grandfather_user.py reviewer@dailynest.io

Prerequisites:
    The target email must have signed into DailyNest at least once so the
    users row exists. If the user has never signed in, this script exits 1
    with a helpful error message.

Effect:
    - Sets grandfathered=1 (billing.py treats these users as permanently paid)
    - Sets onboarding_complete=1 (so they can reach the dashboard directly)
    - Sets trial_ends_at=2099-12-31 (defensive — nothing treats it as expired)
"""

import sys
import os

# Allow running from the repo root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database


def main():
    if len(sys.argv) != 2:
        print("Usage: python scripts/grandfather_user.py <email>")
        print("Example: python scripts/grandfather_user.py reviewer@dailynest.io")
        sys.exit(1)

    email = sys.argv[1].strip().lower()
    db = Database()
    user = db.get_user_by_email(email)

    if not user:
        print(f"ERROR: No DailyNest user found for '{email}'.")
        print()
        print("This script only works on existing users. The target account must")
        print("sign into DailyNest via Google OAuth at least once to create the")
        print("users row. Have them visit https://dailynest.io/login and sign in,")
        print("then re-run this script.")
        sys.exit(1)

    user_id = user['id']

    # update_user handles grandfathered, onboarding_complete, and trial_ends_at
    ok = db.update_user(
        user_id,
        grandfathered=1,
        onboarding_complete=1,
        trial_ends_at='2099-12-31T00:00:00',
    )

    if not ok:
        print(f"ERROR: update_user returned False for user_id={user_id}.")
        sys.exit(1)

    # Re-fetch to report final state
    user = db.get_user(user_id)
    print("Grandfathered successfully.")
    print(f"  user_id:            {user['id']}")
    print(f"  email:              {user['email']}")
    print(f"  grandfathered:      {user.get('grandfathered')}")
    print(f"  onboarding_complete: {user.get('onboarding_complete')}")
    print(f"  trial_ends_at:      {user.get('trial_ends_at')}")


if __name__ == '__main__':
    main()
