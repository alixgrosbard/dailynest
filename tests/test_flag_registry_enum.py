"""/admin/flags 'enum' kind — string switches reported truthfully (2026-08-02).

JUDGE_SWEEP_SCOPE decides whether the after-send judge sweep may hide stored
items for the founder cohort or for the WHOLE FLEET. It was not in
`_KNOWN_FLAGS` (a comment there said a string flag "is not registrable here"),
so /admin/flags — the surface CLAUDE.md names as the authority on live flag
state — could not report the scope of a pass that was measurably hiding 15-39
action items a day across 7-17 users. Same class as the judge running five
weeks unmonitored.

The rule this file pins: a three-state switch is NEVER reported as a bool, its
reported value comes from the OWNING MODULE's own resolver (not a second copy
of the semantics in web_server), an unknown raw value is never echoed, and the
kill switch that wins over the scope is expressed as a chain so the readout
answers "is the sweep hiding things for everyone right now?" on its own.

Reporting-only: judge_sweep behavior is pinned unchanged at the bottom.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import judge_sweep as js                                        # noqa: E402
import web_server                                               # noqa: E402

KEY = 'test-admin-key-only'
FOUNDER = 'alixgrosbard@gmail.com'
NON_FOUNDER = 'someone.else@example.com'


def _flags(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    return client.get(f'/admin/flags?key={KEY}').get_json()['flags']


# --------------------------------------------------------- registry integrity

def test_judge_sweep_scope_is_registered():
    """R10: registry absence reads as "unknown in production"."""
    reg = {name: kind for name, kind, _c in web_server._KNOWN_FLAGS}
    assert reg.get('JUDGE_SWEEP_SCOPE') == 'enum'


def test_every_enum_flag_has_a_resolver_and_vice_versa():
    enum_names = {n for n, k, _c in web_server._KNOWN_FLAGS if k == 'enum'}
    assert enum_names == set(web_server._ENUM_FLAGS)


def test_three_state_flags_are_not_registered_as_bools():
    """The guard for this whole class. A flag whose read branches on BOTH an
    off-value and a truthy value has three states, and reporting it as a bool
    hides one of them (DATE_PROVENANCE_ENABLED read `on: false` when unset,
    while the date strip was live for its allowlist). Sibling of
    test_kill_switches_are_not_registered_as_feature_flags in
    tests/test_admin_flags.py, which catches the two-state inversion.
    """
    import re
    from pathlib import Path

    root = Path(web_server.__file__).parent
    bools = {n for n, k, _c in web_server._KNOWN_FLAGS if k == 'bool'}
    offenders = []
    for p in root.glob('*.py'):
        if p.name.startswith('test_'):
            continue
        try:
            txt = p.read_text()
        except Exception:
            continue
        for flag in bools:
            for m in re.finditer(
                    r"os\.environ\.get\(\s*['\"]%s['\"]" % re.escape(flag),
                    txt):
                win = txt[m.start():m.start() + 400]
                off_branch = re.search(r"in \(['\"]0['\"], ?['\"]false['\"]",
                                       win)
                on_branch = re.search(r"in \(['\"]1['\"], ?['\"]true['\"]", win)
                if off_branch and on_branch:
                    offenders.append(f"{flag} in {p.name}")
    assert not offenders, (
        "three-state flags registered as 'bool' — /admin/flags cannot report "
        "the middle state: " + "; ".join(sorted(set(offenders))))


def test_enum_resolvers_point_at_real_callables():
    import importlib
    for name, (mod, fn, allowed, default, meaning) in \
            web_server._ENUM_FLAGS.items():
        assert callable(getattr(importlib.import_module(mod), fn)), name
        assert default in allowed, name
        assert meaning.strip(), name


# ------------------------------------------------------------- reported value

def test_scope_unset_reports_founder_not_a_bool(client, monkeypatch):
    monkeypatch.delenv('JUDGE_SWEEP_SCOPE', raising=False)
    f = _flags(client, monkeypatch)['JUDGE_SWEEP_SCOPE']
    assert f['set'] is False
    assert f['value'] == 'founder'
    assert f['effective_value'] == 'founder'
    assert f['default'] == 'founder'
    assert f['allowed'] == ['founder', 'fleet']
    # A three-state switch must never be papered over with a bool.
    assert 'on' not in f and 'effective' not in f


def test_scope_fleet_reports_fleet(client, monkeypatch):
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'fleet')
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    f = _flags(client, monkeypatch)['JUDGE_SWEEP_SCOPE']
    assert f['set'] is True
    assert f['value'] == 'fleet' and f['effective_value'] == 'fleet'


def test_scope_reports_every_allowed_value_as_the_code_resolves_it(
        client, monkeypatch):
    """Parity: the readout is the owning module's resolver, not a re-write."""
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    for raw in ('fleet', 'FLEET', ' fleet ', 'founder', '', 'banana'):
        monkeypatch.setenv('JUDGE_SWEEP_SCOPE', raw)
        f = _flags(client, monkeypatch)['JUDGE_SWEEP_SCOPE']
        assert f['value'] == js.sweep_scope(), raw


