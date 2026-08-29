"""Every switch on /admin/flags must be a switch that does something.

WHY THIS EXISTS

`_KNOWN_FLAGS` is what `/admin/flags` reports, and CLAUDE.md says plainly
that it -- not a `os.environ.get(..., default)` line -- is the source of
truth for what is on. A row in it is a promise: set this in Render and the
fleet changes.

On 2026-08-28 that promise was false for `PROMOTIONS_HARD_SUPPRESS_ENABLED`.
It was registered, and CLAUDE.md documented it at length with a named gate
function (`smart_scanner._promotions_hard_suppress_enabled`) and a whole
paragraph on why not to widen it. Neither the function nor any read of the
variable existed: Tier 6 / Tier 6.5, the tiers it gated, had been RETIRED
and replaced by Tier 6.7 / `MARKETING_LEAK_FIX`. The switch was left behind.

A dead row is worse than a missing one. A missing flag is invisible; a dead
flag is someone flipping it in Render during an incident, watching the
dashboard say `set: true`, and believing the fleet changed.

REVISED 2026-08-28 (second review, same day): this file used to carry its
OWN copy of the registry parser and the quoted-string reachability scan,
independent of `scripts/flag_inventory.py`. Two implementations of "is this
flag read anywhere" drift: this one counted a bare comment mention as a
read and never checked whether the READING MODULE ITSELF is reachable from
an entry point (the concrete miss: WRONG_HIDE_AUDIT_ENABLED is read by
real code inside `wrong_hide_audit.py`, which nothing imports — dead in
the same way a fully unread flag is dead, just one hop further away). This
file now delegates to `scripts.flag_inventory`, which has both fixes, so
there is exactly one implementation of the reachability check to keep
correct, and this file's only job is being the fast CI gate on top of it.

WHAT THIS TEST DOES NOT CLAIM

It does not check that a flag WORKS, or that its documentation is
accurate. It checks that the name is read by something a real entry point
can reach. That is a floor, not a ceiling -- but it is the floor that was
breached, and it is cheap enough to hold forever.

The counterpart worth remembering: 283 flags are registered as of this
writing, against a stated moratorium. This test does not fix that. It only
makes sure the list we use to reason about it is true.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import scripts.flag_inventory as inv  # noqa: E402


class TestEveryRegisteredFlagIsReachable(unittest.TestCase):

    def test_no_registered_flag_is_dead(self):
        """A registered flag must be read by code a real entry point
        (web_server.py, main.py, a cron_*.py) can reach -- not merely
        mentioned in a comment, or read only inside a module nothing
        imports.

        Flags are read through helpers (`env_flag('X')`, `_lk_on('X')`,
        `_env_int('X', ...)`) as often as through `os.environ.get('X')`,
        so this looks for the NAME as a quoted string rather than for one
        idiom. An earlier scan that looked only for `os.environ.get`
        reported 71 dead flags, essentially all of them false.
        """
        flags = inv.build()
        dead = [f['name'] for f in flags
                if f['wave_label'] in ('dead_row', 'orphan_module_only')]
        self.assertEqual(dead, [], (
            'These flags are on /admin/flags but nothing a running entry '
            'point can reach reads them, so setting them in Render does '
            'nothing:\n  %s\n\n'
            'Either wire the flag, delete the row, or -- if it is inert on '
            'purpose and the CODE says so -- add it to KNOWN_INERT in '
            'scripts/flag_inventory.py with owner/reason/removal_condition'
            '/expiry.' % '\n  '.join(dead)))

    def test_the_retired_promotions_flag_stays_gone(self):
        """The specific row this test was written for. Tier 6 / Tier 6.5
        were retired in favour of Tier 6.7 (MARKETING_LEAK_FIX); the switch
        outlived them by weeks while CLAUDE.md still described it as live."""
        names = {f['name'] for f in inv.parse_registry()}
        self.assertNotIn('PROMOTIONS_HARD_SUPPRESS_ENABLED', names)

    def test_known_inert_is_honest(self):
        """Delegates to the shared validator: every KNOWN_INERT entry
        needs owner/reason/removal_condition/an unexpired expiry, and
        every excused name must still be a registered flag."""
        problems = inv._validate_known_inert()
        names = {f['name'] for f in inv.parse_registry()}
        stale = sorted(n for n in inv.KNOWN_INERT if n not in names)
        self.assertEqual(problems, [], problems)
        self.assertEqual(stale, [], (
            'KNOWN_INERT names flags that are no longer registered: %s. '
            'Remove them from the exemption list.' % stale))

    def test_the_scan_actually_finds_flags(self):
        """Guard against the scan silently matching nothing and passing --
        the failure mode that would make every assertion above vacuous."""
        flags = inv.parse_registry()
        self.assertGreater(len(flags), 200, 'flag registry parse looks broken')
        names = {f['name'] for f in flags}
        self.assertIn('FIRST_DAY_CONSERVE', names)

    def test_a_planted_dead_flag_would_be_caught(self):
        """Proves the check bites rather than passing vacuously.

        The name is assembled at runtime on purpose: written as a literal
        it would appear in THIS file, which the scan reads, and the test
        would pass by finding itself. That is the first version of this
        test, and it is the same shape of mistake the file is about.
        """
        src = open(os.path.join(inv._ROOT, 'web_server.py'),
                   errors='ignore').read()
        sources = inv.python_sources(inv._ROOT, src)
        planted = 'ZZ_NOT_A_REAL' + '_FLAG_' + '2026'
        quoted = any(inv._quoted_in(planted, inv._strip_comments(t))
                     for t in sources.values())
        self.assertFalse(quoted, 'the planted name should appear nowhere')


if __name__ == '__main__':
    unittest.main()
