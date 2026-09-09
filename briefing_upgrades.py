"""Private pilot gate for the parent-reliability briefing upgrades."""

import os

# SUNSET: remove this pilot gate only after founder real-source replay and a
# delivered pilot are accepted, and Alix explicitly authorizes wider release.


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def enabled_for_email(email):
    if not _truthy(os.environ.get('BRIEFING_UPGRADES_ENABLED')):
        return False
    target = str(email or '').strip().casefold()
    allowed = {
        part.strip().casefold()
        for part in os.environ.get('BRIEFING_UPGRADES_ALLOWLIST', '').split(',')
        if part.strip() and part.strip() != '*'
    }
    return bool(target and target in allowed)


def enabled_for_user(db, user_id):
    if not db or not user_id:
        return False
    try:
        user = db.get_user(user_id)
        return enabled_for_email((user or {}).get('email'))
    except Exception:
        return False
