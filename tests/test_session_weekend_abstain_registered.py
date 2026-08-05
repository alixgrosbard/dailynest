"""SESSION_START_WEEKEND_ABSTAIN flag registration (2026-08-04, part 5 of the
WRONG_DATE fix).

date_provenance.demote_implausible_session_dates (CLASS 8 tripwire) is read
via os.environ.get (date_provenance._session_weekend_abstain_enabled) and
called live from main.py, but was absent from web_server._KNOWN_FLAGS — so
its live production value could not be verified through /admin/flags, the
surface CLAUDE.md names as the sole authority on live flag state.
Registration-only change: pins that the entry exists, is a plain bool (its
read has exactly two states, matching the sibling 'bool' idiom), is not
chained to anything (its own docstring: "rides its own flag"), and that the
registry's readout agrees with the real gate across the env vocabulary — with
NO behavior change to the gate itself.
"""
import pytest

import date_provenance as dp
import web_server


def test_session_start_weekend_abstain_is_registered():
    reg = {name: kind for name, kind, _c in web_server._KNOWN_FLAGS}
    assert reg.get('SESSION_START_WEEKEND_ABSTAIN') == 'bool'


def test_session_start_weekend_abstain_is_not_chained():
    reg = {name: chain for name, _k, chain in web_server._KNOWN_FLAGS}
    assert reg.get('SESSION_START_WEEKEND_ABSTAIN') is None


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


def _flags(client, admin_key):
    return client.get(
        f'/admin/flags?key={admin_key}').get_json()['flags']


def test_registry_readout_matches_the_real_gate_unset(client, admin_key, monkeypatch):
    monkeypatch.delenv('SESSION_START_WEEKEND_ABSTAIN', raising=False)
    f = _flags(client, admin_key)['SESSION_START_WEEKEND_ABSTAIN']
    assert f['set'] is False
    assert f['on'] is False
    assert f['effective'] is False
    assert f['on'] is dp._session_weekend_abstain_enabled()


@pytest.mark.parametrize('raw,expected', [
    ('1', True), ('true', True), ('yes', True), ('on', True), ('ON', True),
    ('0', False), ('false', False), ('off', False), ('garbage', False),
    ('', False),
])
def test_registry_readout_matches_the_real_gate_across_vocab(
        client, admin_key, monkeypatch, raw, expected):
    monkeypatch.setenv('SESSION_START_WEEKEND_ABSTAIN', raw)
    f = _flags(client, admin_key)['SESSION_START_WEEKEND_ABSTAIN']
    assert f['on'] is expected
    assert f['effective'] is expected
    assert f['on'] is dp._session_weekend_abstain_enabled()


def test_registration_does_not_change_gate_behavior(monkeypatch):
    """Reading the registry must never alter the gate the app actually
    calls — this is a READ-ONLY registration."""
    monkeypatch.delenv('SESSION_START_WEEKEND_ABSTAIN', raising=False)
    before = dp._session_weekend_abstain_enabled()
    import web_server as _ws
    assert ('SESSION_START_WEEKEND_ABSTAIN', 'bool', None) in _ws._KNOWN_FLAGS
    after = dp._session_weekend_abstain_enabled()
    assert before == after is False
