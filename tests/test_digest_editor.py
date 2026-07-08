"""The digest editor (promoted from qc_quality_review): mode gating, structural
authorship guards, floors, and shadow-vs-apply semantics.

The model call is fail-open and untestable here; what must be bulletproof is the
gate + the deterministic apply layer.
"""
import os

import pytest

import qc_quality_review as ed


FOUNDER = 'alixgrosbard@gmail.com'
OTHER = 'someparent@gmail.com'


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    monkeypatch.delenv('DIGEST_EDITOR_MODE', raising=False)
    yield


class _FakeDB:
    def __init__(self):
        self.hidden = []

    def mark_event_hidden(self, uid, eid, reason):
        self.hidden.append(('event', eid, reason))
        return True

    def mark_action_hidden(self, uid, iid, reason):
        self.hidden.append(('action', iid, reason))
        return True

    # Named-kid floor needs the roster; empty roster -> floor never fires.
    def get_user_children(self, uid):
        return []


def _ev(title, child='Family', eid='E1'):
    return {'title': title, 'child': child, 'date': '2026-06-04', 'event_id': eid}


def _dec(item, decision, **kw):
    return {'item_id': ed.qc_item_id(item), 'decision': decision, 'reason': 'r', **kw}


# ---------------------------------------------------------------------------
# MODE GATING
# ---------------------------------------------------------------------------
def test_mode_off_by_default():
    assert ed.editor_mode(FOUNDER) == 'off'
    assert not ed.editor_active(FOUNDER)
    assert not ed.editor_should_apply(FOUNDER)


def test_mode_shadow_fleet_wide(monkeypatch):
    monkeypatch.setenv('DIGEST_EDITOR_MODE', 'shadow')
    assert ed.editor_mode(OTHER) == 'shadow'
    assert ed.editor_active(OTHER)
    assert not ed.editor_should_apply(OTHER)     # shadow never applies


def test_mode_founder_live_scoped(monkeypatch):
    monkeypatch.setenv('DIGEST_EDITOR_MODE', 'founder-live')
    assert ed.editor_mode(FOUNDER) == 'founder-live'
    assert ed.editor_should_apply(FOUNDER)
    assert ed.editor_mode(OTHER) == 'off'        # non-founder -> off
    assert not ed.editor_should_apply(OTHER)


def test_mode_fleet_applies_to_everyone(monkeypatch):
    monkeypatch.setenv('DIGEST_EDITOR_MODE', 'fleet')
    assert ed.editor_mode(OTHER) == 'fleet'
    assert ed.editor_should_apply(OTHER)


def test_retired_qc_flag_does_not_activate_editor(monkeypatch):
    # The old QC_QUALITY_CHECK_ENABLED flag is retired — setting it must NOT
    # activate the editor (only DIGEST_EDITOR_MODE does).
    monkeypatch.setenv('QC_QUALITY_CHECK_ENABLED', '1')
    assert ed.editor_mode(FOUNDER) == 'off'
    assert not ed.editor_active(FOUNDER)


# ---------------------------------------------------------------------------
# SHADOW = zero mutations
# ---------------------------------------------------------------------------
def test_shadow_applies_nothing_but_audits():
    a = _ev('Faculty meeting')
    db = _FakeDB()
    decs = [_dec(a, 'hide', reason_class='adult_content')]
    out, hidden, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, decs, db=db, user_id='u1', apply_mode=False)
    assert out['coming_up'] == [a]      # nothing removed
    assert hidden == []                 # nothing footered
    assert db.hidden == []              # no DB write
    assert any('shadow' in x for x in audit)   # but the would-decision is logged


def test_shadow_reattribute_does_not_mutate():
    a = _ev('Recital', 'Family')
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Lucie')],
        roster_first_names=['Lucie'], apply_mode=False)
    assert out['coming_up'][0]['child'] == 'Family'   # unchanged in shadow


