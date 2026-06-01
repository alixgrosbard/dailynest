"""Never-clip byte cap on Coming Up (digest_sender._v2_byte_cap_coming_up).

The per-section caps can sum past Gmail's ~102KB clip on high-volume households,
silently dropping the bottom of a long digest. The byte cap trims far-future
Coming Up rows (lowest priority, recoverable via the timeline link) to hold the
ceiling, while NEVER touching near-term content (today/rest are measured but not
trimmed; <=14d items are re-added by the completeness floor downstream).
"""
from digest_sender import DigestSender


def _sender(variant='prod', row_bytes=1000):
    ds = DigestSender.__new__(DigestSender)  # bypass __init__ — pure-logic test
    ds._render_variant = variant
    ds._v2_render_event_row = lambda e: 'X' * row_bytes  # deterministic row cost
    return ds


def _cu(n):
    return [{'date': f'2026-07-{i:02d}', 'title': f'ev{i}'} for i in range(1, n + 1)]


def test_under_budget_keeps_everything():
    kept, trimmed = _sender()._v2_byte_cap_coming_up(_cu(20), used_bytes=0, budget=72000)
    assert len(kept) == 20 and trimmed == 0


def test_trims_far_future_to_fit_budget():
    # used 70KB, budget 72KB, 1KB/row -> room for 2 rows, 18 overflow
    kept, trimmed = _sender()._v2_byte_cap_coming_up(_cu(20), used_bytes=70000, budget=72000)
    assert len(kept) == 2 and trimmed == 18
    # keeps the SOONEST (chronological), trims the farthest future
    assert kept[0]['title'] == 'ev1' and kept[-1]['title'] == 'ev2'


def test_always_keeps_at_least_one_even_when_over_budget():
    kept, trimmed = _sender()._v2_byte_cap_coming_up(_cu(20), used_bytes=80000, budget=72000)
    assert len(kept) == 1 and trimmed == 19


def test_empty_input_is_safe():
    kept, trimmed = _sender()._v2_byte_cap_coming_up([], used_bytes=0, budget=72000)
    assert kept == [] and trimmed == 0


def test_fail_open_on_render_error():
    ds = _sender()
    def _boom(e):
        raise RuntimeError('render blew up')
    ds._v2_render_event_row = _boom
    cu = _cu(5)
    kept, trimmed = ds._v2_byte_cap_coming_up(cu, used_bytes=999999, budget=72000)
    # fail-open: never drops on error
    assert kept == cu and trimmed == 0
