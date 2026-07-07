"""Equivalence tests for user_config.env_flag.

env_flag consolidates the two boolean-env-var idioms that were hand-inlined at
~60 call sites. These tests pin its truth table against the exact prior
expressions across every value state (unset, empty, the truthy/falsy tokens in
both cases, whitespace-padded, and a 'garbage' value), so a migrated call site
is provably byte-identical to what it replaced.
"""
import os

import pytest

from user_config import env_flag

# The literal pre-refactor expressions, preserved here as the oracle.
def _old_default_off(raw):
    return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _old_default_on(raw):
    return (raw or '').strip().lower() not in ('0', 'false', 'no', 'off')


# Every value state a real env var can present, including the messy ones.
_VALUES = [
    None,          # unset
    '',            # empty string
    '1', 'true', 'yes', 'on',
    'TRUE', 'On', 'YES',        # case variations
    '0', 'false', 'no', 'off',
    'FALSE', 'Off',
    'garbage', 'maybe', '2',
    '  on  ', '  off  ', ' 1 ', '\ttrue\n',   # whitespace padding
]

_NAME = 'DAILYNEST_ENVFLAG_TEST'


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(_NAME, raising=False)
    yield


def _set(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(_NAME, raising=False)
    else:
        monkeypatch.setenv(_NAME, value)


@pytest.mark.parametrize('value', _VALUES)
def test_default_off_matches_old_expression(monkeypatch, value):
    _set(monkeypatch, value)
    assert env_flag(_NAME, default_on=False) == _old_default_off(os.environ.get(_NAME))


@pytest.mark.parametrize('value', _VALUES)
def test_default_on_matches_old_expression(monkeypatch, value):
    _set(monkeypatch, value)
    assert env_flag(_NAME, default_on=True) == _old_default_on(os.environ.get(_NAME))


def test_default_is_off(monkeypatch):
    # The default argument is default_on=False.
    _set(monkeypatch, '1')
    assert env_flag(_NAME) is True
    _set(monkeypatch, None)
    assert env_flag(_NAME) is False


def test_unset_semantics(monkeypatch):
    _set(monkeypatch, None)
    assert env_flag(_NAME, default_on=False) is False   # OFF flag stays off
    assert env_flag(_NAME, default_on=True) is True      # ON kill-switch stays on


def test_read_at_call_time(monkeypatch):
    # No caching: flipping the var changes the answer on the next call.
    _set(monkeypatch, None)
    assert env_flag(_NAME) is False
    _set(monkeypatch, 'on')
    assert env_flag(_NAME) is True
    _set(monkeypatch, 'off')
    assert env_flag(_NAME) is False
