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

WHAT THIS TEST DOES NOT CLAIM

It does not check that a flag WORKS, or that its gate is reachable, or that
its documentation is accurate. It checks one thing: the name appears
somewhere in the code as a string, so that something could read it. That is
a floor, not a ceiling -- but it is the floor that was breached, and it is
cheap enough to hold forever.

The counterpart worth remembering: 283 flags are registered as of this
writing, against a stated moratorium. This test does not fix that. It only
makes sure the list we use to reason about it is true.
"""

import glob
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')

# Flags that are deliberately inert, each with the reason and the place the
# reason is written down. A name may only sit here when the code itself says
# it is not wired -- never to silence a flag someone simply forgot to wire.
KNOWN_INERT = {
    # weekly_number.configured_runs() returns 1 unconditionally and its
    # docstring explains why: the median-of-N path is not wired, and
    # returning the raw env value would let the report footer claim "N runs
    # per account" for a run that only happened once. Registered so an
    # operator's intent stays visible on /admin/flags.
    'WEEKLY_NUMBER_RUNS',
}


def _registry_block():
    src = open(os.path.join(_ROOT, 'web_server.py'), errors='ignore').read()
    m = re.search(r'_KNOWN_FLAGS = \((.*?)\n\)\n', src, re.S)
    assert m, '_KNOWN_FLAGS not found in web_server.py'
    return src, m.group(1)


def registered_flags():
    _src, block = _registry_block()
    # Entries are ('NAME', kind, chain). Names are SCREAMING_SNAKE and at
    # least four characters, which excludes the kind/chain strings.
    return sorted({n for n in re.findall(r"\(\s*'([A-Z][A-Z0-9_]{3,})'", block)})


def _python_sources_without_the_registry():
    """Every .py in the repo, with the registry block itself removed.

    Scripts and tests count: a flag read only by `scripts/` is wired (three
    BACKFILL_* flags are exactly that, and an earlier version of this scan
    wrongly called them dead by looking only at the repo root).
    """
    out = {}
    src, block = _registry_block()
    for path in glob.glob(os.path.join(_ROOT, '**', '*.py'), recursive=True):
        rel = os.path.relpath(path, _ROOT)
        if rel.startswith(('.git', 'node_modules', '.venv', 'venv')):
            continue
        try:
            text = open(path, errors='ignore').read()
        except OSError:
            continue
        if rel == 'web_server.py':
            text = text.replace(block, '')
        out[rel] = text
    return out


class TestEveryRegisteredFlagIsReachable(unittest.TestCase):

    def test_no_registered_flag_is_dead(self):
        """A registered flag must appear as a quoted string somewhere, so
        that something can read it.

        Flags are read through helpers (`env_flag('X')`, `_lk_on('X')`,
        `_env_int('X', ...)`) as often as through `os.environ.get('X')`, so
        this looks for the NAME as a string rather than for one idiom. An
        earlier scan that looked only for `os.environ.get` reported 71 dead
        flags, essentially all of them false.
        """
        sources = _python_sources_without_the_registry()
        dead = []
        for name in registered_flags():
            if name in KNOWN_INERT:
                continue
            quoted = any(("'%s'" % name) in t or ('"%s"' % name) in t
                         for t in sources.values())
            if not quoted:
                dead.append(name)
        self.assertEqual(dead, [], (
            'These flags are on /admin/flags but nothing in the code reads '
            'them, so setting them in Render does nothing:\n  %s\n\n'
            'Either wire the flag, delete the row, or -- if it is inert on '
            'purpose and the CODE says so -- add it to KNOWN_INERT with the '
            'reason.' % '\n  '.join(dead)))

    def test_the_retired_promotions_flag_stays_gone(self):
        """The specific row this test was written for. Tier 6 / Tier 6.5
        were retired in favour of Tier 6.7 (MARKETING_LEAK_FIX); the switch
        outlived them by weeks while CLAUDE.md still described it as live."""
        self.assertNotIn('PROMOTIONS_HARD_SUPPRESS_ENABLED', registered_flags())

    def test_known_inert_entries_are_still_registered(self):
        """A name parked in KNOWN_INERT must still BE a flag. Otherwise the
        exemption quietly outlives the thing it exempts -- the same drift
        this file exists to catch."""
        reg = set(registered_flags())
        stale = sorted(n for n in KNOWN_INERT if n not in reg)
        self.assertEqual(stale, [], (
            'KNOWN_INERT names flags that are no longer registered: %s. '
            'Remove them from the exemption list.' % stale))

    def test_the_scan_actually_finds_flags(self):
        """Guard against the scan silently matching nothing and passing --
        the failure mode that would make every assertion above vacuous."""
        flags = registered_flags()
        self.assertGreater(len(flags), 200, 'flag registry parse looks broken')
        self.assertIn('FIRST_DAY_CONSERVE', flags)

    def test_a_planted_dead_flag_would_be_caught(self):
        """Proves the check bites rather than passing vacuously.

        The name is assembled at runtime on purpose: written as a literal
        it would appear in THIS file, which the scan reads, and the test
        would pass by finding itself. That is the first version of this
        test, and it is the same shape of mistake the file is about.
        """
        sources = _python_sources_without_the_registry()
        planted = 'ZZ_NOT_A_REAL' + '_FLAG_' + '2026'
        quoted = any(("'%s'" % planted) in t or ('"%s"' % planted) in t
                     for t in sources.values())
        self.assertFalse(quoted, 'the planted name should appear nowhere')


if __name__ == '__main__':
    unittest.main()
