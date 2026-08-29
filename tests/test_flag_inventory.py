"""The switch inventory is a measurement. It must not lie the way the first
scan did.

A scan that looked only for os.environ.get reported 71 dead switches;
nearly all were wrong because helpers (env_flag, _lk_on, _env_int) also
read them. This file pins that the inventory counts a quoted name, and
that a helper read is not reported dead.
"""
import os
import sys
import textwrap

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scripts.flag_inventory as inv  # noqa: E402


def test_registry_parse_finds_real_flags():
    flags = inv.parse_registry()
    names = {f['name'] for f in flags}
    assert len(flags) > 200
    assert 'FIRST_DAY_CONSERVE' in names
    kinds = {f['kind'] for f in flags}
    assert kinds <= {'bool', 'killsw', 'int', 'enum'}
    # Each row has exactly those kinds — no blank / guessed kind.
    assert all(f['kind'] in kinds for f in flags)


def test_comment_sunset_sticks_to_the_next_flag():
    src = textwrap.dedent("""\
        _KNOWN_FLAGS = (
            # SUNSET: retire once ON two clean weeks.
            ('DEDUP_SCOPE_ASYMMETRY_GUARD', 'bool', None),
            ('NO_COMMENT_FLAG', 'bool', None),
        )
        """)
    flags = {f['name']: f for f in inv.parse_registry(src)}
    assert flags['DEDUP_SCOPE_ASYMMETRY_GUARD']['sunset_in_registry'].startswith(
        'retire once ON two clean weeks')
    assert flags['NO_COMMENT_FLAG']['sunset_in_registry'] == ''


def test_helper_read_is_not_dead(tmp_path):
    """The false-71 class: env_flag('X') must count as a read."""
    (tmp_path / 'web_server.py').write_text(textwrap.dedent("""\
        _KNOWN_FLAGS = (
            ('HELPER_READ_FLAG', 'bool', None),
            ('GET_READ_FLAG', 'bool', None),
            ('NOWHERE_FLAG', 'bool', None),
        )
        """))
    (tmp_path / 'gate.py').write_text(
        "from user_config import env_flag\n"
        "def on():\n"
        "    return env_flag('HELPER_READ_FLAG', default_on=False)\n"
    )
    (tmp_path / 'other.py').write_text(
        "import os\n"
        "def on():\n"
        "    return os.environ.get('GET_READ_FLAG')\n"
    )
    src = (tmp_path / 'web_server.py').read_text()
    flags = inv.parse_registry(src)
    sources = inv.python_sources(str(tmp_path), src)
    inv.attach_reads(flags, sources)
    by = {f['name']: f for f in flags}
    assert by['HELPER_READ_FLAG']['any_read'] is True
    assert by['GET_READ_FLAG']['any_read'] is True
    assert by['NOWHERE_FLAG']['any_read'] is False


def test_os_environ_get_only_scan_would_miss_helper(tmp_path):
    """Pin the lesson: looking only for os.environ.get is how you invent
    71 dead switches."""
    (tmp_path / 'web_server.py').write_text(textwrap.dedent("""\
        _KNOWN_FLAGS = (
            ('HELPER_READ_FLAG', 'bool', None),
        )
        """))
    (tmp_path / 'gate.py').write_text(
        "from user_config import env_flag\n"
        "def on():\n"
        "    return env_flag('HELPER_READ_FLAG')\n"
    )
    src = (tmp_path / 'web_server.py').read_text()
    text = (tmp_path / 'gate.py').read_text()
    needle_get = "os.environ.get(" + repr('HELPER_READ_FLAG')
    assert needle_get not in text
    assert "'HELPER_READ_FLAG'" in text
    flags = inv.parse_registry(src)
    sources = inv.python_sources(str(tmp_path), src)
    inv.attach_reads(flags, sources)
    assert flags[0]['any_read'] is True


