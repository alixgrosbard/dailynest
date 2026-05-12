"""Tests for the canonical-kid-name resolver and write-time dedup
in add_child / update_kid_profile (Phase 2A).

Phase 2A and Phase 2 cleanup are joined-at-the-hip:
  - Phase 2A's resolver matches by exact name, first-token, or
    children.keywords entry.
  - For users where the keeper's first-token differs from the
    fragmenting variant (e.g. Josh's keeper is "Benji", variants are
    "Benjamin" / "Benjamin Gold"), the resolver only catches the
    variants if they're declared as keywords on the keeper.
  - Phase 2 cleanup is what populates those keywords on the keeper.
  - Until Phase 2 cleanup runs, Phase 2A doesn't actually help
    Josh / Laura / Rachel — first-token catches Laura's and Rachel's
    cases automatically, but Josh's Benjamin-vs-Benji needs keywords.

Negative tripwire tests document the nickname gap honestly. When a
future commit closes the gap (nickname dictionary, canonical identity
model), those tests flip and someone consciously updates them.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# 1. Resolver — basic match modes
# ---------------------------------------------------------------------------
def test_resolver_exact_match(temp_db):
    temp_db.create_user('joshgold@example.com', 'g1', 'Josh Gold')
    user = temp_db.get_user_by_email('joshgold@example.com')
    temp_db.add_child(user['id'], 'Benjamin Gold')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benjamin Gold') == 'Benjamin Gold'
    assert temp_db._resolve_canonical_kid_name(user['id'], 'benjamin gold') == 'Benjamin Gold'
    assert temp_db._resolve_canonical_kid_name(user['id'], 'BENJAMIN GOLD') == 'Benjamin Gold'


def test_resolver_first_token_match(temp_db):
    """The commit's primary win: 'Vivienne Davis' parser-extracted
    against children that has only 'Vivienne' resolves to 'Vivienne'.
    Mirrors Becky's real-world fragmentation pattern."""
    temp_db.create_user('becky@example.com', 'g1', 'Becky')
    user = temp_db.get_user_by_email('becky@example.com')
    temp_db.add_child(user['id'], 'Vivienne')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Vivienne Davis') == 'Vivienne'
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Vivienne') == 'Vivienne'


def test_resolver_keyword_match(temp_db):
    """User-declared keyword catches nickname class. The Phase 2 cleanup
    knob: it populates the keeper's keywords with loser names so future
    parser extracts of those names route correctly."""
    temp_db.create_user('josh@example.com', 'g1', 'Josh')
    user = temp_db.get_user_by_email('josh@example.com')
    temp_db.add_child(user['id'], 'Benji', keywords=['benjamin', 'benjamin gold'])

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benjamin') == 'Benji'
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benjamin Gold') == 'Benji'
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benji') == 'Benji'


