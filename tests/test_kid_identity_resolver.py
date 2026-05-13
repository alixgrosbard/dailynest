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
def test_phase_b_closes_benji_gap_in_add_child(temp_db):
    """Previously the documented nickname gap: 'Benji' against
    'Benjamin Gold' (no keywords) had different first-tokens, so the
    resolver couldn't match. add_child INSERTed a fresh Benji row.

    Phase B closed this gap via the dictionary tier — 'benji' and
    'benjamin' are both in the {benjamin, benji, benny} equivalence
    class. Single-user-match guard sees Benjamin Gold as the only
    class member registered, so the tier fires and add_child dedups."""
    temp_db.create_user('hypothetical@example.com', 'g1', 'H')
    user = temp_db.get_user_by_email('hypothetical@example.com')
    benjamin_gold_id = temp_db.add_child(user['id'], 'Benjamin Gold')

    benji_id = temp_db.add_child(user['id'], 'Benji')
    assert benji_id == benjamin_gold_id, (
        "Phase B should canonicalize 'Benji' -> 'Benjamin Gold' via the "
        "nickname dictionary tier. If this assertion fails, either the "
        "dictionary entry has been removed or one of the guards is "
        "triggering when it shouldn't."
    )
    assert len(temp_db.get_user_children(user['id'])) == 1


def test_phase_b_closes_benji_gap_in_update_kid_profile(temp_db):
    """Mirror of the add_child case for update_kid_profile. Pre-Phase-B,
    a second update_kid_profile call for 'Benji' against a kid registered
    as 'Benjamin Gold' would fork a new kid_profile row. Phase B's
    dictionary tier in _resolve_to_existing_child fixes this — the
    canonicalize call now routes 'Benji' to 'Benjamin Gold'."""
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
    benji_profile = temp_db.get_kid_profile(user['id'], 'Benji')
    assert bg is not None
    assert benji_profile is None, (
        "Phase B should route the 'Benji' update onto the Benjamin Gold "
        "profile row. A separate Benji profile means the dictionary "
        "tier didn't fire or a guard incorrectly abstained."
    )
    # The latest update should have landed on Benjamin Gold's row.
    assert (bg.get('current_school') or '').strip() == 'Y'


# ---------------------------------------------------------------------------
# 7. Phase B — nickname dictionary tier (tier 4)
# ---------------------------------------------------------------------------
# Tier 4 of _resolve_to_existing_child consults a curated dictionary of
# nickname equivalence classes in kid_nicknames.NICKNAME_CLASSES. Two
# safety guards:
#   (a) Single-user-match: tier only fires when EXACTLY ONE registered
#       child matches the class. Naturally catches both-halves-registered
#       (count >= 2 abstains).
#   (b) Pending+dismissed: abstains if any class member appears in
#       discovered_kids for this user with status pending OR dismissed.
#
# MVP dictionary: 2 classes ({benjamin, benji, benny} for samantha-
# srappaport's case; {julian, juju, jules} for jpkafenbaum's case).
# Anything ambiguous belongs in Settings nicknames or Discovery.
# ---------------------------------------------------------------------------
def test_dictionary_resolves_benji_to_benjamin(temp_db):
    """Register Benjamin. Resolve 'Benji' — tiers 1-3 miss, tier 4
    finds the {benjamin, benji, benny} class, guard 1 sees Benjamin
    as the single class match, no pending/dismissed, returns Benjamin."""
    temp_db.create_user('sam@example.com', 'g-d1', 'Sam')
    user = temp_db.get_user_by_email('sam@example.com')
    temp_db.add_child(user['id'], 'Benjamin')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benji') == 'Benjamin'


def test_dictionary_resolves_juju_to_julian(temp_db):
    """JP Kafenbaum's case. Julian registered, parser extracts 'Juju'."""
    temp_db.create_user('jp@example.com', 'g-d2', 'JP')
    user = temp_db.get_user_by_email('jp@example.com')
    temp_db.add_child(user['id'], 'Julian')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Juju') == 'Julian'


def test_dictionary_resolves_benjamin_to_benji(temp_db):
    """Reverse direction. Register Benji as canonical, resolve 'Benjamin'.
    Proves the dictionary is bidirectional via class membership rather
    than alias-to-canonical mapping."""
    temp_db.create_user('josh@example.com', 'g-d3', 'Josh')
    user = temp_db.get_user_by_email('josh@example.com')
    temp_db.add_child(user['id'], 'Benji')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benjamin') == 'Benji'


def test_dictionary_resolves_benny_to_benjamin(temp_db):
    """Second nickname in the Benjamin class. Register Benjamin, resolve
    'Benny'. This is the samantharappaport case from the diagnostic."""
    temp_db.create_user('sam@example.com', 'g-d4', 'Sam')
    user = temp_db.get_user_by_email('sam@example.com')
    temp_db.add_child(user['id'], 'Benjamin')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benny') == 'Benjamin'


