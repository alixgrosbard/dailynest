"""Accounts the founder made for herself to test with.

Founder 2026-11-01: "you keep emailing me about alix@luckieluckie which
was a test account I made." Founder alerts (the missed-letter watchdog,
the could-not-prepare-a-briefing email and the outage pager's
second-family count) skip these addresses. Nothing else changes: the
account still exists and its letters still build or fail as before.

Add an address here when the founder says it is one of her test
accounts. Never add a real family.
"""

QUIET_ACCOUNTS = frozenset({
    'alix@luckieluckie.org',
})


def is_quiet(email) -> bool:
    return (email or '').strip().lower() in QUIET_ACCOUNTS
