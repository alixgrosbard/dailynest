"""Named families who never pay. Founder say-so.

Emily Arsenault, 2026-09-10: ignore the stalled-at-billing alert, keep
sending her letters, and do not send billing or pay-now emails.

A listed address is treated as grandfathered everywhere that flag is
already read: checkout, entitlement, abandoned-billing, trial-ending,
and money-protection mail. The column is also stamped on boot so SQL
gates see the same fact.

SUNSET: delete the address if she should start paying. Keep the list
as the standing "this family is free" drawer.
"""


EMAILS = frozenset({
    'emily.arsenault@gmail.com',
})


def is_complimentary(email) -> bool:
    """Is this address on the free-forever list? Case-insensitive."""
    try:
        return bool(email) and (email or '').strip().lower() in EMAILS
    except Exception:                                  # noqa: BLE001
        return False


def apply_to_user(user):
    """Mark a complimentary family grandfathered on the in-memory row.

    Does not write the database. Callers that already honor
    ``user['grandfathered']`` then skip billing and keep sending.
    """
    if user and is_complimentary(user.get('email')):
        user['grandfathered'] = 1
    return user


def drop_from(rows):
    """Remove complimentary addresses from an eligibility list."""
    return [r for r in (rows or []) if not is_complimentary(r.get('email'))]


def stamp_sqlite(cursor):
    """Set grandfathered=1 for every listed address. Idempotent."""
    for email in EMAILS:
        cursor.execute(
            "UPDATE users SET grandfathered = 1 "
            "WHERE lower(email) = ? AND COALESCE(grandfathered, 0) = 0",
            (email,),
        )