def test_unknown_scope_value_is_never_echoed(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'some-secret-looking-string')
    resp = client.get(f'/admin/flags?key={KEY}')
    body = resp.get_data(as_text=True)
    assert 'some-secret-looking-string' not in body
    f = resp.get_json()['flags']['JUDGE_SWEEP_SCOPE']
    # Unknown values fail open to the NARROW scope, exactly as the code does.
    assert f['set'] is True and f['value'] == 'founder'


# ------------------------------------------- the gate a reader has to resolve

def test_kill_switch_is_expressed_as_the_chain(client, monkeypatch):
    """DURABLE_JUDGMENT_ENABLED wins over the scope, so a killed sweep must
    not read as 'fleet' — that would say the sweep is hiding fleet-wide when
    it is hiding nothing."""
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'fleet')
    monkeypatch.setenv('DURABLE_JUDGMENT_ENABLED', 'off')
    f = _flags(client, monkeypatch)['JUDGE_SWEEP_SCOPE']
    assert f['chained_to'] == 'DURABLE_JUDGMENT_ENABLED'
    assert f['value'] == 'fleet'
    assert f['effective_value'] == 'none (killed by DURABLE_JUDGMENT_ENABLED)'
    # ...and that is the truth about behavior:
    assert js.sweep_enabled(FOUNDER) is False
    assert js.sweep_enabled(NON_FOUNDER) is False


def test_durable_judgment_reports_as_the_sweeps_kill_switch(client, monkeypatch):
    """Already registered; confirm it reports kill-switch semantics (unset =
    ON), because a 'bool' registration here would invert it."""
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    f = _flags(client, monkeypatch)['DURABLE_JUDGMENT_ENABLED']
    assert f == {'set': False, 'on': True, 'effective': True, 'default': 'on'}
    monkeypatch.setenv('DURABLE_JUDGMENT_ENABLED', '0')
    assert _flags(client, monkeypatch)['DURABLE_JUDGMENT_ENABLED'][
        'effective'] is False


def test_readout_answers_is_the_sweep_hiding_for_everyone(client, monkeypatch):
    """The whole point: scope + kill switch, read together, match sweep_enabled
    for a non-founder across all four combinations."""
    cases = [
        ('fleet', None, True),
        ('fleet', 'off', False),
        (None, None, False),
        (None, 'off', False),
    ]
    for scope, kill, expected_fleet_hiding in cases:
        if scope is None:
            monkeypatch.delenv('JUDGE_SWEEP_SCOPE', raising=False)
        else:
            monkeypatch.setenv('JUDGE_SWEEP_SCOPE', scope)
        if kill is None:
            monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
        else:
            monkeypatch.setenv('DURABLE_JUDGMENT_ENABLED', kill)
        f = _flags(client, monkeypatch)['JUDGE_SWEEP_SCOPE']
        reported = (f['effective_value'] == 'fleet')
        assert reported is expected_fleet_hiding is js.sweep_enabled(
            NON_FOUNDER), (scope, kill)