# ---------------------------------------------------------------------------
# STRUCTURAL AUTHORSHIP GUARDS
# ---------------------------------------------------------------------------
def test_edit_description_substring_only():
    a = dict(_ev('Party'),
             description="Come to the party. We're expecting ~20 kids. Bring a gift.")
    keep_text = "Come to the party. Bring a gift."   # NOT a substring
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'edit_description', stripped_text=keep_text)])
    assert out['coming_up'][0]['description'] == a['description']   # rejected
    assert any('REJECTED' in x for x in audit)


def test_edit_description_ignored_in_live_by_default():
    # CM3: edit_description is a no-op in live modes unless explicitly enabled;
    # shadow logs it. Default apply (edit_descriptions_active=False) applies
    # nothing.
    full = "Come to the party. We're expecting ~20 kids. Bring a gift."
    a = dict(_ev('Party'), description=full)
    sub = "Come to the party. We're expecting ~20 kids. "   # whole-sentence tail cut
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'edit_description', stripped_text=sub)])
    assert out['coming_up'][0]['description'] == full        # unchanged
    assert any('shadow/ignored' in x for x in audit)


def test_edit_description_applies_only_when_activated():
    # When explicitly turned on AND whole-sentence AND no negation/medical text,
    # the deletion applies.
    full = "Come to the party. We're expecting ~20 kids."
    a = dict(_ev('Party'), description=full)
    sub = "Come to the party. "        # whole-sentence tail deletion
    out, _, _ = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'edit_description', stripped_text=sub)],
        edit_descriptions_active=True)
    assert out['coming_up'][0]['description'] == sub


def test_edit_description_vetoes_negation_even_when_active():
    # "Do not send medication" -> removing it would invert safety; vetoed.
    full = "Bring a snack. Do not send medication."
    a = dict(_ev('Snack day'), description=full)
    sub = "Bring a snack. "
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'edit_description', stripped_text=sub)],
        edit_descriptions_active=True)
    assert out['coming_up'][0]['description'] == full        # unchanged
    assert any('VETOED' in x for x in audit)


def test_reattribute_rejects_novel_name():
    a = _ev('Recital', 'Family')
    out, _, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'reattribute', target_child='Madeline')],
        roster_first_names=['Lucie', 'Jack'])
    assert out['coming_up'][0]['child'] == 'Family'
    assert any('REJECTED' in x for x in audit)


# ---------------------------------------------------------------------------
# FLOORS block editor hides
# ---------------------------------------------------------------------------
def test_named_kid_floor_blocks_hide(monkeypatch):
    # A title naming exactly one registered kid must never be editor-hidden.
    a = _ev("Jack's medical form due", child='Jack', eid='E1')
    db = _FakeDB()
    children = [{'name': 'Jack'}]
    out, hidden, audit = ed.apply_qc_decisions(
        {'actions': [a]}, [_dec(a, 'hide', reason_class='quality')],
        db=db, user_id='u1', children=children, roster_first_names=['Jack'])
    assert out['actions'] == [a]        # kept
    assert db.hidden == []
    assert any('FLOOR-BLOCKED' in x for x in audit)


def test_fulfill_floor_blocks_hide():
    # A closure item carries a fulfill signal -> floored even without a kid name.
    a = _ev('No camp July 3', child='Family', eid='E1')
    db = _FakeDB()
    out, hidden, audit = ed.apply_qc_decisions(
        {'coming_up': [a]}, [_dec(a, 'hide', reason_class='quality')],
        db=db, user_id='u1', children=[], kid_names=[])
    assert out['coming_up'] == [a]      # kept by fulfill floor
    assert db.hidden == []
    assert any('FLOOR-BLOCKED' in x for x in audit)


# ---------------------------------------------------------------------------
# SURFACE verdict parsing (fixed enum only)
# ---------------------------------------------------------------------------
def test_surface_verdicts_are_enum_bounded():
    txt = ('{"rows":[],"surfaces":{"subject":"rewrite_fallback",'
           '"opener":"rewrite_fallback","preheader":"replace"}}')
    rows, surfaces = ed.parse_editor_response(txt)
    assert surfaces == {'subject': 'rewrite_fallback',
                        'opener': 'rewrite_fallback', 'preheader': 'replace'}
