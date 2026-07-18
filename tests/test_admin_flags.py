"""/admin/flags — read-only effective-flag-state endpoint (2026-07-17).

Born after three consecutive mis-diagnoses against guessed Render flag
state. Booleans only, never raw values; resolves chained gates (a flag can
be SET but ineffective when its parent is off — the BLANK/PROGRAM gotcha).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_auth_fail_closed(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    assert client.get('/admin/flags?key=wrong').status_code == 404


def test_default_off_flag_reports_unset_and_off(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.delenv('MULTI_DATE_LIST_EXTRACTION', raising=False)
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    f = d['flags']['MULTI_DATE_LIST_EXTRACTION']
    assert f == {'set': False, 'on': False, 'effective': False,
                 'default': 'off'}


def test_set_flag_reports_on_and_effective(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('MULTI_DATE_LIST_EXTRACTION', '1')
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    f = d['flags']['MULTI_DATE_LIST_EXTRACTION']
    assert f['set'] and f['on'] and f['effective']


def test_chained_flag_set_but_ineffective_when_parent_off(client, monkeypatch):
    # The red-team gotcha: BLANK_ATTRIBUTION reads "on" in Render but does
    # nothing without PROGRAM_PREFIX.
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('BLANK_ATTRIBUTION_ENABLED', '1')
    monkeypatch.delenv('PROGRAM_PREFIX_ENABLED', raising=False)
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    f = d['flags']['BLANK_ATTRIBUTION_ENABLED']
    assert f['set'] and f['on']
    assert f['effective'] is False
    assert f['chained_to'] == 'PROGRAM_PREFIX_ENABLED'


def test_chained_flag_effective_when_parent_on(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('BLANK_ATTRIBUTION_ENABLED', '1')
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    assert d['flags']['BLANK_ATTRIBUTION_ENABLED']['effective'] is True


def test_kill_switch_defaults_on_when_unset(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.delenv('SUBJECT_VOICE_ENABLED', raising=False)
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    f = d['flags']['SUBJECT_VOICE_ENABLED']
    assert f['on'] and f['effective'] and f['default'] == 'on'
    assert f['set'] is False


def test_kill_switch_off_value_reports_off(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', '0')
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    assert d['flags']['SUBJECT_VOICE_ENABLED']['effective'] is False


def test_int_flag_reports_value(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('JUDGE_MAX_PER_LIST', '50')
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    assert d['flags']['JUDGE_MAX_PER_LIST'] == {'set': True, 'value': 50}


def test_no_raw_values_echoed(client, monkeypatch):
    # A flag set to an arbitrary string must never be echoed back.
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('HOSTNOTE_DESC_GUARD', 'some-secret-looking-string')
    resp = client.get('/admin/flags?key=test-admin-key-only')
    assert 'some-secret-looking-string' not in resp.get_data(as_text=True)
