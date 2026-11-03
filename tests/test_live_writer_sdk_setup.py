"""The paid-model gate must use the installed SDK; these checks never send a request."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _check_startup(script, *, live):
    env = os.environ.copy()
    env['LETTER_FACTS_LIVE_WRITER'] = '1' if live else '0'
    # This startup check must not provision a Postgres suite database.
    env['PG_SUITE_URL'] = ''
    result = subprocess.run([sys.executable, '-c', script], cwd=ROOT,
                            env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('live', [False, True])
def test_conftest_uses_real_sdk_only_for_live_writer(live):
    _check_startup('''
import os
import runpy
import types
from unittest.mock import MagicMock
runpy.run_path('tests/conftest.py')
import anthropic
if os.environ['LETTER_FACTS_LIVE_WRITER'] == '1':
    assert isinstance(anthropic, types.ModuleType)
    client = anthropic.Anthropic(api_key='test-no-network-request')
    assert not isinstance(client, MagicMock)
    client.close()
else:
    assert isinstance(anthropic, MagicMock)
''', live=live)


def test_live_writer_fails_clearly_when_sdk_is_missing():
    _check_startup('''
import builtins
import runpy
original_import = builtins.__import__
def without_anthropic(name, *args, **kwargs):
    if name == 'anthropic':
        raise ImportError('SDK intentionally unavailable for this test')
    return original_import(name, *args, **kwargs)
builtins.__import__ = without_anthropic
try:
    runpy.run_path('tests/conftest.py')
except RuntimeError as exc:
    assert 'requires the installed anthropic SDK' in str(exc)
else:
    raise AssertionError('Live writer startup silently accepted a missing SDK')
''', live=True)


def test_live_writer_rejects_a_preloaded_sdk_mock():
    _check_startup('''
import runpy
import sys
from unittest.mock import MagicMock
sys.modules['anthropic'] = MagicMock()
try:
    runpy.run_path('tests/conftest.py')
except RuntimeError as exc:
    assert 'anthropic is already mocked' in str(exc)
else:
    raise AssertionError('Live writer startup silently accepted a mocked SDK')
''', live=True)