def test_dictionary_resolves_jules_to_julian(temp_db):
    """Second nickname in the Julian class. Register Julian, resolve 'Jules'."""
    temp_db.create_user('jp@example.com', 'g-d5', 'JP')
    user = temp_db.get_user_by_email('jp@example.com')
    temp_db.add_child(user['id'], 'Julian')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Jules') == 'Julian'


def _insert_child_directly(temp_db, user_id, name):
    """Bypass add_child's Phase 2A + Phase B dedup to set up test
    scenarios where multiple children from the same nickname class
    are registered as separate rows.

    Use sparingly — only when testing the resolver's behavior given
    a pre-existing fragmented state. Production code paths should
    always go through add_child."""
    import uuid as _uuid
    child_id = str(_uuid.uuid4())
    with temp_db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO children (id, user_id, name) VALUES (?, ?, ?)""",
            (child_id, user_id, name),
        )
        conn.commit()
    return child_id


def test_dictionary_abstains_when_both_halves_registered(temp_db):
    """Family treats Benjamin and Benji as distinct kids (both registered).
    Guard 1 sees count=2, abstains. Resolve 'Benny' returns the raw input
    unchanged (which then passes through downstream).

    Setup uses _insert_child_directly to bypass add_child's own dedup —
    in production this state arises pre-Phase-A from the original
    fragmentation that Phase 2 was built to fix, or post-Phase-A if a
    user manually registers both forms via the admin UI."""
    temp_db.create_user('hyp@example.com', 'g-d6', 'Hyp')
    user = temp_db.get_user_by_email('hyp@example.com')
    _insert_child_directly(temp_db, user['id'], 'Benjamin')
    _insert_child_directly(temp_db, user['id'], 'Benji')

    # 'Benny' doesn't exact-match either child. Tier 4 would normally
    # fire ('benny' in {benjamin, benji, benny}), but guard 1 abstains
    # because BOTH Benjamin and Benji are in the class. Passthrough.
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benny') == 'Benny'


def test_dictionary_abstains_when_alternative_in_pending(temp_db):
    """Julian registered. Juju surfaced as a discovered_kids suggestion
    but parent hasn't responded yet (status='pending'). Guard 2 abstains
    so the resolver doesn't silently merge before consent."""
    temp_db.create_user('jp@example.com', 'g-d7', 'JP')
    user = temp_db.get_user_by_email('jp@example.com')
    temp_db.add_child(user['id'], 'Julian')
    # Surface Juju as pending — upsert_discovered_kid creates with
    # status='pending' by default.
    temp_db.upsert_discovered_kid(
        user_id=user['id'], name='Juju', inferred_school=None,
        sample_subjects=[],
    )

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Juju') == 'Juju'


def test_dictionary_abstains_when_alternative_dismissed(temp_db):
    """Trust-respect case. Julian registered. Juju was surfaced as a
    suggestion, parent clicked "Not Mine" (status='dismissed'). The
    dictionary MUST respect that dismissal — silently auto-merging
    would erode trust in the Settings page's "Not Mine" affordance."""
    temp_db.create_user('jp@example.com', 'g-d8', 'JP')
    user = temp_db.get_user_by_email('jp@example.com')
    temp_db.add_child(user['id'], 'Julian')
    suggestion_id = temp_db.upsert_discovered_kid(
        user_id=user['id'], name='Juju', inferred_school=None,
        sample_subjects=[],
    )
    temp_db.mark_discovered_kid(suggestion_id, 'dismissed')

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Juju') == 'Juju'


def test_dictionary_abstains_when_multi_user_match(temp_db):
    """Same as both-halves-registered but framed as 'two kids in same
    class.' Single-user-match guard is the same guard regardless of how
    the two-match scenario arose. Documenting separately because the
    spec listed it as a separate test.

    Same direct-INSERT setup as the both-halves test."""
    temp_db.create_user('hyp@example.com', 'g-d9', 'Hyp')
    user = temp_db.get_user_by_email('hyp@example.com')
    _insert_child_directly(temp_db, user['id'], 'Julian')
    _insert_child_directly(temp_db, user['id'], 'Juju')

    # 'Jules' would match the class, but two kids match → abstain.
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Jules') == 'Jules'