def test_wave_dead_row_beats_everything():
    f = {
        'name': 'ZZ_DEAD',
        'kind': 'bool',
        'any_read': False,
        'product_reads': [],
        'in_flip_plan': False,
        'prod_bucket': 'bool_flipped_on',
        'has_sunset': True,
        'parent_could_notice': True,
    }
    wave, label = inv.wave_for(f)
    assert wave == 0 and label == 'dead_row'


def test_wave_dark_never_on():
    f = {
        'name': 'DARK_FLAG',
        'kind': 'bool',
        'any_read': True,
        'product_reads': ['main.py'],
        'in_flip_plan': False,
        'prod_bucket': 'bool_dark',
        'has_sunset': False,
        'parent_could_notice': True,
    }
    wave, label = inv.wave_for(f)
    assert wave == 1 and label == 'dark_never_on'


def test_wave_flip_plan_protects_a_dark_flag():
    f = {
        'name': 'CHECK_ROW_EVIDENCE',
        'kind': 'bool',
        'any_read': True,
        'product_reads': ['oneshot_digest.py'],
        'in_flip_plan': True,
        'prod_bucket': 'bool_dark',
        'has_sunset': True,
        'parent_could_notice': True,
    }
    wave, label = inv.wave_for(f)
    assert wave == 8 and label == 'waiting_in_flip_plan'


def test_on_in_prod_is_not_a_delete():
    """A switch that is ON cannot fall into wave 0/1 just because it has a
    sunset. Making it permanent is a real change."""
    f = {
        'name': 'AUTOFIX_TRUNCATION_HARD_ONLY',
        'kind': 'bool',
        'any_read': True,
        'product_reads': ['digest_sender.py'],
        'in_flip_plan': False,
        'prod_bucket': 'bool_flipped_on',
        'has_sunset': True,
        'parent_could_notice': True,
    }
    wave, label = inv.wave_for(f)
    assert wave == 4 and label == 'on_in_prod_has_sunset'


def test_script_only_is_not_dead():
    f = {
        'name': 'BACKFILL_TITLE_PARITY',
        'kind': 'bool',
        'any_read': True,
        'product_reads': [],
        'reads': {'script': ['scripts/backfill.py'], 'test': [],
                  'letter': [], 'crm': [], 'other': []},
        'in_flip_plan': False,
        'prod_bucket': 'bool_dark',
        'has_sunset': False,
        'parent_could_notice': False,
    }
    wave, label = inv.wave_for(f)
    assert wave == 6 and label == 'ops_script_only'


def test_full_build_against_the_repo():
    flags = inv.build()
    names = {f['name'] for f in flags}
    assert 'FIRST_DAY_CONSERVE' in names
    assert len(flags) > 200
    # Every flag got a wave.
    assert all('wave_label' in f for f in flags)
    # Without a prod dump, we do not invent on/off.
    assert all(f['prod_bucket'] == 'unmeasured' for f in flags)


def test_prod_dump_requires_a_note_describing_this_run(tmp_path):
    """The bug this pins: an earlier version hardcoded 'read on 28 Aug
    2026, after health matched 5e4d1f46' as the provenance note for EVERY
    --prod run, so a later regeneration with a different live dump still
    claimed the same date and commit. --prod without --prod-note must
    refuse to run rather than silently mislabel a new dump with stale
    provenance."""
    prod_path = tmp_path / 'prod.json'
    prod_path.write_text('{"flags": {}}')
    with pytest.raises(SystemExit):
        inv.main(['--prod', str(prod_path)])


# ---- 2026-08-28 review (Codex): comments/tests counted as reads, module
# reachability was never checked, KNOWN_INERT had no expiry, and there was
# no reverse scan for an unregistered switch. ----

