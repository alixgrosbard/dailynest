"""NAMED_KID_ATTR_OVERRIDE — RETIRED (consolidation ruling, 2026-07-30).

The bare-whole-word Y->X override branch in apply_explicit_name_attribution
and its flag were deleted TOGETHER (delete-both-or-neither house rule). The
ONLY override path is now apply_title_kid_override
(TITLE_KID_OVERRIDE_ENABLED), whose stricter ownership-frame comparator
covers every anchor the old branch had — those anchors now live in
tests/test_title_kid_override.py (ported, same inputs).

This file pins the RETIREMENT so it cannot silently un-happen:
  * apply_explicit_name_attribution no longer accepts the old kwarg;
  * a confident specific prior is never overridden, even with the old env
    var set (the env var is dead — setting it must do nothing);
  * the old env var no longer enables the explicit-name pass (the OR-gate
    is gone; the gate reads EXPLICIT_NAME_ATTRIBUTION only);
  * the generic FILL branch survives untouched (branch D of the ruling),
    including its Family-fill.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from attribution_rules import apply_explicit_name_attribution


def _kids(*names):
    return [{'name': n} for n in names]


def test_old_kwarg_is_really_gone():
    with pytest.raises(TypeError):
        apply_explicit_name_attribution(
            {'events': []}, _kids('Hannah'), allow_specific_override=True)


def test_specific_prior_never_overridden_even_with_dead_env_var(monkeypatch):
    """The old anchor shape ('Hannah's inhaler' tagged Lily) is NOT corrected
    by this pass anymore — with or without the retired env var — because the
    correction moved to apply_title_kid_override."""
    monkeypatch.setenv('NAMED_KID_ATTR_OVERRIDE', '1')
    data = {'action_items': [{
        'task': "Upload Hannah's Inhaler Prescription Form",
        'child': 'Lily', 'child_name': 'Lily'}]}
    assert apply_explicit_name_attribution(data, _kids('Hannah', 'Lily')) == 0
    assert data['action_items'][0]['child_name'] == 'Lily'


def test_dead_env_var_no_longer_enables_the_pass(monkeypatch):
    """The OR-gate is gone: NAMED_KID_ATTR_OVERRIDE alone must NOT enable
    the explicit-name pass."""
    from claude_parser import _explicit_name_attribution_enabled
    monkeypatch.delenv('EXPLICIT_NAME_ATTRIBUTION', raising=False)
    monkeypatch.setenv('NAMED_KID_ATTR_OVERRIDE', '1')
    assert _explicit_name_attribution_enabled() is False
    monkeypatch.setenv('EXPLICIT_NAME_ATTRIBUTION', '1')
    assert _explicit_name_attribution_enabled() is True


def test_flag_helper_is_deleted():
    import claude_parser
    assert not hasattr(claude_parser, '_named_kid_attr_override_enabled')


def test_flag_is_out_of_the_registry():
    from web_server import _KNOWN_FLAGS
    assert all(row[0] != 'NAMED_KID_ATTR_OVERRIDE' for row in _KNOWN_FLAGS)


def test_generic_fill_branch_survives_untouched():
    """Branch D of the ruling: the FILL behavior (including Family-fill) is
    NOT part of the retirement."""
    data = {'action_items': [{
        'task': 'Sign Hannah permission slip',
        'child': 'Family', 'child_name': 'Family'}]}
    assert apply_explicit_name_attribution(data, _kids('Hannah', 'Lily')) == 1
    assert data['action_items'][0]['child_name'] == 'Hannah'
    assert data['action_items'][0]['_routing_source'] == 'explicit_name'
