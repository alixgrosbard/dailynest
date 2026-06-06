"""Schedule-change self-dedup (2026-06-06, issue #4 — DOE bus noise).

A digest showed three DOE-bus schedule-change rows where two were the SAME
underlying change (shared event_id) re-rendered. Schedule changes are the
highest-stakes thing in the digest, so we ONLY collapse exact duplicates --
same event_id, or identical change-text on the same date. Genuinely DIFFERENT
changes (different text, or the same text on a different day) are always kept.
"""
from digest_sender import DigestSender


def _s():
    return DigestSender.__new__(DigestSender)


def _c(change, date, event_id='', new_time='', child='Family'):
    return {'change': change, 'date': date, 'event_id': event_id,
            'new_time': new_time, 'child': child}


def test_same_event_id_collapses():
    s = _s()
    rows = [
        _c('Bus 8 will arrive 15 min late', '2026-06-09', event_id='evt-1'),
        _c('Bus 8 running ~15 minutes behind', '2026-06-09', event_id='evt-1'),
    ]
    assert len(s._v2_dedup_schedule_changes(rows)) == 1


def test_identical_text_same_date_collapses_without_event_id():
    s = _s()
    rows = [
        _c('Bus 8 will arrive 15 min late', '2026-06-09'),
        _c('Bus 8 will arrive 15 min late', '2026-06-09'),
    ]
    assert len(s._v2_dedup_schedule_changes(rows)) == 1


def test_distinct_changes_are_kept():
    s = _s()
    rows = [
        _c('Bus 8 will arrive 15 min late', '2026-06-09', event_id='evt-1'),
        _c('Early dismissal at noon', '2026-06-09', event_id='evt-2'),
    ]
    assert len(s._v2_dedup_schedule_changes(rows)) == 2


def test_same_text_different_day_is_two_real_changes():
    s = _s()
    rows = [
        _c('Bus 8 will arrive 15 min late', '2026-06-09'),
        _c('Bus 8 will arrive 15 min late', '2026-06-10'),
    ]
    assert len(s._v2_dedup_schedule_changes(rows)) == 2


def test_kept_row_keeps_its_new_time():
    s = _s()
    rows = [
        _c('Dismissal time changed', '2026-06-09', event_id='evt-1', new_time='1:00pm'),
        _c('Dismissal time changed', '2026-06-09', event_id='evt-1'),
    ]
    out = s._v2_dedup_schedule_changes(rows)
    assert len(out) == 1
    assert out[0].get('new_time') == '1:00pm'   # richer row (has the time) survives


def test_order_preserved():
    s = _s()
    rows = [
        _c('Early dismissal at noon', '2026-06-09', event_id='a'),
        _c('Bus 8 late', '2026-06-09', event_id='b'),
        _c('Early dismissal at noon (reminder)', '2026-06-09', event_id='a'),
    ]
    out = s._v2_dedup_schedule_changes(rows)
    assert [r['change'] for r in out] == ['Early dismissal at noon', 'Bus 8 late']