def test_comment_only_mention_is_not_a_read(tmp_path):
    """A flag whose last real read was deleted but survives in a comment
    or docstring paragraph must not count as read."""
    (tmp_path / 'web_server.py').write_text(textwrap.dedent("""\
        _KNOWN_FLAGS = (
            ('COMMENT_ONLY_FLAG', 'bool', None),
        )
        """))
    (tmp_path / 'gate.py').write_text(textwrap.dedent("""\
        # COMMENT_ONLY_FLAG used to gate this. Retired, read deleted.
        def on():
            return False
        """))
    src = (tmp_path / 'web_server.py').read_text()
    flags = inv.parse_registry(src)
    sources = inv.python_sources(str(tmp_path), src)
    reachable = inv.reachable_modules(sources, str(tmp_path))
    inv.attach_reads(flags, sources, reachable)
    by = {f['name']: f for f in flags}
    assert by['COMMENT_ONLY_FLAG']['any_read'] is False


def test_orphan_module_read_is_not_treated_as_live(tmp_path):
    """The concrete miss from the review: WRONG_HIDE_AUDIT_ENABLED is read
    by real code inside wrong_hide_audit.py, but nothing imports that
    module from web_server.py, main.py, or a cron_*.py entry point.
    Setting the flag in Render runs nothing — same as a dead row, one hop
    further away."""
    (tmp_path / 'web_server.py').write_text(textwrap.dedent("""\
        _KNOWN_FLAGS = (
            ('ORPHAN_FLAG', 'bool', None),
        )
        import os
        """))
    (tmp_path / 'orphan_module.py').write_text(textwrap.dedent("""\
        import os
        def on():
            return os.environ.get('ORPHAN_FLAG')
        """))
    src = (tmp_path / 'web_server.py').read_text()
    flags = inv.parse_registry(src)
    sources = inv.python_sources(str(tmp_path), src)
    reachable = inv.reachable_modules(sources, str(tmp_path))
    assert 'orphan_module' not in reachable
    inv.attach_reads(flags, sources, reachable)
    by = {f['name']: f for f in flags}
    assert by['ORPHAN_FLAG']['any_read'] is True  # a real read exists...
    assert not by['ORPHAN_FLAG']['product_reads']  # ...but not a live one
    wave, label = inv.wave_for(by['ORPHAN_FLAG'])
    assert (wave, label) == (0, 'orphan_module_only')


def test_reachable_module_read_still_counts_as_live(tmp_path):
    """The other half of the same check: a flag read inside a module
    web_server.py actually imports must NOT be demoted."""
    (tmp_path / 'web_server.py').write_text(textwrap.dedent("""\
        import wired_module
        _KNOWN_FLAGS = (
            ('WIRED_FLAG', 'bool', None),
        )
        """))
    (tmp_path / 'wired_module.py').write_text(textwrap.dedent("""\
        import os
        def on():
            return os.environ.get('WIRED_FLAG')
        """))
    src = (tmp_path / 'web_server.py').read_text()
    flags = inv.parse_registry(src)
    sources = inv.python_sources(str(tmp_path), src)
    reachable = inv.reachable_modules(sources, str(tmp_path))
    assert 'wired_module' in reachable
    inv.attach_reads(flags, sources, reachable)
    by = {f['name']: f for f in flags}
    assert by['WIRED_FLAG']['product_reads'] == ['wired_module.py']


def test_migration_only_read_is_its_own_bucket(tmp_path):
    """A name mentioned only inside migrations/*.py (often just a
    docstring note about a flag a real script reads) must not be silently
    folded into ordinary 'other' prod-code reads."""
    (tmp_path / 'web_server.py').write_text(textwrap.dedent("""\
        _KNOWN_FLAGS = (
            ('MIGRATION_MENTIONED_FLAG', 'bool', None),
        )
        """))
    (tmp_path / 'migrations').mkdir()
    (tmp_path / 'migrations' / '0001_note.py').write_text(
        '"""applied under the \'MIGRATION_MENTIONED_FLAG\' flag."""\n')
    src = (tmp_path / 'web_server.py').read_text()
    flags = inv.parse_registry(src)
    sources = inv.python_sources(str(tmp_path), src)
    reachable = inv.reachable_modules(sources, str(tmp_path))
    inv.attach_reads(flags, sources, reachable)
    by = {f['name']: f for f in flags}
    assert by['MIGRATION_MENTIONED_FLAG']['reads']['migration'] == [
        'migrations/0001_note.py']
    assert not by['MIGRATION_MENTIONED_FLAG']['product_reads']
    wave, label = inv.wave_for(by['MIGRATION_MENTIONED_FLAG'])
    assert (wave, label) == (6, 'migration_only')