def test_resolver_failure_fails_open_to_an_error_string(client, monkeypatch):
    """A broken resolver must not 500 the one page we read prod state from."""
    monkeypatch.setitem(web_server._ENUM_FLAGS, 'JUDGE_SWEEP_SCOPE',
                        ('judge_sweep', 'no_such_function',
                         ('founder', 'fleet'), 'founder', 'x'))
    f = _flags(client, monkeypatch)['JUDGE_SWEEP_SCOPE']
    assert f['value'] is None and f['error'].startswith('unresolved:')


# -------------------------------------------------- behavior pin (unchanged)

def test_reporting_does_not_touch_sweep_behavior(client, monkeypatch):
    """Registration is READ-ONLY. Reading /admin/flags must not change the
    scope, the kill switch, or who the sweep is enabled for."""
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'fleet')
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    before = (js.sweep_scope(), js.sweep_enabled(FOUNDER),
              js.sweep_enabled(NON_FOUNDER), js.sweep_enabled(''),
              os.environ.get('JUDGE_SWEEP_SCOPE'))
    _flags(client, monkeypatch)
    _flags(client, monkeypatch)
    after = (js.sweep_scope(), js.sweep_enabled(FOUNDER),
             js.sweep_enabled(NON_FOUNDER), js.sweep_enabled(''),
             os.environ.get('JUDGE_SWEEP_SCOPE'))
    assert before == after == ('fleet', True, True, False, 'fleet')


def test_sweep_gate_semantics_unchanged(monkeypatch):
    """Same four assertions as tests/test_judge_sweep.py, restated here so a
    later edit to the registry that reached into judge_sweep goes red."""
    monkeypatch.delenv('JUDGE_SWEEP_SCOPE', raising=False)
    monkeypatch.delenv('DURABLE_JUDGMENT_ENABLED', raising=False)
    assert js.sweep_scope() == 'founder'
    assert js.sweep_enabled(FOUNDER) is True
    assert js.sweep_enabled(NON_FOUNDER) is False
    monkeypatch.setenv('JUDGE_SWEEP_SCOPE', 'fleet')
    assert js.sweep_enabled(NON_FOUNDER) is True
    monkeypatch.setenv('DURABLE_JUDGMENT_ENABLED', '0')
    assert js.sweep_enabled(FOUNDER) is False


# ------------------------- DATE_PROVENANCE_ENABLED: the same defect, in-place

def test_date_provenance_is_an_enum_not_a_bool(client, monkeypatch):
    """It was registered 'bool', so the unset default reported `on: false`
    while the guessed-date strip was running for DATE_PROVENANCE_ALLOWLIST.
    Three states, so it reports a value."""
    reg = {name: kind for name, kind, _c in web_server._KNOWN_FLAGS}
    assert reg['DATE_PROVENANCE_ENABLED'] == 'enum'
    monkeypatch.delenv('DATE_PROVENANCE_ENABLED', raising=False)
    f = _flags(client, monkeypatch)['DATE_PROVENANCE_ENABLED']
    assert f['value'] == 'allowlist' and f['default'] == 'allowlist'
    assert 'on' not in f


def test_date_provenance_scope_matches_the_real_gate(client, monkeypatch):
    """Parity against provenance_enabled() itself, for an allowlisted user and
    a stranger, in all three states."""
    import date_provenance as dp
    inside = sorted(dp.DATE_PROVENANCE_ALLOWLIST)[0]
    outside = 'nobody-at-all@example.com'
    for raw, expect, inside_on, outside_on in (
            ('off', 'off', False, False),
            ('0', 'off', False, False),
            ('1', 'fleet', True, True),
            ('yes', 'fleet', True, True),
            ('', 'allowlist', True, False),
            ('banana', 'allowlist', True, False)):
        monkeypatch.setenv('DATE_PROVENANCE_ENABLED', raw)
        assert dp.provenance_scope() == expect, raw
        assert dp.provenance_enabled(inside) is inside_on, raw
        assert dp.provenance_enabled(outside) is outside_on, raw
        f = _flags(client, monkeypatch)['DATE_PROVENANCE_ENABLED']
        assert f['value'] == expect, raw
    monkeypatch.delenv('DATE_PROVENANCE_ENABLED', raising=False)
    assert dp.provenance_scope() == 'allowlist'
    assert dp.provenance_enabled(inside) is True
    assert dp.provenance_enabled(outside) is False



