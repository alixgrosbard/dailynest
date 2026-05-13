"""Parity test for the two parallel kid-identity match paths.

Background: as of the 2026-05-13 audit, kid identity matching is
implemented in two places that operate on the same children + keywords
data but have separate implementations:

  1. Resolver path
     - database.py:Database._canonicalize_for_write
     - database.py:Database._resolve_canonical_kid_name
     - database.py:Database._resolve_to_existing_child
     Used by every Phase A-protected write site (add_pending_event,
     add_action_item, save_history_items, upsert_extracted_entity,
     upsert_class_life_entry, propagate_kid_correction) plus the
     pre-existing add_child + update_kid_profile from Phase 2A.

  2. Discovery filter path
     - main.py:_build_known_kid_aliases
     - main.py:_is_known_kid_name
     Used to decide whether a parser-extracted name should be promoted
     to discovered_kids in Discovery Paths 1, 2, and 3.

Both paths read the same children.name + children.keywords data and
do first-token matching. They already agree on every example seen
in production. This test locks that equivalence in CI so a future
change to one side that breaks parity fails immediately.

Documented divergence (xfail): the Discovery path includes the
parent's first name in its alias set so "Hi Alix" mentions don't
surface as kid suggestions. The Resolver path doesn't, because
parent-name awareness lives in claude_parser.py:_enforce_user_name_guard
at the routing layer. The xfail entry below documents the divergence
explicitly so anyone reading this test sees both the rule and the
reason it's expected.

Equivalence rule:

  resolver_matched (canonical string equals a registered kid name,
  case-insensitive) IFF discovery_known (Discovery returns True).

For sentinel inputs (Family/Both/Unknown/empty), _canonicalize_for_write
short-circuits and returns the raw input unchanged. The raw input
won't be in the registered set, so resolver_matched=False. Discovery
doesn't have an explicit sentinel check but returns False because
"family" isn't in the alias set for normal users. Both say "not a
known kid." Parity holds.
"""

from __future__ import annotations

import pytest

from main import _build_known_kid_aliases, _is_known_kid_name


def _resolver_matched(db, user_id: str, raw_name: str) -> bool:
    """Resolver's verdict: did _canonicalize_for_write produce a string
    that's a registered kid's name? Mirrors the semantic question
    Discovery's _is_known_kid_name answers."""
    canonical = db._canonicalize_for_write(user_id, raw_name)
    registered = {
        (c.get('name') or '').strip().lower()
        for c in db.get_user_children(user_id)
    }
    registered.discard('')
    return (canonical or '').strip().lower() in registered


# ---------------------------------------------------------------------------
# Parity cases that MUST agree. Each scenario sets up a small children
# config, then runs both paths against the same raw input and asserts
# they reach the same verdict.
# ---------------------------------------------------------------------------
PARITY_CASES = [
    # Exact-name match
    pytest.param(
        [('Vivienne', None)], None, 'Vivienne', True,
        id='exact_match_registered_kid',
    ),
    pytest.param(
        [('Vivienne', None)], None, 'vivienne', True,
        id='exact_match_case_insensitive',
    ),

    # First-token (last-name suffix) — the Becky/Sarah/Betty pattern
    pytest.param(
        [('Vivienne', None)], None, 'Vivienne Davis', True,
        id='first_token_last_name_suffix',
    ),
    pytest.param(
        [('Bodie', None)], None, 'Bodie Pennington', True,
        id='first_token_pennington_pattern',
    ),

    # Keyword match — the Phase 2 cleanup keeper pattern (Josh's Benji
    # with keywords=['benjamin', 'benjamin gold'])
    pytest.param(
        [('Benji', ['benjamin', 'benjamin gold'])], None, 'Benjamin', True,
        id='keyword_match_phase2_pattern',
    ),
    pytest.param(
        [('Benji', ['benjamin', 'benjamin gold'])], None, 'Benjamin Gold', True,
        id='keyword_match_full_form',
    ),

    # Unregistered kid — Discovery's job to surface, not match
    pytest.param(
        [('Oliver', None)], None, 'Margot', False,
        id='unregistered_kid_passthrough',
    ),
    pytest.param(
        [('Vivienne', None), ('Oliver', None)], None, 'Stellar', False,
        id='unregistered_kid_with_multi_kid_family',
    ),

    # Sentinels — both paths should agree these are not known kids
    pytest.param(
        [('Oliver', None)], None, 'Family', False,
        id='sentinel_family',
    ),
    pytest.param(
        [('Oliver', None)], None, 'Unknown', False,
        id='sentinel_unknown',
    ),
    pytest.param(
        [('Oliver', None)], None, 'Both', False,
        id='sentinel_both',
    ),

    # Parser-bug strings — first-token-based check. 'Charlie or Charles'
    # against a family with no Charlie should be unknown both ways.
    pytest.param(
        [('Oliver', None)], None, 'Charlie or Charles', False,
        id='parser_bug_or_hedge_no_match',
    ),
    # Comma-joined: first-token is 'emmie' (whitespace split). If Emmie
    # isn't registered, both should say unknown.
    pytest.param(
        [('Oliver', None)], None, 'Emmie Senio,Myla Senio', False,
        id='parser_bug_comma_join_no_match',
    ),
    # Single-char truncation — empty or single char passes through.
    pytest.param(
        [('Hayes', None)], None, 'H', False,
        id='parser_bug_single_char_truncation',
    ),

    # Multi-word registered kid (e.g. Mary Jane) with first-name-only
    # raw extraction
    pytest.param(
        [('Mary Jane', None)], None, 'Mary', True,
        id='multi_word_kid_first_name_extract',
    ),
    pytest.param(
        [('Mary Jane', None)], None, 'Mary Jane', True,
        id='multi_word_kid_full_form',
    ),

    # Parent's first name when parent name is NOT passed to Discovery
    # (both paths should treat it as unknown — Discovery only special-
    # cases parent name when the caller explicitly passes it)
    pytest.param(
        [('Jack', None)], None, 'Alix', False,
        id='parent_name_not_passed_unknown',
    ),
]


