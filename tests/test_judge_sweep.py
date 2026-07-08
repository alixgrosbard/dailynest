"""Durable-judgment PART A — the after-send judge sweep + its DB surface.

Covers the conservative hide rule (a 'drop' hides ONLY when the fulfill floor
does not fire AND body-was-available-or-no-enrichment-requested AND the row is
not a registered kid unless marketing), the marker-col whitelist, and the
judge_reviewed_at stamp. The judge is INJECTED (judge_fn) so these are
deterministic with no LLM.
"""
import uuid

import pytest

from database import Database
import judge_sweep as js


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'js.db'))


def _mk_user(db, email='alixgrosbard@gmail.com', kids=()):
    uid = db.create_user(email, 'g-' + uuid.uuid4().hex[:8])
    for k in kids:
        db.add_child(uid, k)
    return uid


def _event(db, uid, title, child='Family', sender='camp@campwalden.org'):
    eid = str(uuid.uuid4())
    return db.add_pending_event(event_id=eid, title=title, start_time='2026-07-20',
                                child_name=child, user_id=uid,
                                source_sender=sender, source_email_id='src-' + eid[:6]) or eid


def _judge(relevance, request_enrichment=False):
    """A deterministic judge. If request_enrichment, it CALLS the source_fetcher
    (simulating a not-self-sufficient pass-1 that wants the body)."""
    def _fn(ent, kids, source_fetcher):
        if request_enrichment:
            source_fetcher(ent)
        return {'relevance': relevance, 'self_sufficient': not request_enrichment}
    return _fn


# ------------------------------------------------------------------ DB surface

def test_marker_whitelist_rejects_bad_col(db):
    uid = _mk_user(db)
    _event(db, uid, 'Anything')
    # A non-whitelisted marker_col returns empty bins, never interpolated raw.
    out = db.get_renderable_items_for_critic_sweep(
        uid, limit=10, marker_col='judge_reviewed_at; DROP TABLE users')
    assert out == {'events': [], 'actions': []}


def test_judge_reviewed_marker_drains_batch(db):
    uid = _mk_user(db)
    eid = _event(db, uid, 'Some Event')
    b1 = db.get_renderable_items_for_critic_sweep(uid, marker_col='judge_reviewed_at')
    assert any(r['event_id'] == eid for r in b1['events'])
    assert db.mark_event_judge_reviewed(uid, eid)
    b2 = db.get_renderable_items_for_critic_sweep(uid, marker_col='judge_reviewed_at')
    assert not any(r['event_id'] == eid for r in b2['events'])
    # The critic marker is INDEPENDENT — the row is still critic-unreviewed.
    b3 = db.get_renderable_items_for_critic_sweep(uid, marker_col='critic_reviewed_at')
    assert any(r['event_id'] == eid for r in b3['events'])


# --------------------------------------------------------------- conservative rule

def _is_hidden(db, uid, eid):
    for r in (db.get_hidden_judge_relevance_rows(user_id=uid) or []):
        if r['id'] == eid:
            return True
    return False


def test_show_verdict_kept_and_stamped(db):
    uid = _mk_user(db)
    eid = _event(db, uid, 'Field Day', child='Family')
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com', judge_fn=_judge('show'))
    assert s['hidden'] == 0 and s['kept'] == 1
    assert not _is_hidden(db, uid, eid)
    # stamped -> not re-picked
    b = db.get_renderable_items_for_critic_sweep(uid, marker_col='judge_reviewed_at')
    assert not b['events']


def test_drop_no_body_enrichment_wanted_is_kept(db):
    uid = _mk_user(db)
    eid = _event(db, uid, 'Vague Thing', child='Family')
    # enrichment requested but source_fetcher yields nothing -> body not available
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com',
                      source_fetcher=lambda sid: None,
                      judge_fn=_judge('drop', request_enrichment=True))
    assert s['hidden'] == 0 and s['no_body_kept'] == 1
    assert not _is_hidden(db, uid, eid)