def test_provenance_scope_cannot_drift_from_the_gate(client, monkeypatch):
    """DRIFT GUARD (2026-08-03). date_provenance.provenance_scope() re-parses
    DATE_PROVENANCE_ENABLED instead of sharing provenance_enabled()'s parse, so
    the two are two copies of one rule and can drift apart. The parity test
    above compares both against a HARDCODED table of six values, which means a
    token added to one function and not the other passes it: adding 'enabled'
    to provenance_enabled's truthy list leaves that test green while
    /admin/flags reports 'allowlist' for a value that actually enables the
    fleet.

    This one derives truth FROM the gate instead of from a table. A scope name
    is a CLAIM about what provenance_enabled() does for an allowlisted user and
    for a stranger; check the claim against the function, across the whole
    vocabulary an env var realistically holds. Any token either function learns
    (or forgets) alone shows up here.

    The durable fix is for provenance_scope() to be the single parser and
    provenance_enabled() to call it, but that edits a live gate; this pins the
    invariant meanwhile so the drift cannot ship silently."""
    import date_provenance as dp
    inside = sorted(dp.DATE_PROVENANCE_ALLOWLIST)[0]
    outside = 'nobody-at-all@example.com'
    # What each scope name PROMISES, as (allowlisted_user, stranger).
    PROMISE = {'off': (False, False),
               'fleet': (True, True),
               'allowlist': (True, False)}
    vocab = [None, '1', 'true', 'yes', 'on', 'ON', ' 1 ', 'TRUE', 'True',
             'enabled', 'enable', 'y', 't',
             '0', 'false', 'no', 'off', 'OFF', 'False', 'disabled', 'n',
             '', '  ', 'banana', '2', '-1', 'null']
    broken = []
    for raw in vocab:
        if raw is None:
            monkeypatch.delenv('DATE_PROVENANCE_ENABLED', raising=False)
        else:
            monkeypatch.setenv('DATE_PROVENANCE_ENABLED', raw)
        scope = dp.provenance_scope()
        assert scope in PROMISE, (raw, scope)
        actual = (dp.provenance_enabled(inside), dp.provenance_enabled(outside))
        if actual != PROMISE[scope]:
            broken.append((raw, scope, PROMISE[scope], actual))
        # and the endpoint must report the same scope the module resolved
        reported = _flags(client, monkeypatch)['DATE_PROVENANCE_ENABLED']
        assert reported['value'] == scope, (raw, scope, reported)
    monkeypatch.delenv('DATE_PROVENANCE_ENABLED', raising=False)
    assert not broken, (
        'provenance_scope() and provenance_enabled() disagree -- they are two '
        'copies of one parse and one of them has drifted. '
        '(env, scope_said, scope_promises(inside,outside), gate_actually) = '
        + repr(broken))


def test_same_fact_judge_is_an_enum_not_a_bool(client, monkeypatch):
    """Unset means the pilot accounts, not off. A bool registration hid
    that middle state: /admin/flags said off while the founder's letter
    was on."""
    import same_fact_judge as sfj
    reg = {name: kind for name, kind, _c in web_server._KNOWN_FLAGS}
    assert reg['SAME_FACT_JUDGE_ENABLED'] == 'enum'
    monkeypatch.delenv('SAME_FACT_JUDGE_ENABLED', raising=False)
    f = _flags(client, monkeypatch)['SAME_FACT_JUDGE_ENABLED']
    assert f['value'] == 'fleet' and f['default'] == 'fleet'
    assert f['allowed'] == ['off', 'pilot', 'fleet']
    assert 'on' not in f
    for raw, expect in (
            ('0', 'off'), ('off', 'off'), ('false', 'off'),
            ('1', 'fleet'), ('on', 'fleet'), ('yes', 'fleet'),
            ('true', 'fleet'),
            ('', 'fleet'), ('pilot', 'pilot'), ('banana', 'pilot')):
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', raw)
        assert sfj.scope() == expect, raw
        reported = _flags(client, monkeypatch)['SAME_FACT_JUDGE_ENABLED']
        assert reported['value'] == expect, raw
        assert 'on' not in reported