@pytest.mark.parametrize(
    'children, parent_name, raw_input, expected_known',
    PARITY_CASES,
)
def test_resolver_discovery_parity(
    children, parent_name, raw_input, expected_known, temp_db,
):
    """Both paths must reach the same verdict for the same inputs.

    Sets up children (list of (name, keywords_or_None) tuples), builds
    Discovery aliases with the optional parent_name, runs the raw
    input through both paths, and asserts both produce expected_known.
    """
    temp_db.create_user('parity@example.com', 'g-parity', 'ParityUser')
    user = temp_db.get_user_by_email('parity@example.com')
    uid = user['id']
    for name, keywords in children:
        temp_db.add_child(uid, name, keywords=keywords)

    # Path 1 — resolver
    resolver_matched = _resolver_matched(temp_db, uid, raw_input)

    # Path 2 — discovery
    known_children = temp_db.get_user_children(uid)
    aliases = _build_known_kid_aliases(
        known_children, parent_first_name=parent_name
    )
    discovery_known = _is_known_kid_name(raw_input, aliases)

    assert resolver_matched == discovery_known == expected_known, (
        f"parity broken for raw={raw_input!r}: "
        f"resolver_matched={resolver_matched}, "
        f"discovery_known={discovery_known}, "
        f"expected={expected_known}"
    )


# ---------------------------------------------------------------------------
# Documented divergences — xfail. The two paths intentionally disagree
# here because they answer different product questions at different
# layers. If a future commit makes them agree, the xfail flips to pass
# and someone consciously updates this test (or deletes the xfail).
# ---------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    reason=(
        "Documented divergence: Discovery folds the parent's first name "
        "into its alias set so 'Hi Alix' email mentions don't surface as "
        "child suggestions. The Resolver doesn't, because parent-name "
        "awareness lives in claude_parser.py:_enforce_user_name_guard at "
        "the routing layer, not at the write boundary. Keeping these "
        "concerns separated: Discovery filters at extraction-time intake, "
        "the parser validator filters at routing-time, and the resolver "
        "stays focused on 'is this string a registered kid'. If a future "
        "commit makes resolver parent-aware (don't), this xfail flips and "
        "we delete it; otherwise it documents the boundary."
    ),
)
def test_parent_name_divergence_is_expected(temp_db):
    """Discovery says known (parent name in aliases), resolver says not
    known (no kid named Alix). They disagree on purpose."""
    temp_db.create_user('parity@example.com', 'g-parity-x', 'Alix')
    user = temp_db.get_user_by_email('parity@example.com')
    uid = user['id']
    temp_db.add_child(uid, 'Jack')

    resolver_matched = _resolver_matched(temp_db, uid, 'Alix')

    aliases = _build_known_kid_aliases(
        temp_db.get_user_children(uid), parent_first_name='Alix'
    )
    discovery_known = _is_known_kid_name('Alix', aliases)

    # In current implementation: discovery_known=True (parent in aliases),
    # resolver_matched=False (no kid named Alix). They diverge. This
    # assert will FAIL today (proving the divergence still exists),
    # which is exactly what xfail(strict=True) requires. If a future
    # commit unifies them, this xfail flips to XPASS and pytest fails
    # loudly so someone updates this test consciously.
    assert resolver_matched == discovery_known


