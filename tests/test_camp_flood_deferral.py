"""Camp display philosophy: a DAY camp's many dates (10 theme days) must not
flood the digest all at once — show the nearest few, defer the rest to the
recoverable "+N more" timeline (they resurface as they approach). A SLEEPAWAY
camp's few-but-spread dates (drop-off, visiting day, pickup) are NOT capped —
parents need the lead time. Non-camp events are never touched. Nothing is ever
dropped — deferred events are returned for the recoverable overflow.
"""
from digest_sender import DigestSender

defer = DigestSender._v2_defer_day_camp_flood
TODAY = '2026-06-03'


def _ev(title, date):
    return {'title': title, 'date': date, 'source_sender': 'office@ramapocamp.com'}


def test_day_camp_theme_days_capped_and_deferred():
    # 6 far-future Ramapo (day camp) theme days -> keep nearest 2, defer 4 (recoverable).
    evs = [_ev(f'Ramapo Theme Day {i}', d) for i, d in enumerate(
        ['2026-07-02', '2026-07-09', '2026-07-16', '2026-07-23', '2026-07-30', '2026-08-06'])]
    kept, deferred = defer(evs, {'ramapo': 'day_camp'}, TODAY, per_camp_keep=2)
    assert len(kept) == 2 and len(deferred) == 4
    assert [e['date'] for e in kept] == ['2026-07-02', '2026-07-09']   # nearest first
    assert len(kept) + len(deferred) == len(evs)                       # nothing dropped


def test_sleepaway_dates_never_capped():
    # 5 spread sleepaway milestones -> ALL kept (few dates, long span, lead time).
    evs = [_ev(f'Camp Wildwood {t}', d) for t, d in [
        ('Drop-off', '2026-06-29'), ('Visiting Day', '2026-07-12'),
        ('Care Package', '2026-07-20'), ('Pickup', '2026-08-08'), ('Banquet', '2026-08-07')]]
    kept, deferred = defer(evs, {'wildwood': 'sleepaway'}, TODAY, per_camp_keep=2)
    assert len(deferred) == 0 and len(kept) == 5


def test_non_camp_events_untouched():
    evs = [_ev('Dentist', '2026-07-20'), _ev('Soccer tournament', '2026-08-01')]
    kept, deferred = defer(evs, {'ramapo': 'day_camp'}, TODAY)   # no camp-name match
    assert len(kept) == 2 and len(deferred) == 0


def test_near_term_day_camp_events_kept():
    # Day-camp events within the far_days window are near-term -> always shown.
    evs = [_ev('Ramapo Camp starts', '2026-06-29'),               # ~26d, but <= far_days? no: far_days default 21 -> 06-24 cutoff, 06-29 is far
           _ev('Ramapo Orientation', '2026-06-10')]               # 7d out -> near, kept
    kept, deferred = defer(evs, {'ramapo': 'day_camp'}, TODAY, per_camp_keep=1, far_days=21)
    # 06-10 is near (kept); 06-29 is far but it's the only far one and keep=1 -> kept, 0 deferred
    assert _ev_in(kept, '2026-06-10') and _ev_in(kept, '2026-06-29')
    assert len(deferred) == 0


def _ev_in(lst, date):
    return any((e.get('date') or '')[:10] == date for e in lst)


def test_empty_or_no_camp_types_is_noop():
    evs = [_ev('Ramapo Theme Day', '2026-07-30')]
    assert defer(evs, {}, TODAY) == (evs, [])
    assert defer([], {'ramapo': 'day_camp'}, TODAY) == ([], [])
