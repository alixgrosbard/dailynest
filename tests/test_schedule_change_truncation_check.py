"""check_schedule_change_truncation (digest_safety_gate) — ALERT-tier,
unconditional (no flag: matches the embarrassment-net convention where ALERT
checks never hold, so there's no send-side risk to gate). QA anchor
(2026-07-16): the schedule-change red-flag banner rendered at font-size:16px,
but the only row-truncation check scanned font-size:17px Fraunces divs, so 4
users' cut-mid-sentence banners went completely undetected. Uses the REAL
renderer (production failure classes are render bugs) rather than
hand-crafted HTML, per this suite's existing convention."""
import datetime

import pytz

import digest_safety_gate as gate
from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')


def _ds(now=datetime.datetime(2026, 7, 16, 9, 0)):
    ds = DigestSender.__new__(DigestSender)
    ds.db = None
    ds.user_id = None
    ds._v2_local_now_cache = NY.localize(now)
    return ds


def test_truncated_schedule_change_banner_is_alert():
    ds = _ds()
    scs = [{'change': "if Millie isn't heading to Mohawk Day Camp this "
                      "Thursday, July 16, make sure you",
            'date': '2026-07-16', 'child': 'Millie'}]
    html = ds._v2_render_schedule_changes_block(scs)
    findings = gate.check_schedule_change_truncation(html)
    ids = {f.check_id for f in findings}
    assert 'schedule_change_truncated' in ids
    assert all(f.severity == 'alert' for f in findings), \
        'must be alert-tier — never holds a send'


def test_complete_schedule_change_banner_does_not_fire():
    ds = _ds()
    scs = [{'change': 'Camp is closed today due to weather.',
            'date': '2026-07-16', 'child': 'Family'}]
    html = ds._v2_render_schedule_changes_block(scs)
    findings = gate.check_schedule_change_truncation(html)
    assert findings == []


def test_short_label_does_not_fire():
    ds = _ds()
    scs = [{'change': 'Early dismissal', 'date': '2026-07-16', 'child': 'Family'}]
    html = ds._v2_render_schedule_changes_block(scs)
    findings = gate.check_schedule_change_truncation(html)
    assert findings == []


def test_alert_never_appears_as_catastrophic_or_major():
    ds = _ds()
    scs = [{'change': "camp moved indoors due to poor air quality from "
                      "wildfire smoke, so make sure",
            'date': '2026-07-16', 'child': 'Family'}]
    html = ds._v2_render_schedule_changes_block(scs)
    findings = gate.run_checks(html, {'events': [], 'action_items': [],
                                       'schedule_changes': scs})
    catastrophic = [f for f in findings if f.severity == 'catastrophic']
    assert not any(f.check_id == 'schedule_change_truncated' for f in catastrophic)
