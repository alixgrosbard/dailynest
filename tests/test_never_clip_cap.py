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


# --- Camp protection (Fix #1): a camp's soonest dates must survive the byte cap ---
# Root cause confirmed live 2026-06-04: a far-future camp START date (Rachel's
# Ramapo 6/29, Samantha's Vega 6/27) sits in the chronological tail, gets trimmed
# here, and the <=14d completeness floor can't recover it. Camp rows are
# identified by a TRUSTWORTHY SENDER signal (camp-platform / camp domain), NOT the
# bidirectionally-corrupted activity_type column.

_CAMP_SENDER = 'Ramapo Country Day Camp <office@ramapocamp.com>'
_SCHOOL_SENDER = 'PS 9 Parents <news@ps9school.org>'


def _row(i, sender, title=None):
    return {'date': f'2026-07-{i:02d}', 'title': title or f'ev{i}', 'source_sender': sender}


def test_reserves_soonest_camp_row_past_budget():
    # 70KB used, 72KB budget, 1KB/row -> only 2 rows fit. The camp START row is
    # far in the tail (would normally be trimmed). It must be RESERVED + kept.
    rows = [_row(i, _SCHOOL_SENDER) for i in range(1, 6)]  # 5 near non-camp rows
    rows.append(_row(29, _CAMP_SENDER, 'Ramapo Country Day Camp'))  # far-future camp start
    kept, trimmed = _sender()._v2_byte_cap_coming_up(rows, used_bytes=70000, budget=72000)
    titles = [e['title'] for e in kept]
    assert 'Ramapo Country Day Camp' in titles  # camp row survives despite being past budget
    # near non-camp rows beyond the budget still overflow (no over-keep)
    assert 'ev5' not in titles


def test_per_camp_reserve_caps_theme_day_flood():
    # One day-camp sends 6 far-future theme days past budget. Only the soonest
    # PER_CAMP_RESERVE (3) survive; the rest overflow. Folds in day-camp flood
    # control with NO registration / day-vs-sleepaway label required.
    rows = [_row(1, _SCHOOL_SENDER), _row(2, _SCHOOL_SENDER)]
    rows += [_row(10 + i, _CAMP_SENDER, f'Theme Day {i}') for i in range(1, 7)]
    kept, trimmed = _sender()._v2_byte_cap_coming_up(rows, used_bytes=70000, budget=72000)
    camp_titles = [e['title'] for e in kept if e['title'].startswith('Theme Day')]
    assert len(camp_titles) == 3  # soonest 3 reserved
    assert camp_titles == ['Theme Day 1', 'Theme Day 2', 'Theme Day 3']
    assert trimmed == 3  # Theme Day 4,5,6 overflow


def test_reservation_respects_hard_ceiling_so_email_never_clips():
    # Near the 102KB clip already: a camp row that would push past the hard
    # ceiling (98KB) must NOT be reserved — clip-safety beats camp protection,
    # else Gmail clips the BOTTOM (a new silent drop).
    rows = [_row(1, _SCHOOL_SENDER), _row(29, _CAMP_SENDER, 'Ramapo Country Day Camp')]
    kept, _ = _sender()._v2_byte_cap_coming_up(rows, used_bytes=97500, budget=72000)
    assert 'Ramapo Country Day Camp' not in [e['title'] for e in kept]


def test_mistagged_noncamp_sender_is_not_reserved():
    # A NON-camp sender row mis-tagged activity_type='camp' (live: 'Community
    # Conversation about AI', 'All School Shabbat Dinner') must NOT be reserved.
    # We key on the trustworthy SENDER, never the corrupted column -> no false-keep.
    rows = [_row(1, _SCHOOL_SENDER), _row(2, _SCHOOL_SENDER)]
    mistag = _row(29, _SCHOOL_SENDER, 'Community Conversation about AI')
    mistag['activity_type'] = 'camp'
    rows.append(mistag)
    kept, _ = _sender()._v2_byte_cap_coming_up(rows, used_bytes=70000, budget=72000)
    assert 'Community Conversation about AI' not in [e['title'] for e in kept]


def test_reserves_title_matched_camp_from_noncamp_sender():
    # A real camp relayed via a NON-camp platform sender (Fastbreak/dashplatform):
    # recognized by its TITLE ('Summer Camp') and reserved past budget.
    rows = [_row(i, _SCHOOL_SENDER) for i in range(1, 6)]
    rows.append(_row(29, 'Ayah Harfouch <dash@dashplatform.com>', 'All-Sports Summer Camp'))
    kept, _ = _sender()._v2_byte_cap_coming_up(rows, used_bytes=70000, budget=72000)
    assert 'All-Sports Summer Camp' in [e['title'] for e in kept]


def test_camp_sender_key_on_real_captured_senders():
    # Live 2026-06-04 source_sender strings.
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
