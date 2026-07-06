"""Comma-safety for the _gcal_url child-name prefix.

The "[{child_name}] {title}" prefill is meant for a SINGLE kid. A multi-kid
fanout value ("Jack,Lucie") is not a cluster, so it slips past the cluster
call-site guard (which sets child_name=None for merged rows). Guard inside
_gcal_url too: a comma in child_name means family-level — no bracket prefix,
never "[Jack,Lucie] ..." leaked into the calendar prefill.
"""
import os
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import _gcal_url


def _text_param(url):
    return parse_qs(urlparse(url).query)['text'][0]


def test_multi_kid_comma_value_drops_bracket_prefix():
    url = _gcal_url('Camp pickup', '2026-07-11', child_name='Jack,Lucie')
    assert _text_param(url) == 'Camp pickup'
    assert '[' not in _text_param(url)


def test_multi_kid_comma_with_space_drops_bracket_prefix():
    url = _gcal_url('Recital', '2026-07-11', child_name='Jack, Lucie')
    assert _text_param(url) == 'Recital'


def test_single_kid_still_gets_bracket_prefix():
    url = _gcal_url('Soccer practice', '2026-07-11', child_name='Jack')
    assert _text_param(url) == '[Jack] Soccer practice'


def test_family_value_unchanged():
    url = _gcal_url('Field day', '2026-07-11', child_name='Family')
    assert _text_param(url) == 'Field day'


def test_no_child_name_unchanged():
    url = _gcal_url('Book fair', '2026-07-11')
    assert _text_param(url) == 'Book fair'


def test_cluster_path_unchanged():
    # The cluster call site passes child_name=None for merged rows; that path
    # is unaffected — a None child_name never gets a bracket prefix.
    url = _gcal_url('Class party', '2026-07-11', child_name=None)
    assert _text_param(url) == 'Class party'
