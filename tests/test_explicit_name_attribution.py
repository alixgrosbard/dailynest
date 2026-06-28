"""Tests for the explicit-name attribution validator.

Rule: an explicit REGISTERED kid name written in an item's OWN text is the
strongest attribution signal and must win over guesses derived from the
sender/camp/school priors.

  - exactly 1 registered name in the text -> override child to that kid
    (anchor: "Eliana's bus" tagged Ari, registered [Ari, Eliana] -> Eliana)
  - 2+ registered names -> comma-joined multi-kid (anchor: "Ari and Isabelle
    are invited" -> "Ari,Isabelle", which the render turns into two pills)
  - 0 registered names -> item left untouched (no guessing)

Safety: word-boundary match so 'Ari' never matches 'Maria'/'Aria'; a
non-registered name in the text never routes; a 2+-name item never collapses
to a single (possibly wrong) kid; the function reads no env (caller owns the
flag) and fails open.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from attribution_rules import apply_explicit_name_attribution


def _kids(*names):
    return [{'name': n} for n in names]


# ---------------------------------------------------------------------------
# exactly-one-registered-name overrides a wrong prior kid
# ---------------------------------------------------------------------------

def test_specific_prior_is_NOT_overridden():
    """HARD SAFETY: a confident specific prior is never overridden, even if the
    text names a different registered kid. 'Per my note to Jack's coach' on a
    Lucie item must stay Lucie (the cardinal-sin guard). The wrong-specific case
    (Eliana mis-tagged Ari) is deliberately NOT corrected here."""
    data = {
        'events': [{
            'title': "Per my note to Jack's coach, RSVP by Friday",
            'child': 'Lucie',
            'child_name': 'Lucie',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Jack', 'Lucie'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Lucie'  # untouched


def test_single_registered_name_overrides_family():
    data = {
        'action_items': [{
            'task': 'Sign Ari permission slip',
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 1
    assert data['action_items'][0]['child_name'] == 'Ari'


def test_schedule_change_change_field_scanned():
    data = {
        'schedule_changes': [{
            'change': 'Eliana early dismissal Friday',
            'child': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 1
    assert data['schedule_changes'][0]['child'] == 'Eliana'
    assert data['schedule_changes'][0]['child_name'] == 'Eliana'


# ---------------------------------------------------------------------------
# two registered names -> comma-joined both
# ---------------------------------------------------------------------------

def test_two_registered_names_comma_joined():
    """Ari and Isabelle invited -> both, not just Ari."""
    data = {
        'events': [{
            'title': 'Ari and Isabelle are invited to the class party',
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Isabelle'))
    assert changed == 1
    assert data['events'][0]['child_name'] == 'Ari,Isabelle'
    assert data['events'][0]['child'] == 'Ari,Isabelle'


def test_two_names_in_roster_order():
    """Distinct names are emitted in roster order, deduped."""
    data = {
        'events': [{
            'title': 'Isabelle, Ari, and Isabelle again at recital',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Isabelle'))
    assert changed == 1
    assert data['events'][0]['child_name'] == 'Ari,Isabelle'


# ---------------------------------------------------------------------------
# zero registered names -> untouched
# ---------------------------------------------------------------------------

def test_zero_registered_names_untouched_family():
    data = {
        'events': [{
            'title': 'All-school bake sale',
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 0
    assert data['events'][0]['child'] == 'Family'
    assert data['events'][0]['child_name'] == 'Family'


def test_zero_registered_names_untouched_unknown():
    data = {
        'events': [{
            'title': 'Picture day',
            'child': 'Unknown',
            'child_name': 'Unknown',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Unknown'


def test_zero_registered_names_does_not_invent():
    """A correct specific prior with no name in text is left as-is."""
    data = {
        'events': [{
            'title': 'Soccer practice',
            'child': 'Ari',
            'child_name': 'Ari',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Ari'


# ---------------------------------------------------------------------------
# word-boundary safety
# ---------------------------------------------------------------------------

def test_ari_does_not_match_maria():
    data = {
        'events': [{
            'title': 'Maria the teacher sends regards',
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Family'


def test_ari_does_not_match_aria():
    data = {
        'events': [{
            'title': 'Aria Grande concert field trip',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Family'


def test_non_registered_name_in_text_does_not_route():
    """A friend named in the text who is NOT on the roster never routes."""
    data = {
        'events': [{
            'title': "Maddie's birthday party",
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Family'


# ---------------------------------------------------------------------------
# passing-mention guard: 2+ named kids never collapse to one
# ---------------------------------------------------------------------------

def test_two_named_kids_never_collapse_to_one():
    """An item that names two registered kids must not become a single (and
    possibly wrong) kid — it becomes multi-kid."""
    data = {
        'events': [{
            'title': "Eliana's recital — Ari also performing",
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 1
    # both present -> comma-joined, never just one
    assert set(data['events'][0]['child_name'].split(',')) == {'Ari', 'Eliana'}


def test_item_already_correct_single_kid_stays():
    """Item text names exactly one registered kid that already matches -> no-op."""
    data = {
        'events': [{
            'title': "Eliana's swim meet",
            'child': 'Eliana',
            'child_name': 'Eliana',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 0
    assert data['events'][0]['child_name'] == 'Eliana'


# ---------------------------------------------------------------------------
# fail-open / robustness
# ---------------------------------------------------------------------------

def test_empty_roster_is_noop():
    data = {'events': [{'title': "Ari's game", 'child_name': 'Family'}]}
    assert apply_explicit_name_attribution(data, []) == 0
    assert data['events'][0]['child_name'] == 'Family'


def test_missing_keys_are_tolerated():
    data = {'events': [{'title': "Ari's game", 'child_name': 'Family'}]}
    # no action_items / schedule_changes / coming_up keys present
    changed = apply_explicit_name_attribution(data, _kids('Ari'))
    assert changed == 1
    assert data['events'][0]['child_name'] == 'Ari'


def test_coming_up_scanned_when_present():
    data = {
        'coming_up': [{
            'title': 'Eliana orientation',
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 1
    assert data['coming_up'][0]['child_name'] == 'Eliana'


def test_honoree_field_scanned():
    data = {
        'events': [{
            'title': 'Birthday party',
            'honoree': 'Eliana',
            'child': 'Family',
            'child_name': 'Family',
        }],
    }
    changed = apply_explicit_name_attribution(data, _kids('Ari', 'Eliana'))
    assert changed == 1
    assert data['events'][0]['child_name'] == 'Eliana'


def test_bad_input_does_not_raise():
    # parsed_data not a dict -> fail-open, returns 0
    assert apply_explicit_name_attribution(None, _kids('Ari')) == 0
    assert apply_explicit_name_attribution("nope", _kids('Ari')) == 0


# ---------------------------------------------------------------------------
# flag OFF -> byte-identical (validator is never reached)
# ---------------------------------------------------------------------------

def test_flag_off_means_no_change(monkeypatch):
    """With the env flag absent/off, the parser's gate must not call the
    validator — verified at the gate level (the validator itself reads no env)."""
    from claude_parser import _explicit_name_attribution_enabled
    monkeypatch.delenv('EXPLICIT_NAME_ATTRIBUTION', raising=False)
    assert _explicit_name_attribution_enabled() is False
    monkeypatch.setenv('EXPLICIT_NAME_ATTRIBUTION', '0')
    assert _explicit_name_attribution_enabled() is False
    monkeypatch.setenv('EXPLICIT_NAME_ATTRIBUTION', 'false')
    assert _explicit_name_attribution_enabled() is False


def test_flag_on_truthy_values(monkeypatch):
    from claude_parser import _explicit_name_attribution_enabled
    for v in ('1', 'true', 'yes', 'on', 'TRUE', 'On'):
        monkeypatch.setenv('EXPLICIT_NAME_ATTRIBUTION', v)
        assert _explicit_name_attribution_enabled() is True


# ---------------------------------------------------------------------------
# common-word names (2026-06-28 red-team) — bare word must NOT route
# ---------------------------------------------------------------------------

def test_common_word_names_do_not_route_on_bare_usage():
    """Will/June/Mark/Grace as ordinary words must not route to the kid."""
    cases = [
        ('We will send the form home Friday', 'Will'),
        ('Class trip is in June', 'June'),
        ('Mark your calendar for the bake sale', 'Mark'),
        ('Grace period for late pickup until 3:30', 'Grace'),
        ('A day of joy and music', 'Joy'),
        ('Bring art class supplies Monday', 'Art'),
        ('Spring concert, we hope to see you', 'Hope'),
    ]
    for text, kidname in cases:
        data = {'events': [{'title': text, 'child': 'Family', 'child_name': 'Family'}]}
        changed = apply_explicit_name_attribution(data, _kids(kidname, 'Eliana'))
        assert changed == 0, (text, kidname)
        assert data['events'][0]['child_name'] == 'Family', (text, kidname)


def test_common_word_name_routes_with_possessive_or_for():
    """A common-word name still routes when it's clearly the kid: possessive
    or 'for <name>'."""
    for text in ("Grace's recital is Friday", 'Permission slip for Grace due Monday'):
        data = {'events': [{'title': text, 'child': 'Family', 'child_name': 'Family'}]}
        changed = apply_explicit_name_attribution(data, _kids('Grace', 'Eliana'))
        assert changed == 1, text
        assert data['events'][0]['child_name'] == 'Grace', text


def test_common_word_sibling_does_not_pollute_a_real_item():
    """'we will post photos' must not drag a sibling named Will onto Eliana's
    item (the multi-kid pollution case)."""
    data = {'events': [{'title': "Eliana's recital, we will post photos afterward",
                        'child': 'Family', 'child_name': 'Family'}]}
    changed = apply_explicit_name_attribution(data, _kids('Will', 'Eliana'))
    assert changed == 1
    assert data['events'][0]['child_name'] == 'Eliana'  # not 'Will,Eliana'
