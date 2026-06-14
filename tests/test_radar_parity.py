"""Gate 4 divergence-log instrumentation (deterministic — no LLM).

Tests the INSTRUMENT, not the passes: off by default; no false positive; detects
a forced divergence; and the daily extract-path logger writes a record + detects
divergence. On REAL data the founder runs this ~5 days; identical = safe to delete.
"""
import datetime as dt
import radar_resolver
from radar_parity import (parity_divergence, parity_enabled,
                          log_parity_from_extracted)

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
    def _dismiss_all(db, user_id, today, summary):
        for it in db.get_radar_items_for_user(user_id, status='active'):
            db.update_radar_item_status(it['item_id'], 'dismissed')
    monkeypatch.setattr(radar_resolver, '_post_resolution_passes', _dismiss_all)
    seq = [{'events': [_ev("Picture day", '2026-06-15', src='s1')]}]
    out = parity_divergence(seq, 'p@x.com', TODAY, llm_call=None, kids=['Sawyer'])
    assert out['diverged'] is True
    assert len(out['with_passes']) == 0
    assert len(out['without_passes']) == 1


# --- Gate 4 daily logger (extract path) ----------------------------------------

def test_log_parity_writes_record_no_divergence(tmp_path, monkeypatch):
    monkeypatch.setattr(radar_resolver, 'resolve_things', lambda *a, **k: None)
    p = str(tmp_path / 'parity.jsonl')
    rec = log_parity_from_extracted([], 'x@x.com', '2026-06-15',
                                    kids=['Sawyer'], log_path=p)
    assert rec['diverged'] is False and rec['n_on'] == 0 and rec['n_off'] == 0
    import json
    with open(p) as f:
        lines = f.read().strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])['user'] == 'x@x.com'


def test_log_parity_detects_and_records_divergence(tmp_path, monkeypatch):
    def _stub_resolve(db, uid, email, extracted, today, llm_call=None,
                      critic_llm_call=None):
        db.add_radar_item(item_id='x', user_id=uid, kind='dated',
                          title='Picture day', date='2026-06-15')
        # mimic the real resolve_things, which ends by running the passes
        radar_resolver._post_resolution_passes(db, uid, today, {})

    def _dismiss_all(db, user_id, today, summary):
        for it in db.get_radar_items_for_user(user_id, status='active'):
            db.update_radar_item_status(it['item_id'], 'dismissed')

    monkeypatch.setattr(radar_resolver, 'resolve_things', _stub_resolve)
    monkeypatch.setattr(radar_resolver, '_post_resolution_passes', _dismiss_all)
    p = str(tmp_path / 'parity.jsonl')
    rec = log_parity_from_extracted([('doc', [{}])], 'x@x.com', '2026-06-15',
                                    kids=['Sawyer'], log_path=p)
    assert rec['diverged'] is True
    assert rec['n_on'] == 0 and rec['n_off'] == 1
