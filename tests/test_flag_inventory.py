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
