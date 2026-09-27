"""Accounts that consented to internal quality measurement.

Keep this boundary independent of any retired grader or replay tool so active
diagnostics can share one fail-closed allowlist.
"""

CONSENTED_ACCOUNTS = frozenset({
    'alixgrosbard@gmail.com',
    'meg.murphy07@gmail.com',
    'francesmfontaine@gmail.com',
})
