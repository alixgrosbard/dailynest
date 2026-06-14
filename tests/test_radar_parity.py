"""Gate 4 divergence-log instrumentation (deterministic — no LLM).

Tests the INSTRUMENT, not the passes: (a) off by default, (b) no false positive
(identical paths -> not diverged), (c) it detects a real divergence when the
passes-on path differs from passes-off. The passes only fire on rich/LLM inputs,
so we force a difference via a monkeypatched pass to exercise detection cleanly.
On REAL data the founder runs this for ~5 days; identical = safe to delete.
"""
import datetime as dt
import radar_resolver
from radar_parity import parity_divergence, parity_enabled

TODAY = dt.date(2026, 6, 13)


def _ev(title, date, src='e'):
    return {'title': title, 'date': date, 'child': 'Sawyer',
            'source_email_id': src, 'source_subject': title}


def test_parity_switch_off_by_default(monkeypatch):
    monkeypatch.delenv('RADAR_PARITY_LOG_ENABLED', raising=False)
    assert parity_enabled() is False
    for on in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv('RADAR_PARITY_LOG_ENABLED', on)
        assert parity_enabled() is True


def test_no_false_positive_when_paths_match():
    seq = [{'events': [_ev("Picture day", '2026-06-15', src='s1')]}]
    out = parity_divergence(seq, 'p@x.com', TODAY, llm_call=None, kids=['Sawyer'])
    assert out['diverged'] is False
    assert out['with_passes'] == out['without_passes']


def test_detects_divergence(monkeypatch):
    # Force the passes-on path to differ from passes-off: a stand-in post-pass
    # that dismisses every active item. parity_divergence runs the real (here
    # monkeypatched) passes for with_passes and a no-op for without_passes, so
    # with->0 active, without->1 active => the instrument must flag diverged.
    def _dismiss_all(db, user_id, today, summary):
        for it in db.get_radar_items_for_user(user_id, status='active'):
            db.update_radar_item_status(it['item_id'], 'dismissed')
    monkeypatch.setattr(radar_resolver, '_post_resolution_passes', _dismiss_all)
    seq = [{'events': [_ev("Picture day", '2026-06-15', src='s1')]}]
    out = parity_divergence(seq, 'p@x.com', TODAY, llm_call=None, kids=['Sawyer'])
    assert out['diverged'] is True
    assert len(out['with_passes']) == 0
    assert len(out['without_passes']) == 1