# ---------------------------------------------------------------------------
# Phase B coverage — keyword-overlap case where both paths still agree
# ---------------------------------------------------------------------------
# When the parent declares the nickname as a keyword on the registered
# child, BOTH paths recognize it (resolver via tier 3, Discovery via the
# keyword expansion in _build_known_kid_aliases). The dictionary tier
# never fires because tier 3 wins first. Parity holds.
#
# This case documents that the divergence below only kicks in when the
# parent has NOT declared the nickname as a keyword. Settings nickname
# field (the user-driven consent path) keeps both paths in sync.
# ---------------------------------------------------------------------------
def test_dictionary_overlap_with_keyword_keeps_parity(temp_db):
    """Register Julian with keywords=['juju']. Resolve 'Juju'.
    Resolver: tier 3 (keyword) matches before tier 4 fires. Discovery:
    'juju' in aliases via keyword expansion. Both say known."""
    temp_db.create_user('jp@example.com', 'g-parity-kw', 'JP')
    user = temp_db.get_user_by_email('jp@example.com')
    uid = user['id']
    temp_db.add_child(uid, 'Julian', keywords=['juju'])

    resolver_matched = _resolver_matched(temp_db, uid, 'Juju')

    aliases = _build_known_kid_aliases(temp_db.get_user_children(uid))
    discovery_known = _is_known_kid_name('Juju', aliases)

    assert resolver_matched is True
    assert discovery_known is True
    assert resolver_matched == discovery_known


def test_nicknames_column_keeps_parity(temp_db):
    """Onboarding-nicknames-column case. Parent registers Benjamin with
    nicknames=['Benji'] via the onboarding form. Resolver matches via
    tier 3 (nicknames column iterated alongside keywords). Discovery
    folds nicknames into its alias set the same way it folds keywords.
    Both paths recognize 'Benji' as belonging to a known kid.

    This is the parity test for the post-Phase-B children.nicknames
    column. Confirms the new column doesn't open a divergence — both
    paths read both columns equivalently."""
    temp_db.create_user('sam@example.com', 'g-parity-nick', 'Sam')
    user = temp_db.get_user_by_email('sam@example.com')
    uid = user['id']
    temp_db.add_child(uid, 'Benjamin', nicknames=['Benji'])

    resolver_matched = _resolver_matched(temp_db, uid, 'Benji')

    aliases = _build_known_kid_aliases(temp_db.get_user_children(uid))
    discovery_known = _is_known_kid_name('Benji', aliases)

    assert resolver_matched is True
    assert discovery_known is True
    assert resolver_matched == discovery_known


# ---------------------------------------------------------------------------
# Phase B — dictionary tier divergence xfail
# ---------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    reason=(
        "Documented divergence (Phase B): the resolver's tier 4 nickname "
        "dictionary canonicalizes raw inputs the parent hasn't declared "
        "as keywords (e.g. 'Juju' -> Julian via kid_nicknames.NICKNAME_"
        "CLASSES). Discovery does NOT read the dictionary, so it returns "
        "False for the same input. The architectural distinction is "
        "intentional: the resolver is 'confident enough to act' (guards "
        "ensure abstain when in doubt), Discovery is 'ask when in doubt' "
        "(surfaces the name as a candidate). Both behaviors are correct "
        "for their respective surfaces. Unifying would require either "
        "duplicating the guard logic into Discovery (the exact two-"
        "implementations problem this parity test exists to catch drift "
        "on) OR adding per-name DB calls into Discovery's hot path "
        "(rejected for perf). If a future commit makes Discovery read "
        "the dictionary anyway, this xfail flips and we delete it."
    ),
)
def test_dictionary_divergence_is_expected(temp_db):
    """Resolver tier 4 fires on 'Juju' -> Julian via the dictionary.
    Discovery returns False because it doesn't read the dictionary."""
    temp_db.create_user('jp@example.com', 'g-parity-dict', 'JP')
    user = temp_db.get_user_by_email('jp@example.com')
    uid = user['id']
    # No keywords declared — the dictionary tier is the ONLY thing that
    # can canonicalize Juju to Julian for this user.
    temp_db.add_child(uid, 'Julian')

    resolver_matched = _resolver_matched(temp_db, uid, 'Juju')

    aliases = _build_known_kid_aliases(temp_db.get_user_children(uid))
    discovery_known = _is_known_kid_name('Juju', aliases)

    # Current implementation: resolver_matched=True (dictionary fires),
    # discovery_known=False (Discovery doesn't read the dictionary).
    # They diverge. xfail(strict=True) expects exactly this.
    assert resolver_matched == discovery_known
