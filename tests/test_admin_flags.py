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


def test_sunday_planning_registry_matches_default_on_rollback_gate(
        client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    flags = client.get(
        '/admin/flags?key=test-admin-key-only').get_json()['flags']
    assert flags['SUNDAY_PLANNING'] == {
        'set': False, 'on': True, 'effective': True, 'default': 'on'}

    monkeypatch.setenv('SUNDAY_PLANNING', '')
    flags = client.get(
        '/admin/flags?key=test-admin-key-only').get_json()['flags']
    assert flags['SUNDAY_PLANNING']['set'] is True
    assert flags['SUNDAY_PLANNING']['effective'] is True

    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    flags = client.get(
        '/admin/flags?key=test-admin-key-only').get_json()['flags']
    assert flags['SUNDAY_PLANNING']['set'] is True
    assert flags['SUNDAY_PLANNING']['effective'] is False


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


def test_briefing_upgrade_pilot_flags_report_exact_scope_without_email_leak(
        client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED', '1')
    monkeypatch.setenv(
        'BRIEFING_UPGRADES_ALLOWLIST',
        ' AlixGrosbard@gmail.com, second@example.com ')
    response = client.get('/admin/flags?key=test-admin-key-only')
    body = response.get_data(as_text=True)
    flags = response.get_json()['flags']

    assert flags['BRIEFING_UPGRADES_ENABLED']['effective'] is True
    assert flags['BRIEFING_UPGRADES_ALLOWLIST'] == {
        'set': True, 'count': 2, 'effective': True,
        'chained_to': 'BRIEFING_UPGRADES_ENABLED',
    }
    assert 'AlixGrosbard@gmail.com' not in body


def test_briefing_upgrade_allowlist_is_ineffective_when_switch_is_off(
        client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED', '0')
    monkeypatch.setenv('BRIEFING_UPGRADES_ALLOWLIST', 'alix@example.com')
    flags = client.get(
        '/admin/flags?key=test-admin-key-only').get_json()['flags']
    assert flags['BRIEFING_UPGRADES_ALLOWLIST']['count'] == 1
    assert flags['BRIEFING_UPGRADES_ALLOWLIST']['effective'] is False


# ------------------------- /admin/add-event (manual event insert, 2026-07-18)

def _seed_add(temp_db):
    uid = temp_db.create_user('add@example.com', 'g-add-1', 'Add')
    temp_db.update_user(uid, onboarding_complete=1, is_active=1)
    temp_db.add_child(uid, 'Jack', school='X')
    temp_db.add_child(uid, 'Lucie', school='X')
    return uid


def test_add_event_dry_run_inserts_nothing(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid = _seed_add(temp_db)
    r = client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=Ramapo Spirit Day'
                   '&date=2026-07-23&child=jack,lucie')
    d = r.get_json()
    assert d['dry_run'] is True
    assert d['would_add']['child'] == 'Jack,Lucie'
    with temp_db._connection() as conn:
        n = conn.execute("SELECT count(*) FROM pending_events "
                         "WHERE user_id=?", (uid,)).fetchone()[0]
    assert n == 0


def test_add_event_execute_inserts_and_audits(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid = _seed_add(temp_db)
    r = client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=Ramapo Spirit Day'
                   '&date=2026-07-23&child=Jack,Lucie&execute=1')
    d = r.get_json()
    assert d['dry_run'] is False and d['inserted_id']
    with temp_db._connection() as conn:
        row = conn.execute("SELECT title, child_name, start_time FROM "
                           "pending_events WHERE user_id=?", (uid,)).fetchone()
        audit = conn.execute("SELECT count(*) FROM digest_quality_events "
                             "WHERE kind='admin_edit' AND user_id=?",
                             (uid,)).fetchone()[0]
    assert row[0] == 'Ramapo Spirit Day' and row[1] == 'Jack,Lucie'
    assert row[2].startswith('2026-07-23')
    assert audit == 1


def test_add_event_rejects_unregistered_kid(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    _seed_add(temp_db)
    r = client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=X&date=2026-07-23'
                   '&child=Spencer&execute=1')
    assert r.status_code == 400


def test_add_event_rejects_bad_date(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    _seed_add(temp_db)
    r = client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=X&date=July 23')
    assert r.status_code == 400


def test_add_event_empty_child_is_blank_not_family(client, temp_db, monkeypatch):
    """North star §7 / §11: empty child on a closure row is blank, never Family."""
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid = _seed_add(temp_db)
    r = client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=Labor%20Day%20closure'
                   '&date=2026-09-07&execute=1')
    d = r.get_json()
    assert d['dry_run'] is False and d['inserted_id']
    assert d['added']['child'] == ''
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT child_name, kid_write_source, source_sender "
            "FROM pending_events WHERE user_id=?", (uid,)).fetchone()
    assert row[0] in ('', None)
    assert row[1] == 'user'
    assert row[2] == 'admin manual add'


def test_add_event_explicit_family_still_family(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid = _seed_add(temp_db)
    r = client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=All-school%20picnic'
                   '&date=2026-09-10&child=family&execute=1')
    d = r.get_json()
    assert d['added']['child'] == 'Family'
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT child_name FROM pending_events WHERE user_id=?",
            (uid,)).fetchone()
    assert row[0] == 'Family'


def test_add_event_dedups_against_existing(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid = _seed_add(temp_db)
    for _ in range(2):
        client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=Ramapo Spirit Day'
                   '&date=2026-07-23&child=Jack,Lucie&execute=1')
    with temp_db._connection() as conn:
        n = conn.execute("SELECT count(*) FROM pending_events "
                         "WHERE user_id=?", (uid,)).fetchone()[0]
    assert n == 1


def test_add_event_dedup_stamps_inbox_twin_as_curated(client, temp_db, monkeypatch):
    """Same-day fuzzy fold must still mark the survivor as a person-checked
    row. kid_write_source='user' alone is not the floor."""
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid = _seed_add(temp_db)
    temp_db.add_pending_event(
        event_id='inbox-twin', title='Ramapo Spirit Day',
        start_time='2026-07-23', child_name='Jack,Lucie', user_id=uid,
        source_subject='Spirit Day next week!',
        source_sender='camp@ramapo.org', memory_type='durable')
    r = client.get('/admin/add-event?key=test-admin-key-only'
                   '&user=add@example.com&title=Ramapo Spirit Day'
                   '&date=2026-07-23&child=Jack,Lucie'
                   '&source_subject=Hand-curated%20for%20first%20briefing'
                   '&execute=1')
    d = r.get_json()
    assert d['dry_run'] is False
    with temp_db._connection() as conn:
        rows = conn.execute(
            "SELECT event_id, source_sender, source_subject, kid_write_source "
            "FROM pending_events WHERE user_id=?", (uid,)).fetchall()
    assert len(rows) == 1
    assert rows[0][1] == 'admin manual add'
    assert (rows[0][2] or '').startswith('Hand-curated')
    assert rows[0][3] == 'user'
    import curated_events as ce
    self_row = {
        'source_sender': rows[0][1],
        'source_subject': rows[0][2],
        'kid_write_source': rows[0][3],
    }
    assert ce.is_curated_row(self_row)


def test_enrollment_pill_registered_and_unchained(client, monkeypatch):
    """R10: registry absence reads as "unknown in production". ENROLLMENT_PILL
    is chained to nothing, so its effective state is its own."""
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('ENROLLMENT_PILL_ENABLED', '1')
    monkeypatch.delenv('PROGRAM_PREFIX_ENABLED', raising=False)
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    f = d['flags']['ENROLLMENT_PILL_ENABLED']
    assert f['set'] and f['on'] and f['effective']
    assert 'chained_to' not in f


def test_kill_switches_are_not_registered_as_feature_flags():
    """A flag whose CODE default is ON must be registered 'killsw', not 'bool'.

    Registering a kill switch as a feature flag INVERTS what /admin/flags
    reports: unset reads as OFF while the code treats unset as ON. That
    happened on 2026-07-30 with TEXT_DATE_AUTHORITY and produced a confident,
    wrong report that a live wrong-date correction was disabled. /admin/flags
    is the only sanctioned way to read prod flag state (R10), so an inverted
    entry is worse than a missing one.

    Decided from the env READ itself, in a tight window, not a loose context
    scan (the first version of this test used 800 chars and false-positived on
    two neighbouring functions):
      kill switch  -> env_flag(..., default_on=True)  |  v not in ('0', ...)
      feature flag -> env_flag(...)                   |  v in ('1', ...)
    """
    import re
    from pathlib import Path
    import web_server

    root = Path(web_server.__file__).parent
    sources = {}
    for p in root.glob('*.py'):
        if p.name.startswith('test_'):
            continue
        try:
            sources[p.name] = p.read_text()
        except Exception:
            pass

    offenders = []
    for flag, kind, _chain in web_server._KNOWN_FLAGS:
        if kind != 'bool':
            continue
        for fname, txt in sources.items():
            for m in re.finditer(
                    r"(env_flag\(\s*['\"]%s['\"][^)]*\)"
                    r"|os\.environ\.get\(\s*['\"]%s['\"])" % (
                        re.escape(flag), re.escape(flag)), txt):
                window = txt[m.start():m.start() + 260]
                if 'default_on=True' in window or "not in ('0'" in window \
                        or 'not in ("0"' in window:
                    offenders.append(f"{flag} (bool) reads as a kill switch in {fname}")

    assert not offenders, (
        "kill switches registered as feature flags — /admin/flags would report "
        "them INVERTED: " + "; ".join(sorted(set(offenders))))
