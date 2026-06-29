"""PART 2 — named-kid ATTRIBUTION OVERRIDE (flag NAMED_KID_ATTR_OVERRIDE).

With allow_specific_override=True, the explicit-name pass corrects a WRONG
registered-kid tag Y->X when the item's text names EXACTLY ONE registered kid X
!= Y (both on roster). It still bails the passing-mention case (two registered
kids named) and never touches a non-registered current tag. With the flag off
(default) a confident specific prior is never overridden (byte-identical).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from attribution_rules import apply_explicit_name_attribution


def _kids(*names):
    return [{'name': n} for n in names]


def test_wrong_registered_kid_corrected_when_override_on():
    """Anchor: 'Upload Hannah's Inhaler Prescription Form' tagged Lily (both
    registered) -> corrected to Hannah."""
    data = {'action_items': [{
        'task': "Upload Hannah's Inhaler Prescription Form",
        'child': 'Lily', 'child_name': 'Lily'}]}
    changed = apply_explicit_name_attribution(
        data, _kids('Hannah', 'Lily'), allow_specific_override=True)
    assert changed == 1
    assert data['action_items'][0]['child_name'] == 'Hannah'
    assert data['action_items'][0]['_routing_source'] == 'explicit_name_corrected'


def test_two_named_kids_left_alone_even_with_override():
    """'Bring Jack's cleats to Lucie's tryout' names TWO registered kids ->
    not exactly one -> the Lucie tag is left as Lucie (passing-mention guard)."""
    data = {'events': [{
        'title': "Bring Jack's cleats to Lucie's tryout",
        'child': 'Lucie', 'child_name': 'Lucie'}]}
    changed = apply_explicit_name_attribution(
        data, _kids('Jack', 'Lucie'), allow_specific_override=True)
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Lucie'


def test_flag_off_does_not_override():
    """Default (allow_specific_override=False): confident specific prior is never
    overridden — byte-identical to the original pass."""
    data = {'action_items': [{
        'task': "Upload Hannah's Inhaler Prescription Form",
        'child': 'Lily', 'child_name': 'Lily'}]}
    changed = apply_explicit_name_attribution(data, _kids('Hannah', 'Lily'))
    assert changed == 0
    assert data['action_items'][0]['child_name'] == 'Lily'


def test_confident_tag_with_no_competing_name_untouched():
    """A confident tag whose text names NO other registered kid is left alone
    (no name to correct toward)."""
    data = {'events': [{
        'title': 'Soccer practice', 'child': 'Hannah', 'child_name': 'Hannah'}]}
    changed = apply_explicit_name_attribution(
        data, _kids('Hannah', 'Lily'), allow_specific_override=True)
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Hannah'


def test_current_tag_already_correct_untouched():
    """Text names Hannah and tag is already Hannah -> no change."""
    data = {'action_items': [{
        'task': "Upload Hannah's Inhaler Form",
        'child': 'Hannah', 'child_name': 'Hannah'}]}
    changed = apply_explicit_name_attribution(
        data, _kids('Hannah', 'Lily'), allow_specific_override=True)
    assert changed == 0
    assert data['action_items'][0]['child_name'] == 'Hannah'


def test_non_registered_current_tag_not_touched():
    """If the current tag is not itself a registered kid, the override hands off
    (it only corrects a wrong REGISTERED-kid tag)."""
    data = {'events': [{
        'title': "Hannah's recital", 'child': 'Cousin Sam',
        'child_name': 'Cousin Sam'}]}
    changed = apply_explicit_name_attribution(
        data, _kids('Hannah', 'Lily'), allow_specific_override=True)
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Cousin Sam'


def test_generic_fill_still_works_with_override():
    """Override does not break the original generic-fill: a Family item naming one
    registered kid still fills in."""
    data = {'action_items': [{
        'task': 'Sign Hannah permission slip',
        'child': 'Family', 'child_name': 'Family'}]}
    changed = apply_explicit_name_attribution(
        data, _kids('Hannah', 'Lily'), allow_specific_override=True)
    assert changed == 1
    assert data['action_items'][0]['child_name'] == 'Hannah'


# ---------------------------------------------------------------------------
# ADD 2 — ENV-GATE REGRESSION (the "FIX A trap"): a future refactor that drops
# the OR-wiring (claude_parser.py:293) or the call-site override pass-through
# (claude_parser.py:3142) must fail a test.
# ---------------------------------------------------------------------------

def test_override_flag_alone_enables_pass(monkeypatch):
    """_explicit_name_attribution_enabled() must return True when ONLY
    NAMED_KID_ATTR_OVERRIDE is set — pins the OR-gate. If a refactor reverts the
    gate to read only EXPLICIT_NAME_ATTRIBUTION, this fails."""
    from claude_parser import _explicit_name_attribution_enabled
    monkeypatch.delenv('EXPLICIT_NAME_ATTRIBUTION', raising=False)
    monkeypatch.setenv('NAMED_KID_ATTR_OVERRIDE', '1')
    assert _explicit_name_attribution_enabled() is True


def test_old_flag_alone_still_enables_pass(monkeypatch):
    """The original EXPLICIT_NAME_ATTRIBUTION flag still enables the pass on its
    own (the OR must not have replaced the original term)."""
    from claude_parser import _explicit_name_attribution_enabled
    monkeypatch.delenv('NAMED_KID_ATTR_OVERRIDE', raising=False)
    monkeypatch.setenv('EXPLICIT_NAME_ATTRIBUTION', '1')
    assert _explicit_name_attribution_enabled() is True


def test_both_flags_off_disables_pass(monkeypatch):
    from claude_parser import _explicit_name_attribution_enabled
    monkeypatch.delenv('EXPLICIT_NAME_ATTRIBUTION', raising=False)
    monkeypatch.delenv('NAMED_KID_ATTR_OVERRIDE', raising=False)
    assert _explicit_name_attribution_enabled() is False


def test_override_flag_helper_reads_env(monkeypatch):
    from claude_parser import _named_kid_attr_override_enabled
    monkeypatch.setenv('NAMED_KID_ATTR_OVERRIDE', '1')
    assert _named_kid_attr_override_enabled() is True
    monkeypatch.setenv('NAMED_KID_ATTR_OVERRIDE', 'off')
    assert _named_kid_attr_override_enabled() is False


def test_parse_emails_forwards_override_to_attribution_pass():
    """parse_emails must call apply_explicit_name_attribution with
    allow_specific_override=_named_kid_attr_override_enabled(). Pins the
    call-site pass-through via AST so a refactor that drops the kwarg (or hardcodes
    it) fails — robust to whitespace/formatting changes."""
    import ast
    import inspect
    import claude_parser

    tree = ast.parse(inspect.getsource(claude_parser))
    calls = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and (getattr(n.func, 'id', None) or getattr(n.func, 'attr', None))
        == 'apply_explicit_name_attribution'
    ]
    assert calls, "no apply_explicit_name_attribution call in claude_parser"

    def _forwards_override(call):
        for kw in call.keywords:
            if kw.arg != 'allow_specific_override':
                continue
            val = kw.value
            return (isinstance(val, ast.Call)
                    and (getattr(val.func, 'id', None)
                         or getattr(val.func, 'attr', None))
                    == '_named_kid_attr_override_enabled')
        return False

    assert any(_forwards_override(c) for c in calls), (
        "parse_emails must forward "
        "allow_specific_override=_named_kid_attr_override_enabled()")