def test_known_inert_requires_owner_reason_condition_and_expiry():
    problems = inv._validate_known_inert()
    assert problems == [], (
        'KNOWN_INERT entries must carry owner/reason/removal_condition/'
        f'expiry and an unexpired date: {problems}')


def test_known_inert_missing_field_is_caught():
    saved = dict(inv.KNOWN_INERT)
    try:
        inv.KNOWN_INERT['_TEST_INCOMPLETE'] = {'reason': 'because'}
        problems = inv._validate_known_inert()
        assert any('_TEST_INCOMPLETE' in p for p in problems)
    finally:
        inv.KNOWN_INERT.clear()
        inv.KNOWN_INERT.update(saved)


def test_known_inert_expired_entry_is_caught():
    saved = dict(inv.KNOWN_INERT)
    try:
        inv.KNOWN_INERT['_TEST_EXPIRED'] = {
            'reason': 'x', 'owner': 'x', 'removal_condition': 'x',
            'expiry': '2020-01-01', 'issue': None,
        }
        problems = inv._validate_known_inert()
        assert any('expired' in p for p in problems)
    finally:
        inv.KNOWN_INERT.clear()
        inv.KNOWN_INERT.update(saved)


def test_reverse_scan_finds_an_unregistered_name(tmp_path):
    (tmp_path / 'web_server.py').write_text(textwrap.dedent("""\
        _KNOWN_FLAGS = (
            ('REGISTERED_FLAG', 'bool', None),
        )
        """))
    (tmp_path / 'gate.py').write_text(textwrap.dedent("""\
        import os
        def a():
            return os.environ.get('REGISTERED_FLAG')
        def b():
            return os.environ.get('SNUCK_IN_UNREGISTERED')
        """))
    src = (tmp_path / 'web_server.py').read_text()
    flags = inv.parse_registry(src)
    sources = inv.python_sources(str(tmp_path), src)
    names = {f['name'] for f in flags}
    found = inv.unregistered_env_reads(sources, names)
    assert 'SNUCK_IN_UNREGISTERED' in found
    assert 'REGISTERED_FLAG' not in found


def test_reverse_scan_respects_the_config_key_exception_list(tmp_path):
    (tmp_path / 'web_server.py').write_text(
        "_KNOWN_FLAGS = (\n)\n")
    (tmp_path / 'gate.py').write_text(textwrap.dedent("""\
        import os
        def a():
            return os.environ.get('ADMIN_KEY')
        """))
    src = (tmp_path / 'web_server.py').read_text()
    sources = inv.python_sources(str(tmp_path), src)
    found = inv.unregistered_env_reads(sources, set())
    assert 'ADMIN_KEY' not in found  # a secret, not a feature flag


def test_reverse_scan_against_the_real_repo_finds_known_gaps():
    """Confirms the reverse scan is wired to the real repo and finds real,
    previously-invisible gaps — not just its own unit-test fixtures. Pins
    a specific one named in the 2026-08-28 review rather than asserting a
    brittle exact count."""
    flags = inv.parse_registry()
    names = {f['name'] for f in flags}
    src = open(os.path.join(inv._ROOT, 'web_server.py'),
               errors='ignore').read()
    sources = inv.python_sources(inv._ROOT, src)
    found = inv.unregistered_env_reads(sources, names)
    assert len(found) > 50
    assert 'CIVIC_CONTENT_FILTER' in found
