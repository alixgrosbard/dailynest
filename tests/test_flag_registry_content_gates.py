"""THE REGISTRY MUST NOT LIE ABOUT A CONTENT GATE (2026-08-03).

Follow-up to the 2026-08-02 registry audit. Six flags that hide, drop or
demote customer content were still unregistered, so `/admin/flags` -- the
surface CLAUDE.md names as THE authority on live flag state -- could not
report them, and absence there reads as "off" to anyone who does not know
better.

The sharper finding is the one this file exists to pin. FAMILY_NOISE_FILTER
and FAMILY_NOISE_LLM were registered 'killsw' on the reasoning "default ON in
main.py". That reasoning holds only for canonical values. Their read is a
THIRD idiom, present nowhere else in the registry:

    os.environ.get('FAMILY_NOISE_FILTER', '1').strip().lower() in TRUTHY

The default lives in the `.get()` (unset reads '1', so ON), but the comparison
is the default-OFF truthy list (so '', '  ', 'garbage', '2', 'enabled' are
OFF). 'killsw' reports `raw not in OFFISH`, which called every one of those
values ON. Measured before the fix: 5 of 16 inputs misreported, every single
one claiming a content filter was RUNNING while it was OFF. That is the worst
direction for this class of error -- it is exactly the state where an operator
who fat-fingered a Render value most needs to be told the truth.

The fix is structural rather than a better guess at a kind: the gate moved
into family_filters (one home, parse unchanged), main.py calls it, and the
registry resolves it via the existing 'enum' machinery by CALLING that gate.
A registry that calls the real gate cannot drift from it.

WHAT THIS PINS:
  1. Every flag registered here reports what its REAL gate returns, across the
     whole value vocabulary including empty and garbage. This is the test that
     would have caught the killsw bug, and it is written per-flag-generic so
     it catches the next one too.
  2. The main.py refactor is behavior-preserving, proved against a frozen copy
     of the original inline expression.
  3. The parse has exactly ONE home. main.py must not re-inline it.
  4. No raw env value is ever echoed.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import web_server


# The full vocabulary a Render env var can realistically hold, including the
# operator-error shapes ('' from a cleared box, a typo, a stray digit).
VALUES = [None, '1', 'true', 'yes', 'on', 'ON', ' 1 ', 'TRUE',
          '0', 'false', 'no', 'off', 'OFF',
          '', '  ', 'garbage', '2', 'enabled', 'true ', 'y']


def _real_gate(name):
    """The REAL gate for a flag, imported from its owning module. Never a copy
    of the semantics -- that is the bug this file guards against."""
    if name == 'FAMILY_NOISE_FILTER':
        import family_filters
        return family_filters.family_noise_filter_enabled
    if name == 'FAMILY_NOISE_LLM':
        import family_filters
        return family_filters.family_noise_llm_enabled
    if name == 'LEARNED_MARKETING_ENABLED':
        import attribution_rules
        return attribution_rules.learned_marketing_enabled
    if name == 'CAMP_MARKETING_GUARD':
        import smart_scanner
        return smart_scanner._camp_marketing_guard_enabled
    if name == 'COMMUNITY_SCHOOL_DEMOTE':
        import attribution_rules
        return attribution_rules._community_demote_enabled
    if name == 'GRADE_AGE_VETO_ENABLED':
        import grade_utils
        return grade_utils._age_band_veto_enabled
    if name == 'LOGISTICS_FOLD_DISABLED':
        # No gate function: six identical inline reads in digest_sender. The
        # expression is reproduced here ONLY because there is nothing to call;
        # test_logistics_inline_reads_are_all_identical pins that the six sites
        # still match this shape, so the copy cannot go stale silently.
        return lambda: (os.environ.get('LOGISTICS_FOLD_DISABLED') or '') \
            .strip().lower() in ('1', 'true', 'yes', 'on')
    raise AssertionError('no real gate wired for ' + name)


CONTENT_GATES = [
    'FAMILY_NOISE_FILTER', 'FAMILY_NOISE_LLM', 'LEARNED_MARKETING_ENABLED',
    'CAMP_MARKETING_GUARD', 'COMMUNITY_SCHOOL_DEMOTE',
    'GRADE_AGE_VETO_ENABLED', 'LOGISTICS_FOLD_DISABLED',
]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-key-content-gates')
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _flags(client):
    r = client.get('/admin/flags?key=test-key-content-gates')
    assert r.status_code == 200
    return r.get_json()['flags']


def _reported_on(entry, kind):
    """Normalize both registry kinds to a bool so one parity test covers all."""
    if kind == 'enum':
        assert 'on' not in entry and 'effective' not in entry, (
            'an enum flag must not report an on/off bool')
        return entry.get('value') == 'on'
    return bool(entry.get('on'))


# --------------------------------------------------------------------------- #
# 1 — every registered content gate is registered at all
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize('name', CONTENT_GATES)
def test_content_gate_is_registered(name):
    reg = {n: k for n, k, _c in web_server._KNOWN_FLAGS}
    assert name in reg, (
        f'{name} hides/drops/demotes customer content and is unregistered. '
        '/admin/flags is the authority CLAUDE.md points sessions at; absence '
        'there reads as "off".')


# --------------------------------------------------------------------------- #
# 2 — THE PARITY TEST. Reported state == what the real gate returns.
#     This is the one that would have caught the killsw bug.
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize('name', CONTENT_GATES)
def test_reported_state_matches_the_real_gate_for_every_value(
        client, monkeypatch, name):
    kind = {n: k for n, k, _c in web_server._KNOWN_FLAGS}[name]
    gate = _real_gate(name)
    mismatches = []
    for v in VALUES:
        if v is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, v)
        entry = _flags(client)[name]
        truth = bool(gate())
        if _reported_on(entry, kind) != truth:
            mismatches.append((v, _reported_on(entry, kind), truth))
    assert not mismatches, (
        f'{name} is registered {kind!r}, which misreports its live state for '
        f'{len(mismatches)} of {len(VALUES)} values (env, reported, real): '
        f'{mismatches}. A kind is not a label, it is a claim about semantics.')


def test_the_family_noise_pair_is_not_a_bool_or_a_killswitch():
    """Regression pin for the specific bug. Neither two-state kind models the
    `.get(name, '1')` + truthy-comparison idiom: 'bool' reports OFF while the
    guard runs, 'killsw' reports ON while it does not."""
    reg = {n: k for n, k, _c in web_server._KNOWN_FLAGS}
    for name in ('FAMILY_NOISE_FILTER', 'FAMILY_NOISE_LLM'):
        assert reg[name] == 'enum', (
            f"{name} reads `os.environ.get(name, '1').strip().lower() in "
            "TRUTHY`. 'killsw' called '', '  ', 'garbage' and '2' ON while "
            "the guard was OFF; 'bool' calls the unset default OFF while it "
            "is ON. Resolve it by calling the real gate instead.")


# --------------------------------------------------------------------------- #
# 3 — the main.py refactor did not move the gate
# --------------------------------------------------------------------------- #

def _frozen_original(name):
    """The expression exactly as it stood inline in main.py before the
    extraction. Frozen on purpose: if the extracted gate ever drifts from it,
    that is a behavior change to a live content filter and must be deliberate."""
    return os.environ.get(name, '1').strip().lower() in ('1', 'true', 'yes', 'on')


@pytest.mark.parametrize('name,fn_name', [
    ('FAMILY_NOISE_FILTER', 'family_noise_filter_enabled'),
    ('FAMILY_NOISE_LLM', 'family_noise_llm_enabled'),
])
def test_extracted_gate_is_byte_equal_to_the_inline_original(
        monkeypatch, name, fn_name):
    import family_filters
    fn = getattr(family_filters, fn_name)
    for v in VALUES:
        if v is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, v)
        assert fn() == _frozen_original(name), (
            f'{fn_name} diverges from the pre-extraction expression at {v!r}. '
            'The extraction was supposed to change nothing.')


def test_main_does_not_re_inline_the_parse():
    """ONE home. A second copy is how a registry starts lying again."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    body = open(os.path.join(root, 'main.py'), encoding='utf-8').read()
    for name in ('FAMILY_NOISE_FILTER', 'FAMILY_NOISE_LLM'):
        assert f"environ.get('{name}'" not in body, (
            f'main.py re-inlines the {name} parse. It must call the gate in '
            'family_filters so /admin/flags cannot drift from it.')
    assert 'family_noise_filter_enabled()' in body
    assert 'family_noise_llm_enabled()' in body


