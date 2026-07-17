"""SCHEDULE_CHANGE_TRUNCATION_GUARD (default OFF) — the schedule-change
red-flag banner renders the LLM-written `change` sentence with no completion
check at all, unlike the narrative intro just above it. QA anchor
(2026-07-16): 4 users' banners shipped cut mid-sentence with no fallback.
When the flag is ON, an incomplete `change` swaps to a safe fallback instead
of shipping the broken fragment. OFF = byte-identical to today."""
import datetime
import pytz

from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')


def _ds(now=datetime.datetime(2026, 7, 16, 9, 0)):
    ds = DigestSender.__new__(DigestSender)
    ds.db = None
    ds.user_id = None
    ds._v2_local_now_cache = NY.localize(now)
    return ds


def _clear_flag(monkeypatch):
    monkeypatch.delenv('SCHEDULE_CHANGE_TRUNCATION_GUARD', raising=False)


def test_flag_off_ships_truncated_change_verbatim(monkeypatch):
    _clear_flag(monkeypatch)
    ds = _ds()
    scs = [{'change': "if Millie isn't heading to Mohawk Day Camp this "
                      "Thursday, July 16, make sure you",
            'date': '2026-07-16', 'child': 'Millie'}]
    html = ds._v2_render_schedule_changes_block(scs)
    assert 'make sure you' in html
    assert 'See the source email for details' not in html


def test_flag_on_swaps_truncated_change_for_safe_fallback(monkeypatch):
    monkeypatch.setenv('SCHEDULE_CHANGE_TRUNCATION_GUARD', '1')
    ds = _ds()
    scs = [{'change': "if Millie isn't heading to Mohawk Day Camp this "
                      "Thursday, July 16, make sure you",
            'date': '2026-07-16', 'child': 'Millie'}]
    html = ds._v2_render_schedule_changes_block(scs)
    assert 'make sure you' not in html
    assert 'Schedule change for Millie' in html
    assert 'See the source email for details' in html


def test_flag_on_leaves_complete_change_untouched(monkeypatch):
    monkeypatch.setenv('SCHEDULE_CHANGE_TRUNCATION_GUARD', '1')
    ds = _ds()
    scs = [{'change': 'Camp is closed today due to weather.',
            'date': '2026-07-16', 'child': 'Family'}]
    html = ds._v2_render_schedule_changes_block(scs)
    assert 'Camp is closed today due to weather.' in html
    assert 'See the source email for details' not in html


def test_flag_on_leaves_short_label_untouched(monkeypatch):
    # Legitimate short labels without terminal punctuation must not be
    # swapped out — only genuinely incomplete-looking prose should be.
    monkeypatch.setenv('SCHEDULE_CHANGE_TRUNCATION_GUARD', '1')
    ds = _ds()
    scs = [{'change': 'Early dismissal', 'date': '2026-07-16', 'child': 'Family'}]
    html = ds._v2_render_schedule_changes_block(scs)
    assert 'Early dismissal' in html
    assert 'See the source email for details' not in html


def test_flag_on_family_or_unknown_uses_generic_wording(monkeypatch):
    monkeypatch.setenv('SCHEDULE_CHANGE_TRUNCATION_GUARD', '1')
    ds = _ds()
    scs = [{'change': "camp moved indoors due to poor air quality from "
                      "wildfire smoke, so make sure",
            'date': '2026-07-16', 'child': 'Family'}]
    html = ds._v2_render_schedule_changes_block(scs)
    assert 'Schedule change for your family' in html