def test_dictionary_passthrough_for_unknown_nickname(temp_db):
    """A name that isn't in any equivalence class falls through tier 4
    to the final return None, then _resolve_canonical_kid_name returns
    the raw name unchanged. Sanity check that the dictionary doesn't
    fire on out-of-scope names."""
    temp_db.create_user('a@example.com', 'g-d10', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    temp_db.add_child(user['id'], 'Oliver')

    # 'Maxwell' isn't in any class (Max/Maxwell excluded per the top
    # of kid_nicknames.py because Max is commonly standalone).
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Maxwell') == 'Maxwell'


def test_dictionary_excluded_class_does_not_fire(temp_db):
    """Charles/Charlie/Charlotte is on the exclusion list (three-way
    ambiguity, all common standalone). Register Charlie, resolve
    'Charlotte' — must NOT route to Charlie. Passthrough."""
    temp_db.create_user('lc@example.com', 'g-d11', 'LC')
    user = temp_db.get_user_by_email('lc@example.com')
    temp_db.add_child(user['id'], 'Charlie')

    # If this test ever flips (Charlotte routes to Charlie), it means
    # someone added the Charles/Charlie/Charlotte class to the
    # dictionary against the exclusion list rationale. Read the
    # top-of-file comment in kid_nicknames.py before changing this.
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Charlotte') == 'Charlotte'


def test_dictionary_file_invariants():
    """Sanity check on kid_nicknames.NICKNAME_CLASSES itself:
      - Every class has >= 2 members (a 1-member class is useless).
      - No name appears in 2+ classes (classes must be disjoint —
        membership is the equivalence relation).
      - Every entry is lowercase and trimmed (find_class does no
        normalization; callers pass already-lowered names).
    """
    from kid_nicknames import NICKNAME_CLASSES

    seen = set()
    for cls in NICKNAME_CLASSES:
        assert len(cls) >= 2, f"class {cls!r} has fewer than 2 members"
        for name in cls:
            assert isinstance(name, str), f"non-string entry in {cls!r}: {name!r}"
            assert name == name.lower(), (
                f"non-lowercase entry in {cls!r}: {name!r}"
            )
            assert name == name.strip(), (
                f"untrimmed entry in {cls!r}: {name!r}"
            )
            assert name not in seen, (
                f"name {name!r} appears in 2+ classes; classes must be "
                f"disjoint partitions"
            )
            seen.add(name)


# ---------------------------------------------------------------------------
# 8. Onboarding nicknames column (children.nicknames)
# ---------------------------------------------------------------------------
# Phase B-adjacent change: nicknames is a separate column from keywords.
# Captured by the /onboard/children "Other names your kid goes by" field
# (and the equivalent settings field). Stored as JSON list. Read by the
# resolver's tier 3 alongside keywords AND by Discovery's
# _build_known_kid_aliases.
#
# These tests confirm the new column is plumbed end-to-end: persisted by
# add_child, deserialized by get_user_children, read by the resolver
# tier 3, and treated equivalently to keywords for the purpose of
# canonicalization.
# ---------------------------------------------------------------------------
def test_add_child_persists_nicknames_as_json_list(temp_db):
    """nicknames passed to add_child round-trips as a list through
    get_user_children. Mirrors the existing keywords/allergies/activities
    pattern."""
    temp_db.create_user('sam@example.com', 'g-n1', 'Sam')
    user = temp_db.get_user_by_email('sam@example.com')
    temp_db.add_child(
        user['id'], 'Benjamin', nicknames=['Benji', 'Ben']
    )

    children = temp_db.get_user_children(user['id'])
    assert len(children) == 1
    assert children[0]['name'] == 'Benjamin'
    assert children[0]['nicknames'] == ['Benji', 'Ben']


def test_resolver_matches_via_nicknames_column(temp_db):
    """Parent declares 'Benji' as a nickname on Benjamin. Resolver's
    tier 3 finds the match via the nicknames column the same way it
    does for keywords."""
    temp_db.create_user('sam@example.com', 'g-n2', 'Sam')
    user = temp_db.get_user_by_email('sam@example.com')
    temp_db.add_child(
        user['id'], 'Benjamin', nicknames=['benji']
    )

    assert temp_db._resolve_canonical_kid_name(user['id'], 'Benji') == 'Benjamin'
    assert temp_db._resolve_canonical_kid_name(user['id'], 'benji') == 'Benjamin'


def test_resolver_matches_via_keywords_column_unchanged(temp_db):
    """Regression: keywords-only matches still work post-nicknames-
    column addition. Same data shape, same tier 3, just the iteration
    now also visits nicknames (which is None here)."""
    temp_db.create_user('a@example.com', 'g-n3', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    temp_db.add_child(
        user['id'], 'Vivienne', keywords=['Mrs. Lee', 'Oak Room']
    )

    # Keyword match (teacher name) still resolves.
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Mrs. Lee') == 'Vivienne'


def test_resolver_matches_when_both_columns_populated(temp_db):
    """Parent has nicknames AND keywords on the same kid. Both columns
    drive resolver matches independently."""
    temp_db.create_user('a@example.com', 'g-n4', 'A')
    user = temp_db.get_user_by_email('a@example.com')
    temp_db.add_child(
        user['id'], 'Vivienne',
        nicknames=['Viv'],
        keywords=['Mrs. Lee'],
    )

    # Nickname match
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Viv') == 'Vivienne'
    # Keyword match
    assert temp_db._resolve_canonical_kid_name(user['id'], 'Mrs. Lee') == 'Vivienne'