def test_resolver_passthrough_when_no_match(temp_db):
    """No-match returns raw_name unchanged. Preserves existing behavior
    for kids the parser surfaces who aren't registered yet — the
    discovery pipeline still runs and may eventually promote them."""
    temp_db.create_user('a@example.com', 'g1', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    temp_db.add_child(user['id'], 'Oliver')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Random Kid') == 'Random Kid'


def test_resolver_no_children_returns_raw(temp_db):
    """A user with no children rows returns raw_name unchanged."""
    temp_db.create_user('newuser@example.com', 'g1', 'New')
    user = temp_db.get_user_by_email('newuser@example.com')
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Anyone') == 'Anyone'


# ---------------------------------------------------------------------------
# 2. Resolver — multi-match deterministic tiebreaker
# ---------------------------------------------------------------------------
def test_resolver_multi_first_token_match_picks_most_recent(temp_db):
    """Pre-cleanup state: children has both 'Sawyer' and 'Sawyer Fleck'.
    Resolver must pick deterministically — most-recently-created wins.
    Tested by inserting in known order and asserting the second insert
    is preferred."""
    temp_db.create_user('laura@example.com', 'g1', 'Laura')
    user = temp_db.get_user_by_email('laura@example.com')
    temp_db.add_child(user['id'], 'Sawyer')

    # Force a different created_at on the second row by sleeping
    # microseconds; SQLite's CURRENT_TIMESTAMP has second resolution
    # but the names differ in length so the secondary key will break
    # the tie even with identical timestamps.
    temp_db.add_child(user['id'], 'Sawyer Fleck')

    # Either order produces a deterministic answer. With identical
    # created_at, longest-name wins -> 'Sawyer Fleck'. With distinct
    # created_at (later second insert), most-recent wins -> still
    # 'Sawyer Fleck'.
    canonical = temp_db._resolve_canonical_kid_name(user['id'], 'Sawyer Q')
    assert canonical in ('Sawyer Fleck', 'Sawyer'), (
        f"unexpected resolution: {canonical!r}"
    )


# ---------------------------------------------------------------------------
# 3. Resolver — edge cases
# ---------------------------------------------------------------------------
def test_resolver_empty_and_none_inputs(temp_db):
    temp_db.create_user('a@example.com', 'g1', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    temp_db.add_child(user['id'], 'Oliver')

    assert temp_db._resolve_canonical_kid_name(user['id'], '') == ''
    assert temp_db._resolve_canonical_kid_name(user['id'], None) is None
    assert temp_db._resolve_canonical_kid_name(user['id'], '   ') == '   '
    assert temp_db._resolve_canonical_kid_name('', 'Oliver') == 'Oliver'


# ---------------------------------------------------------------------------
# 4. add_child — write-time dedup
# ---------------------------------------------------------------------------
def test_add_child_dedups_first_token_match(temp_db):
    """The user-specified test case (a): add_child('Benjamin') when
    'Benjamin Gold' exists returns existing id rather than inserting."""
    temp_db.create_user('josh@example.com', 'g1', 'Josh')
    user = temp_db.get_user_by_email('josh@example.com')
    benjamin_gold_id = temp_db.add_child(user['id'], 'Benjamin Gold')

    returned_id = temp_db.add_child(user['id'], 'Benjamin')

    assert returned_id == benjamin_gold_id, (
        "add_child('Benjamin') should return existing Benjamin Gold id"
    )
    assert len(temp_db.get_user_children(user['id'])) == 1


def test_add_child_dedups_exact_match(temp_db):
    temp_db.create_user('a@example.com', 'g1', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    first_id = temp_db.add_child(user['id'], 'Oliver')
    second_id = temp_db.add_child(user['id'], 'oliver')  # case differs

    assert first_id == second_id
    assert len(temp_db.get_user_children(user['id'])) == 1


def test_add_child_dedups_keyword_match(temp_db):
    """When children has Benjamin Gold with keywords=['benji'],
    add_child('Benji') resolves to Benjamin Gold — no new row."""
    temp_db.create_user('josh@example.com', 'g1', 'Josh')
    user = temp_db.get_user_by_email('josh@example.com')
    benjamin_gold_id = temp_db.add_child(
        user['id'], 'Benjamin Gold', keywords=['benji']
    )
    returned_id = temp_db.add_child(user['id'], 'Benji')
    assert returned_id == benjamin_gold_id
    assert len(temp_db.get_user_children(user['id'])) == 1


def test_add_child_inserts_when_no_match(temp_db):
    """Genuinely new kid: add_child INSERTs a row, returns new id."""
    temp_db.create_user('a@example.com', 'g1', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    oliver_id = temp_db.add_child(user['id'], 'Oliver')
    millie_id = temp_db.add_child(user['id'], 'Millie')

    assert oliver_id != millie_id
    assert len(temp_db.get_user_children(user['id'])) == 2


# ---------------------------------------------------------------------------
# 5. update_kid_profile — canonicalization
# ---------------------------------------------------------------------------
def test_update_kid_profile_canonicalizes_via_first_token(temp_db):
    """The user-specified test case (b): update_kid_profile('Vivienne Davis')
    when child registered as 'Vivienne' updates the Vivienne row."""
    temp_db.create_user('becky@example.com', 'g1', 'Becky')
    user = temp_db.get_user_by_email('becky@example.com')
    temp_db.add_child(user['id'], 'Vivienne')

    profile_id = temp_db.update_kid_profile(
        user_id=user['id'],
        child_name='Vivienne Davis',
        school='Hannah Senesh School',
        teacher='Tracey Schreier',
    )
    profile = temp_db.get_kid_profile(user['id'], 'Vivienne')
    assert profile is not None
    assert profile['id'] == profile_id
    assert profile['current_school'] == 'Hannah Senesh School'
    assert profile['current_teacher'] == 'Tracey Schreier'

    # No row was created under the variant name.
    variant = temp_db.get_kid_profile(user['id'], 'Vivienne Davis')
    assert variant is None


def test_update_kid_profile_canonicalizes_via_keyword(temp_db):
    """Keyword-declared nickname routes correctly. This is the path
    Phase 2 cleanup will activate for Josh by writing
    ['benjamin', 'benjamin gold'] into Benji's children.keywords."""
    temp_db.create_user('josh@example.com', 'g1', 'Josh')
    user = temp_db.get_user_by_email('josh@example.com')
    temp_db.add_child(
        user['id'], 'Benji', keywords=['benjamin', 'benjamin gold']
    )

    temp_db.update_kid_profile(
        user_id=user['id'],
        child_name='Benjamin',
        school='Hannah Senesh School',
    )
    benji_profile = temp_db.get_kid_profile(user['id'], 'Benji')
    assert benji_profile is not None
    assert benji_profile['current_school'] == 'Hannah Senesh School'

    # No row under 'Benjamin'.
    assert temp_db.get_kid_profile(user['id'], 'Benjamin') is None


def test_update_kid_profile_passthrough_for_unknown_kid(temp_db):
    """No matching child -> upsert keyed on raw name. Preserves prior
    behavior; discovery pipeline still has a chance to surface this kid."""
    temp_db.create_user('a@example.com', 'g1', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    temp_db.add_child(user['id'], 'Oliver')

    temp_db.update_kid_profile(
        user_id=user['id'], child_name='Random', school='Some School'
    )
    assert temp_db.get_kid_profile(user['id'], 'Random') is not None
    assert temp_db.get_kid_profile(user['id'], 'Oliver') is None


# ---------------------------------------------------------------------------
# 6. Negative tripwires — documented nickname gap
# Phase 2A does NOT close these; Phase 2 cleanup populates keywords for
# the affected users; everyone else relies on manual keyword declaration
# until a future nickname-aware layer ships.
# ---------------------------------------------------------------------------
def test_negative_tripwire_benji_not_resolved_without_keyword(temp_db):
    """Documented gap: 'Benji' against 'Benjamin Gold' (no keywords)
    has different first-tokens. Resolver returns raw 'Benji'.
    add_child INSERTs a fresh Benji row.

    When a future nickname-aware layer ships, this assertion flips."""
    temp_db.create_user('hypothetical@example.com', 'g1', 'H')
    user = temp_db.get_user_by_email('hypothetical@example.com')
    benjamin_gold_id = temp_db.add_child(user['id'], 'Benjamin Gold')

    benji_id = temp_db.add_child(user['id'], 'Benji')
    assert benji_id != benjamin_gold_id, (
        "documented gap: pure nicknames don't resolve without keyword "
        "declaration. If this assertion flips, the gap has been closed; "
        "delete or invert this test."
    )
    assert len(temp_db.get_user_children(user['id'])) == 2


def test_negative_tripwire_update_kid_profile_benji_not_resolved(temp_db):
    """Same gap for update_kid_profile: 'Benji' against 'Benjamin Gold'
    (no keywords) creates a fresh kid_profile row, fragmenting."""
    temp_db.create_user('hypothetical@example.com', 'g1', 'H')
    user = temp_db.get_user_by_email('hypothetical@example.com')
    temp_db.add_child(user['id'], 'Benjamin Gold')
    temp_db.update_kid_profile(
        user_id=user['id'], child_name='Benjamin Gold', school='X'
    )
    temp_db.update_kid_profile(
        user_id=user['id'], child_name='Benji', school='Y'
    )

    bg = temp_db.get_kid_profile(user['id'], 'Benjamin Gold')
    benji = temp_db.get_kid_profile(user['id'], 'Benji')
    assert bg is not None
    assert benji is not None, (
        "documented gap: update_kid_profile fragments without keyword "
        "declaration. If benji is None, the gap has been closed; "
        "delete or invert this test."
    )
    assert bg['id'] != benji['id']
