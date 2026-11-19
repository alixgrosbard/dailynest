"""Maintain mode: one switch that pauses internal lanes that spend money.

The founder put DailyNest in maintain mode on 2026-11-18 ("we don't need to
test new formats ... I also don't need all the reports"). This one switch
pauses internal lanes that spend money on the live writer key and send
nothing to families. Customer letters are never affected.

Lanes it pauses:
  * the nightly letter-ledger shadow tick (`letter_ledger_engine.daily_tick`;
    the manual admin route that runs one shadow on demand is NOT gated)
  * the AI read inside the nightly QA spot-check (`/admin/qa/spot-check`);
    its deterministic checks still run

`TEST_LANES_PAUSED` is a kill switch, read at call time: unset, or any value
other than 0/false/no/off, means paused. The production host is at its
environment-variable cap, so the default lives in code, not in Render.

SUNSET: delete this module and its call sites when the paused lanes are
deleted, or set TEST_LANES_PAUSED=0 when Alix leaves maintain mode.
"""
import os


def test_lanes_paused() -> bool:
    value = (os.environ.get('TEST_LANES_PAUSED') or '').strip().lower()
    return value not in ('0', 'false', 'no', 'off')


# Keep pytest from collecting this helper as a test if it is ever imported
# into a test module's namespace.
test_lanes_paused.__test__ = False
