"""The schedule-change red-flag box is a 'skim before your day' ALERT, so it must
carry only imminent changes. A cancellation weeks out (a tutor pre-cancelling
Jul/Aug sessions) turned Frances's digest into a top-of-page eyesore. The box now
keeps only undated changes or those within the next 2 days (2026-06-28)."""
import datetime
import pytz

from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')


def _ds(now=datetime.datetime(2026, 6, 28, 9, 0)):
    ds = DigestSender.__new__(DigestSender)
    ds.db = None
    ds.user_id = None
    ds._v2_local_now_cache = NY.localize(now)
    return ds


def test_far_future_changes_drop_from_box():
    ds = _ds()
    scs = [{'change': 'TC NYC tutoring cancelled', 'date': '2026-07-09', 'child': 'Anthony'},
           {'change': 'SH LIRR tutoring cancelled', 'date': '2026-08-13', 'child': 'Florie'}]
    assert ds._v2_render_schedule_changes_block(scs) == ''  # box disappears


def test_today_and_tomorrow_changes_stay():
    ds = _ds()
    scs = [{'change': 'Practice cancelled today', 'date': '2026-06-28', 'child': 'Family'},
           {'change': 'Early dismissal tomorrow', 'date': '2026-06-29', 'child': 'Lucie'}]
    html = ds._v2_render_schedule_changes_block(scs)
    assert 'Practice cancelled today' in html and 'Early dismissal tomorrow' in html


def test_undated_change_kept():
    ds = _ds()
    assert 'No-date change' in ds._v2_render_schedule_changes_block(
        [{'change': 'No-date change', 'date': ''}])


def test_mixed_keeps_only_near_term():
    ds = _ds()
    scs = [{'change': 'Cancelled today', 'date': '2026-06-28'},
           {'change': 'Cancelled weeks out', 'date': '2026-08-06'}]
    html = ds._v2_render_schedule_changes_block(scs)
    assert 'Cancelled today' in html and 'Cancelled weeks out' not in html