def test_drop_self_sufficient_hides(db):
    uid = _mk_user(db)
    eid = _event(db, uid, 'Adult Gala Fundraiser', child='Family')
    # no enrichment requested (self_sufficient) -> body_ok True -> hide
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com',
                      judge_fn=_judge('drop', request_enrichment=False))
    assert s['hidden'] == 1
    assert _is_hidden(db, uid, eid)


def test_drop_body_available_hides(db):
    uid = _mk_user(db)
    eid = _event(db, uid, 'Adult Gala Fundraiser', child='Family')
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com',
                      source_fetcher=lambda sid: 'full email body text',
                      judge_fn=_judge('drop', request_enrichment=True))
    assert s['hidden'] == 1
    assert _is_hidden(db, uid, eid)


def test_drop_fulfill_floor_keeps(db):
    uid = _mk_user(db)
    eid = _event(db, uid, 'Departure Day', child='Family',
                 sender='camp@campwalden.org')
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com',
                      judge_fn=_judge('drop', request_enrichment=False))
    assert s['hidden'] == 0 and s['fulfill_floor_kept'] == 1
    assert not _is_hidden(db, uid, eid)


def test_drop_registered_kid_non_marketing_kept(db):
    uid = _mk_user(db, kids=('Ari',))
    eid = _event(db, uid, 'Random Assembly', child='Ari')
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com',
                      judge_fn=_judge('drop', request_enrichment=False))
    assert s['hidden'] == 0 and s['registered_kid_kept'] == 1
    assert not _is_hidden(db, uid, eid)


def test_drop_registered_kid_marketing_hides(db):
    uid = _mk_user(db, kids=('Ari',))
    eid = _event(db, uid, 'Register now for fall — $400/week', child='Ari')
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com',
                      judge_fn=_judge('drop', request_enrichment=False))
    assert s['hidden'] == 1
    assert _is_hidden(db, uid, eid)


def test_dry_run_changes_nothing(db):
    uid = _mk_user(db)
    eid = _event(db, uid, 'Adult Gala Fundraiser', child='Family')
    s = js.sweep_user(db, uid, 'alixgrosbard@gmail.com', dry_run=True,
                      judge_fn=_judge('drop', request_enrichment=False))
    assert s['would_hide'] == 1 and s['hidden'] == 0
    assert not _is_hidden(db, uid, eid)
    # not stamped either -> still in the batch
    b = db.get_renderable_items_for_critic_sweep(uid, marker_col='judge_reviewed_at')
    assert any(r['event_id'] == eid for r in b['events'])


# ------------------------------------------------------------ scope gate (2b)
# JUDGE_SWEEP_SCOPE = founder (default, current behavior) | fleet, read at call
# time so the durable backlog-drain ramps fleet-wide by env flip with NO code
# change. DURABLE_JUDGMENT_ENABLED stays the one-flip global kill switch.

FOUNDER = 'alixgrosbard@gmail.com'
NON_FOUNDER = 'someone.else@example.com'


def test_scope_default_is_founder(monkeypatch):
    monkeypatch.delenv('JUDGE_SWEEP_SCOPE', raising=False)
    assert js.sweep_scope() == 'founder'


def test_scope_founder_unchanged(monkeypatch):
    # Default scope: founder enabled, non-founder disabled (current behavior).
    monkeypatch.delenv('JUDGE_SWEEP_SCOPE', raising=False)
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    assert js.sweep_enabled(FOUNDER) is True
    assert js.sweep_enabled(NON_FOUNDER) is False


def test_scope_fleet_includes_non_founder(monkeypatch):
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'fleet')
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    assert js.sweep_enabled(FOUNDER) is True
    assert js.sweep_enabled(NON_FOUNDER) is True
    assert js.sweep_enabled('') is False        # empty email never enabled


def test_kill_switch_wins_over_fleet_scope(monkeypatch):
    # The global kill switch beats scope=fleet.
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'fleet')
    monkeypatch.setenv('DURABLE_JUDGMENT_ENABLED', 'off')
    assert js.sweep_enabled(FOUNDER) is False
    assert js.sweep_enabled(NON_FOUNDER) is False


def test_unknown_scope_falls_back_to_founder(monkeypatch):
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'banana')
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    assert js.sweep_scope() == 'founder'
    assert js.sweep_enabled(NON_FOUNDER) is False