def test_logistics_inline_reads_are_all_identical():
    """LOGISTICS_FOLD_DISABLED has no gate function, so the parity test above
    reproduces its expression. Pin that every real call site still matches that
    shape, so the reproduction cannot go stale without a red test."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    body = open(os.path.join(root, 'digest_sender.py'), encoding='utf-8').read()
    # Strip whitespace entirely: the six sites are wrapped differently, and
    # only the token sequence matters.
    flat = ''.join(body.split())
    sites = flat.count("environ.get('LOGISTICS_FOLD_DISABLED')")
    shaped = flat.count(
        "environ.get('LOGISTICS_FOLD_DISABLED')or'').strip().lower()"
        "in('1','true','yes','on')")
    assert sites >= 1, 'no call sites found -- did the flag get renamed?'
    assert shaped == sites, (
        f'{sites} call sites but only {shaped} match the expression _real_gate '
        'reproduces. Update _real_gate to match, or give the flag a real gate '
        'function and resolve through it like the family-noise pair.')


# --------------------------------------------------------------------------- #
# 4 — the enum additions obey the enum contract
# --------------------------------------------------------------------------- #

def test_new_enum_entries_point_at_real_callables():
    import importlib
    for name in ('FAMILY_NOISE_FILTER', 'FAMILY_NOISE_LLM'):
        mod, fn, allowed, default, meaning = web_server._ENUM_FLAGS[name]
        assert callable(getattr(importlib.import_module(mod), fn)), name
        assert default in allowed, name
        assert meaning.strip(), name


@pytest.mark.parametrize('name', ['FAMILY_NOISE_FILTER', 'FAMILY_NOISE_LLM'])
def test_no_raw_value_is_ever_echoed(client, monkeypatch, name):
    sentinel = 'sk-CONTENTGATE-SECRET-9Z'
    monkeypatch.setenv(name, sentinel)
    body = client.get(
        '/admin/flags?key=test-key-content-gates').get_data(as_text=True)
    assert sentinel not in body
    entry = _flags(client)[name]
    assert entry['value'] in ('on', 'off') or entry.get('error')


@pytest.mark.parametrize('filt,llm,expected', [
    # parent ON -> the child reports its OWN resolved value
    (None, None, 'on'), (None, '1', 'on'), (None, 'off', 'off'),
    ('1', None, 'on'), ('1', '1', 'on'), ('1', 'off', 'off'),
    ('on', '1', 'on'),
    # parent OFF -> killed, whatever the child says
    ('off', None, 'killed'), ('off', '1', 'killed'), ('off', 'off', 'killed'),
    ('0', '1', 'killed'), ('false', '1', 'killed'),
    # parent is OFF for a garbage value too (that is the whole bug)
    ('garbage', '1', 'killed'), ('', '1', 'killed'), ('2', '1', 'killed'),
])
def test_llm_chain_reports_the_parent_truthfully(
        client, monkeypatch, filt, llm, expected):
    """FAMILY_NOISE_LLM only runs inside the guard, so it must read as killed
    when the guard is off AND as live when it is on.

    THIS IS THE FIRST ENUM CHAINED TO AN ENUM. The chain pass used to read
    `state[parent]['effective']`, which only bool/killsw entries set, so an
    enum parent resolved to None and every child reported "none (killed by
    ...)" even with the parent fully on. An earlier version of this test only
    covered the parent-OFF rows and passed for the wrong reason; the parent-ON
    rows are the ones that matter."""
    for k, v in (('FAMILY_NOISE_FILTER', filt), ('FAMILY_NOISE_LLM', llm)):
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    e = _flags(client)['FAMILY_NOISE_LLM']
    assert e['chained_to'] == 'FAMILY_NOISE_FILTER'
    got = e['effective_value'] or ''
    if expected == 'killed':
        assert got.startswith('none (killed by FAMILY_NOISE_FILTER'), (
            f'filter={filt!r} llm={llm!r}: expected killed, got {got!r}')
    else:
        assert got == expected, (
            f'filter={filt!r} llm={llm!r}: expected {expected!r}, got {got!r}. '
            'An enum parent that is ON must not read as killing its child.')


def test_a_chained_bool_under_an_enum_parent_also_resolves(client, monkeypatch):
    """The same helper serves bool children. Pinned so a future bool chained to
    an enum does not silently read effective=false."""
    entry = _flags(client)['FAMILY_NOISE_LLM']
    assert 'effective' not in entry     # enum children never carry the bool
    assert web_server._flag_parent_effective({'effective': True}) is True
    assert web_server._flag_parent_effective({'effective': False}) is False
    assert web_server._flag_parent_effective({'effective_value': 'on'}) is True
    assert web_server._flag_parent_effective({'effective_value': 'off'}) is False
    assert web_server._flag_parent_effective(
        {'effective_value': 'none (killed by X)'}) is False
    # unresolved parent must NOT be claimed live
    assert web_server._flag_parent_effective({'effective_value': None}) is False
    assert web_server._flag_parent_effective({}) is False
