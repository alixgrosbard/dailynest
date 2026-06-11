"""The legacy soft byte cap on Coming Up (digest_sender._v2_byte_cap_coming_up).

NEUTRALIZED 2026-06-10: the soft cap guessed at the final email size from
today+rest bytes only and, when those alone exceeded its 72KB budget, trimmed
NEAR-TERM coming-up rows with NO signpost (the "+N more" overflow link was
retired 2026-06-05 and the completeness floor only rescues items mirrored in
parsed_data['coming_up']). It is superseded by the FINAL byte-budget pass
(_v2_enforce_final_byte_budget, tests/test_final_byte_budget.py) which
measures the real shipped bytes, protects everything <=14d, trims
farthest-first and signposts accurately.

The function is kept as a no-op for one release as the rollback seam; this
suite pins the no-op contract. The camp-protection behavior it used to carry
lives on in the final pass's <=14d protection + the camp carve-outs in
_v2_promote_near_term_kids (via _is_camp_row / _camp_sender_key, still live —
the helper test at the bottom stays).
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


def test_no_longer_trims_even_far_over_budget():
    """The neutralized cap NEVER trims — sizing is the final byte-budget
    pass's job, on the real shipped bytes. Before 2026-06-10 this shape
    (used 80KB > 72KB budget) trimmed 19 of 20 rows silently."""
    cu = _cu(20)
    kept, trimmed = _sender()._v2_byte_cap_coming_up(cu, used_bytes=80000, budget=72000)
    assert kept == cu and trimmed == 0


def test_empty_input_is_safe():
    kept, trimmed = _sender()._v2_byte_cap_coming_up([], used_bytes=0, budget=72000)
    assert kept == [] and trimmed == 0


def test_no_op_never_touches_the_row_renderer():
    """The no-op must not even render rows (the legacy body measured each row;
    a renderer error used to be the fail-open path). If this raises, the
    legacy body has been re-enabled without removing the call sites' new
    assumptions."""
    ds = _sender()
    def _boom(e):
        raise RuntimeError('render blew up')
    ds._v2_render_event_row = _boom
    cu = _cu(5)
    kept, trimmed = ds._v2_byte_cap_coming_up(cu, used_bytes=999999, budget=72000)
    assert kept == cu and trimmed == 0


def test_camp_sender_key_on_real_captured_senders():
    # Live 2026-06-04 source_sender strings. _camp_sender_key is still live:
    # _is_camp_row (used by _v2_promote_near_term_kids) depends on it.
    from digest_sender import _camp_sender_key as k
    # camp-DOMAIN senders -> per-camp key (registrable domain)
    assert k({'source_sender': 'Ramapo Country Day Camp <office@ramapocamp.com>'}) == 'ramapocamp.com'
    assert k({'source_sender': 'Camp Vega <mayu@campvega.com>'}) == 'campvega.com'
    assert k({'source_sender': 'ShipCamps <shipcamps@notify.shipcamps.com>'}) == 'shipcamps.com'
    # camp/activity-PLATFORM sender (jackrabbittech.com is in _CAMP_PLATFORM_ROOTS)
    # -> also protected. Chess Max's 'Summer Camp Begins' row was being dropped.
    assert k({'source_sender': 'Chess Max Academy <noreply@jackrabbittech.com>'}) == 'jackrabbittech.com'
    # non-camp senders -> None (never reserved)
    assert k({'source_sender': 'PS 9 Parents <news@ps9school.org>'}) is None
    assert k({'source_sender': ''}) is None
    assert k({}) is None
