"""Camp link-reader flag (2026-06-04): defaults ON so a linked Parent Guide /
schedule is fetched and the parser sees the theme days. Kill switch via
CAMP_LINK_FETCH_ENABLED=0."""
import os
from link_fetcher import _camp_link_fetch_enabled


def _run(value):
    prev = os.environ.get('CAMP_LINK_FETCH_ENABLED')
    if value is None:
        os.environ.pop('CAMP_LINK_FETCH_ENABLED', None)
    else:
        os.environ['CAMP_LINK_FETCH_ENABLED'] = value
    try:
        return _camp_link_fetch_enabled()
    finally:
        if prev is None:
            os.environ.pop('CAMP_LINK_FETCH_ENABLED', None)
        else:
            os.environ['CAMP_LINK_FETCH_ENABLED'] = prev


def test_default_on_when_unset():
    assert _run(None) is True


def test_default_on_when_blank():
    assert _run('  ') is True


def test_kill_switch_off():
    assert _run('0') is False
    assert _run('false') is False
    assert _run('off') is False


def test_explicit_on():
    assert _run('1') is True
    assert _run('true') is True
