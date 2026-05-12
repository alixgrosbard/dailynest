"""Tests for the discovery alias-set + match helpers in main.py.

These cover the gate that decides whether a parser-extracted name should
be promoted to discovered_kids. The fix this commit adds: expand the
alias set to include each child's first token + onboarding keywords, so
"Vivienne Davis" pulled from an email subject doesn't become a fresh
discovered_kids row when the registered child is "Vivienne".

Test 4b is the documented gap: pure nicknames (Benji vs Benjamin Gold)
are NOT caught by this commit. When a future commit ships a nickname
dictionary or canonical identity model, that test flips green.
"""

from __future__ import annotations

from main import _build_known_kid_aliases, _is_known_kid_name


def test_single_word_name_yields_just_that_name():
    """Bodie -> {bodie}. No first-token expansion possible (only one token)."""
    aliases = _build_known_kid_aliases([{'name': 'Bodie'}])
    assert aliases == {'bodie'}


def test_multi_word_name_adds_first_token():
    """Eleanor Fleck -> {eleanor fleck, eleanor}. First-token expansion is the
    primary win of this commit — catches the "Vivienne Davis" -> "Vivienne"
    pattern that produced 11-user discovered_kids contamination."""
    aliases = _build_known_kid_aliases([{'name': 'Eleanor Fleck'}])
    assert aliases == {'eleanor fleck', 'eleanor'}


def test_keywords_are_folded_in():
    """Julian + keywords=[juju, jules] -> {julian, juju, jules}.
    Mirrors how the same-school demoter at claude_parser.py:2329-2338
    consumes the same column. Honors user-declared nicknames as the
    only knob this commit gives users for nickname coverage."""
    aliases = _build_known_kid_aliases([
        {'name': 'Julian', 'keywords': ['juju', 'jules']}
    ])
    assert aliases == {'julian', 'juju', 'jules'}


def test_keywords_legacy_string_format():
    """Pre-migration rows store keywords as a comma-separated string.
    Same alias output as the JSON-list form."""
    aliases = _build_known_kid_aliases([
        {'name': 'Julian', 'keywords': 'juju, jules'}
    ])
    assert aliases == {'julian', 'juju', 'jules'}


def test_parent_first_name_added():
    """Parent's first name is added to the alias set so 'Hi Alix'
    mentions in inbox emails don't surface as a child suggestion."""
    aliases = _build_known_kid_aliases(
        [{'name': 'Bodie'}], parent_first_name='Alix'
    )
    assert 'alix' in aliases
    assert 'bodie' in aliases


# ---------------------------------------------------------------------------
# Test 4a — POSITIVE: first-token expansion catches the pattern this
# commit is designed to fix. Parser sees "Benjamin" pulled from an email
# (e.g. "Benjamin's permission slip"), child is registered as "Benjamin
# Gold". Pre-fix: not blocked, gets promoted to discovered_kids.
# Post-fix: blocked because "benjamin" is the first token of "benjamin gold".
# ---------------------------------------------------------------------------
def test_positive_benjamin_blocked_when_child_is_benjamin_gold():
    """The commit's win: first-token expansion blocks 'Benjamin' when
    the child is registered as 'Benjamin Gold'."""
    aliases = _build_known_kid_aliases([{'name': 'Benjamin Gold'}])
    assert _is_known_kid_name('Benjamin', aliases) is True
    # Symmetric: parser pulled the full "Benjamin Gold" form from an
    # email subject — also blocked by full-string match.
    assert _is_known_kid_name('Benjamin Gold', aliases) is True


# ---------------------------------------------------------------------------
# Test 4b — NEGATIVE / TRIPWIRE: documents the nickname gap. The fix in
# this commit does NOT block "Benji" against a child registered only as
# "Benjamin Gold" without keywords — first tokens differ ('benji' vs
# 'benjamin'). When a future commit ships a nickname dictionary or
# canonical identity layer, this assertion flips and we delete this test
# (or invert it). Until then it documents that this commit doesn't claim
# to solve nicknames.
# ---------------------------------------------------------------------------
def test_negative_benji_not_blocked_without_keyword_declaration():
    """Documented gap: nickname class is out of scope for this commit.
    Tripwire — flips when a nickname dictionary or canonical identity
    layer ships."""
    aliases = _build_known_kid_aliases([{'name': 'Benjamin Gold'}])
    # The behavior the algorithm produces today. NOT a desired outcome —
    # a known limitation we're explicitly documenting in code so the
    # next person who looks here sees it.
    assert _is_known_kid_name('Benji', aliases) is False


def test_negative_benji_blocked_when_declared_as_keyword():
    """The workaround that exists today: declare 'benji' as a keyword
    on the Benjamin Gold child row. Then it IS blocked. This is the
    knob users have until the nickname class is properly handled."""
    aliases = _build_known_kid_aliases([
        {'name': 'Benjamin Gold', 'keywords': ['benji']}
    ])
    assert _is_known_kid_name('Benji', aliases) is True


def test_empty_inputs_safe():
    """Defensive: empty children list, None name, missing fields."""
    assert _build_known_kid_aliases([]) == set()
    assert _build_known_kid_aliases(None) == set()
    assert _build_known_kid_aliases([{'name': ''}]) == set()
    assert _build_known_kid_aliases([{'name': None}]) == set()
    assert _is_known_kid_name('', {'bodie'}) is False
    assert _is_known_kid_name(None, {'bodie'}) is False