def test_same_fact_unknown_value_is_never_echoed(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', 'some-secret-looking-string')
    resp = client.get(f'/admin/flags?key={KEY}')
    assert 'some-secret-looking-string' not in resp.get_data(as_text=True)
    f = resp.get_json()['flags']['SAME_FACT_JUDGE_ENABLED']
    assert f['set'] is True and f['value'] == 'pilot'


# ------------------------------------- newly registered content-hiding flags

def test_newly_registered_flags_report_their_code_semantics(client, monkeypatch):
    """Each of these was live and unreadable at /admin/flags. Spot-check that
    the registered KIND matches the call site (a kind mismatch inverts the
    readout, which is worse than a missing entry)."""
    import digest_safety_gate
    import entitlement
    import drip_scheduler
    import radar_critic_sweep

    monkeypatch.delenv('DIGESTS_PAUSED', raising=False)
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    monkeypatch.delenv('CRM_EMAILS_PAUSED', raising=False)
    monkeypatch.delenv('CRITIC_SWEEP_ENABLED', raising=False)
    f = _flags(client, monkeypatch)

    # default-OFF bools
    assert f['DIGESTS_PAUSED']['on'] is digest_safety_gate.digests_paused()
    assert f['DIGESTS_PAUSED']['on'] is False
    assert f['ENTITLEMENT_ENFORCEMENT_ENABLED']['on'] is \
        entitlement.enforcement_enabled()
    # kill switches (unset = ON)
    assert f['CRM_EMAILS_PAUSED']['on'] is drip_scheduler.crm_emails_paused()
    assert f['CRM_EMAILS_PAUSED']['on'] is True
    assert f['CRITIC_SWEEP_ENABLED']['default'] == 'on'
    assert radar_critic_sweep.sweep_enabled(FOUNDER) is True

    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '0')
    monkeypatch.setenv('CRITIC_SWEEP_ENABLED', 'off')
    f = _flags(client, monkeypatch)
    assert f['DIGESTS_PAUSED']['on'] is digest_safety_gate.digests_paused() is True
    assert f['CRM_EMAILS_PAUSED']['on'] is drip_scheduler.crm_emails_paused() \
        is False
    assert f['CRITIC_SWEEP_ENABLED']['effective'] is False
    assert radar_critic_sweep.sweep_enabled(FOUNDER) is False


def test_item_identity_is_an_enum_not_a_bool(client, monkeypatch):
    """One permanent ID per item: unset means the pilot accounts, not off."""
    import item_identity as ii
    reg = {name: kind for name, kind, _c in web_server._KNOWN_FLAGS}
    assert reg['ITEM_IDENTITY_ENABLED'] == 'enum'
    monkeypatch.delenv('ITEM_IDENTITY_ENABLED', raising=False)
    f = _flags(client, monkeypatch)['ITEM_IDENTITY_ENABLED']
    assert f['value'] == 'pilot' and f['default'] == 'pilot'
    assert f['allowed'] == ['off', 'pilot', 'fleet']
    for raw, expect in (('0', 'off'), ('1', 'fleet'), ('', 'pilot'),
                        ('banana', 'pilot')):
        monkeypatch.setenv('ITEM_IDENTITY_ENABLED', raw)
        assert ii.scope() == expect, raw
        assert _flags(client, monkeypatch)['ITEM_IDENTITY_ENABLED']['value'] == expect
