"""ACTIVITY_ROUTING_AGE_BOUND — the ACTIVITY ROUTING prompt clause stops
matching the PROVIDER and stops forbidding abstention.

THE DEFECT (measured on a live account 2026-08-06). Attribution is an
abstention ratchet: four mechanisms turn "we don't know which kid this is" into
a specific kid's name and zero turn a name back. Every prior is a positive-only
similarity signal — each asks "which kid is this most like?", none can answer
"this is not about a child at all" — so the kid with the broadest semantic reach
becomes a fixed point and absorbs everything. On that account the middle child
held 174 live events against 39 and 32 for the two siblings, and the pile
included a members' club cocktail evening, a 21:30 film screening, a TEACHER
certification course, a session labelled ages 18-23, and an adult investing
seminar — all routed to a nine-year-old, and one of them led the day's subject
line.

Two defects in the one clause at claude_parser._build_child_assignment_block:
  1. The match unit was the PROVIDER. An organisation a child attends also runs
     teacher training, 18+ divisions, member socials, evening screenings,
     galas and adult lectures. Matching the org routed all of it to that child.
  2. It carried an explicit ANTI-abstention command ("Do not reassign to
     'Family' just because the email does not name the child explicitly"),
     which forbids the exact behaviour the Radar post-mortem concluded we want
     (docs/DIGEST_QUALITY_PLAYBOOK_2026-06-27.md:196-200).

WHY THESE TESTS ASSERT ON PROMPT BYTES AND NEVER ON MODEL OUTPUT. The model
disagrees with itself at zero code change, so an output assertion proves
nothing and fails randomly — that is how a previous "byte-identical" claim on
this repo shipped with 336 diffs. Every assertion below is on the string we
send.

NON-VACUITY. The clause only renders when a child carries a typed `activities`
value; the neighbouring historical clause only renders when entity rows exist.
`tests/fixtures_activity_routing.py` supplies both, and
`TestFixtureIsNotVacuous` proves it rather than assuming it.

WHAT THESE TESTS CANNOT TELL YOU. Byte-level tests prove what we SEND. They
cannot show that a kid-name -> Family move is free, and it is not: it makes the
row newly eligible for `family_filters.apply_family_noise_guard` (Family-only by
construction, ON in production, recoverable hides) and it drops
`database._kid_scope_set`'s sibling-dedup disjointness. Those costs are the
reason the flip needs a real-model bench and a family_noise hide-volume watch,
not a green suite. See `claude_parser._activity_routing_age_bound_enabled`.

SCOPE. Everything here lives inside `if any_activities:`, so a family with
historical entities but no typed activities is untouched by the flag.
"""

import difflib
import os
import unittest
from pathlib import Path

import claude_parser
from tests.fixtures_activity_routing import (FIXTURE_CHILDREN, FakeEntityDB,
                                             build_parser)

FLAG = 'ACTIVITY_ROUTING_AGE_BOUND'
GOLDEN = (Path(__file__).parent / "fixtures"
          / "child_assignment_block_off_golden.txt")

# The golden stores (child_rule, profiles_block) joined by this marker so one
# file freezes BOTH halves of the function's return value.
JOIN = "\n@@BLOCK@@\n"


def _block_text(children=None, db=None):
    """The full output of the function under change, as one comparable blob."""
    parser = claude_parser.ClaudeParser(
        known_children=(FIXTURE_CHILDREN if children is None else children),
        user_id='u-fixture',
        db=(FakeEntityDB() if db is None else db),
    )
    rule, profiles = parser._build_child_assignment_block()
    return rule + JOIN + profiles


def _changed_lines(before: str, after: str):
    """Unified-diff lines that actually changed, headers excluded."""
    out = []
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(),
                                     lineterm='', n=0):
        if line.startswith('+++') or line.startswith('---'):
            continue
        if line.startswith('@@'):
            continue
        if line.startswith('+') or line.startswith('-'):
            out.append(line)
    return out


class _EnvCase(unittest.TestCase):
    """Save/restore the flag around every test so ordering can't leak state."""

    def setUp(self):
        self._saved = os.environ.get(FLAG)
        os.environ.pop(FLAG, None)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(FLAG, None)
        else:
            os.environ[FLAG] = self._saved


class TestFixtureIsNotVacuous(_EnvCase):
    """If the fixture failed to trigger the clause, every other test in this
    file would pass while comparing two strings that never contained the thing
    under test. Prove the trigger conditions are live."""

    def test_golden_actually_contains_the_clause(self):
        golden = GOLDEN.read_text()
        self.assertIn('ACTIVITY ROUTING:', golden)

    def test_golden_actually_contains_historical_entities(self):
        # any_historical must be True, i.e. the fake DB really returned rows.
        golden = GOLDEN.read_text()
        self.assertIn('HISTORICAL CONTEXT ROUTING:', golden)
        self.assertIn('known instructors/teachers/coaches:', golden)

    def test_fixture_is_a_multi_kid_family_with_typed_activities(self):
        self.assertGreaterEqual(len(FIXTURE_CHILDREN), 2)
        with_activities = [c for c in FIXTURE_CHILDREN if c.get('activities')]
        self.assertGreaterEqual(len(with_activities), 2)

    def test_fixture_covers_all_three_grade_states(self):
        """The grade roster has three legs and each needs a specimen, or the
        roster tests pass on one path and prove nothing about the others:
        current_grade set, current_grade blank with the legacy INTEGER, and
        neither."""
        text = [(c.get('current_grade') or '') for c in FIXTURE_CHILDREN]
        legacy = [c.get('grade') for c in FIXTURE_CHILDREN]
        self.assertTrue(any(t for t in text))
        self.assertTrue(any(not t and g not in (None, '')
                            for t, g in zip(text, legacy)))
        self.assertTrue(any(not t and g in (None, '')
                            for t, g in zip(text, legacy)))

    def test_clause_disappears_without_activities(self):
        """The `any_activities` gate is real, not decorative — strip the typed
        activities and the clause is gone. This is what makes the presence of
        the clause in the golden meaningful."""
        stripped = [{k: v for k, v in c.items() if k != 'activities'}
                    for c in FIXTURE_CHILDREN]
        self.assertNotIn('ACTIVITY ROUTING:', _block_text(children=stripped))
        os.environ[FLAG] = '1'
        self.assertNotIn('ACTIVITY ROUTING:', _block_text(children=stripped))


class TestOffIsByteIdenticalToGolden(_EnvCase):
    """The golden was generated from `git show origin/main:claude_parser.py` —
    the PRE-change code — and the generator asserted the working tree's OFF
    path reproduced it before writing the file. These tests keep it that way."""

    def test_unset_matches_golden(self):
        self.assertEqual(_block_text(), GOLDEN.read_text())

    def test_explicit_off_matches_golden(self):
        for val in ('0', 'false', 'no', 'off', ''):
            with self.subTest(val=val):
                os.environ[FLAG] = val
                self.assertEqual(_block_text(), GOLDEN.read_text())

    def test_garbage_value_matches_golden(self):
        # House env_flag semantics for a default-OFF flag: anything that isn't
        # an explicit truthy token is OFF.
        os.environ[FLAG] = 'maybe'
        self.assertEqual(_block_text(), GOLDEN.read_text())


class TestOnChangesOnlyTheActivityRoutingLines(_EnvCase):

    def _on_off(self):
        os.environ.pop(FLAG, None)
        off = _block_text()
        os.environ[FLAG] = '1'
        on = _block_text()
        return off, on

    def test_on_actually_differs(self):
        off, on = self._on_off()
        self.assertNotEqual(off, on)

    def test_every_changed_line_is_an_activity_routing_line(self):
        off, on = self._on_off()
        changed = _changed_lines(off, on)
        self.assertTrue(changed, "flag ON produced no diff at all")
        for line in changed:
            self.assertIn('ACTIVITY ROUTING', line,
                          f"flag ON moved a line outside its own clause: {line!r}")

    def test_exactly_one_line_out_one_line_in(self):
        off, on = self._on_off()
        changed = _changed_lines(off, on)
        removed = [ln for ln in changed if ln.startswith('-')]
        added = [ln for ln in changed if ln.startswith('+')]
        self.assertEqual(len(removed), 1)
        self.assertEqual(len(added), 1)

    def test_neighbouring_clauses_are_untouched(self):
        off, on = self._on_off()
        for marker in ('ALLERGY ROUTING:', 'HISTORICAL CONTEXT ROUTING:',
                       'SCHOOL ROUTING:', 'CHILDREN IN THIS FAMILY'):
            with self.subTest(marker=marker):
                self.assertIn(marker, off)
                self.assertIn(marker, on)
                # the clause line itself must be identical in both
                off_line = [l for l in off.splitlines() if marker in l]
                on_line = [l for l in on.splitlines() if marker in l]
                self.assertEqual(off_line, on_line)


class TestOnClauseContent(_EnvCase):
    """What the narrowed clause must and must not say. Still prompt bytes."""

    def setUp(self):
        super().setUp()
        os.environ[FLAG] = '1'
        self.clause = [l for l in _block_text().splitlines()
                       if l.startswith('ACTIVITY ROUTING:')][0]

    def test_anti_abstention_command_is_gone(self):
        self.assertNotIn('Do not reassign to "Family"', self.clause)

    def test_family_is_permitted_when_the_item_is_not_about_a_child(self):
        self.assertIn('"Family"', self.clause)

    def test_provider_match_is_kept(self):
        # narrowing, not deleting: the ballet/dance-studio example survives.
        self.assertIn('ballet', self.clause)
        self.assertIn('dance studio', self.clause)

    def test_match_unit_is_the_item(self):
        low = self.clause.lower()
        self.assertIn('item', low)
        self.assertIn('age', low)

    def test_adult_programming_is_enumerated_as_a_class(self):
        low = self.clause.lower()
        for shape in ('certification', 'adult', 'member', 'cocktail',
                      'screening', 'tour', 'gala', 'seminar'):
            with self.subTest(shape=shape):
                self.assertIn(shape, low)

    def test_grade_roster_is_emitted_so_age_means_something(self):
        """The clause tells the model to judge "a child of that child's age",
        and the profiles block never emits an age (name / school / class /
        keywords / activities / allergies only). Without this the model can
        only infer age from a class code like "4B"."""
        self.assertIn('Grades on file', self.clause)
        self.assertIn('Nell: 4th', self.clause)

    def test_grade_roster_reads_current_grade_then_legacy_integer(self):
        """Same read order as the grade-mismatch guard. Wren has an empty
        current_grade and the legacy INTEGER column, and must still appear."""
        self.assertIn('Wren: grade 1', self.clause)

    def test_grade_roster_omits_a_kid_with_no_grade_rather_than_guessing(self):
        """Otto has neither field. Absence of a grade is not evidence of one."""
        roster = self.clause.split('Grades on file', 1)[1].split('.')[0]
        self.assertNotIn('Otto', roster)

    def test_grade_sentence_is_omitted_entirely_when_no_kid_has_a_grade(self):
        """Fail-open: a family with no grades on file still gets the clause,
        just without a roster. It must not emit an empty or dangling list."""
        no_grades = [{k: v for k, v in c.items()
                      if k not in ('grade', 'current_grade')}
                     for c in FIXTURE_CHILDREN]
        clause = [l for l in _block_text(children=no_grades).splitlines()
                  if l.startswith('ACTIVITY ROUTING:')][0]
        self.assertNotIn('Grades on file', clause)
        self.assertIn('could plausibly be about a child', clause)

    def test_historical_context_routing_is_explicitly_subordinated(self):
        """HISTORICAL CONTEXT ROUTING sits LATER in the same block and calls a
        known instructor / place / activity match a "strong signal" — but those
        are provider-level facts, exactly the evidence type this clause just
        said does not settle the item. Unreconciled, the older clause wins on
        force and position, and the fix would under-deliver."""
        for phrase in ('known instructors', 'known places', 'known activities',
                       'HISTORICAL CONTEXT ROUTING'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.clause)
        self.assertIn('does not override this test', self.clause)

    def test_the_clause_it_subordinates_still_exists_to_be_subordinated(self):
        """If HISTORICAL CONTEXT ROUTING is ever renamed or removed, the
        reference above becomes a dangling instruction. Fail loudly here."""
        block = _block_text()
        self.assertIn('HISTORICAL CONTEXT ROUTING:', block)
        self.assertIn('strong signals', block)

    def test_no_organisation_is_named(self):
        """Generalise via signals + context + the model. A named org here would
        be the per-org list the rule moratorium forbids."""
        low = self.clause.lower()
        for org in ('colony club', 'ailey', 'school of american ballet',
                    'jcc', 'girl scouts', 'chinatown'):
            with self.subTest(org=org):
                self.assertNotIn(org, low)

    def test_clause_is_a_single_prompt_line(self):
        """Both variants must be one line, or the diff assertion above stops
        meaning what it says."""
        self.assertEqual(len(self.clause.splitlines()), 1)


# --------------------------------------------------------------------------
# FULL-PROMPT coverage. The tests above compare the function's own output; this
# one compares the entire ~65KB string handed to messages.create, so a change
# that leaked into any other part of the extraction prompt would show up.
# --------------------------------------------------------------------------

class _Sentinel(Exception):
    pass


class _RecordingMessages:
    def __init__(self, owner):
        self.owner = owner

    def create(self, **kw):
        self.owner.prompt = kw['messages'][0]['content']
        raise _Sentinel()


class _RecordingClient:
    """Captures the prompt and aborts before any network call."""

    def __init__(self):
        self.prompt = None
        self.messages = _RecordingMessages(self)


_EMAILS = [{
    'id': 'm1',
    'subject': 'Fall session details',
    'from': 'studio@example.org',
    'date': '2026-08-06',
    'body': 'Fall ballet begins September 8. Teacher certification runs Sept 12.',
}]


def _full_prompt():
    parser = build_parser(claude_parser)
    # Pin the replay clock so TODAY'S DATE cannot make the comparison flaky.
    parser.as_of_date = '2026-08-06'
    client = _RecordingClient()
    parser.client = client
    try:
        parser._parse_batch_single(_EMAILS)
    except _Sentinel:
        pass
    return client.prompt


class TestFullPromptDiff(_EnvCase):

    def test_full_prompt_contains_the_clause(self):
        prompt = _full_prompt()
        self.assertIsNotNone(prompt)
        self.assertIn('ACTIVITY ROUTING:', prompt)

    def test_unset_and_explicit_off_produce_identical_full_prompts(self):
        os.environ.pop(FLAG, None)
        unset = _full_prompt()
        os.environ[FLAG] = '0'
        off = _full_prompt()
        self.assertEqual(unset, off)

    def test_on_changes_only_activity_routing_lines_in_the_full_prompt(self):
        os.environ.pop(FLAG, None)
        off = _full_prompt()
        os.environ[FLAG] = '1'
        on = _full_prompt()
        changed = _changed_lines(off, on)
        self.assertTrue(changed, "flag ON produced no diff in the full prompt")
        for line in changed:
            self.assertIn('ACTIVITY ROUTING', line,
                          f"flag ON moved a line outside its own clause: {line!r}")


class TestFlagIsRegistered(unittest.TestCase):
    """A flag missing from _KNOWN_FLAGS cannot be read off /admin/flags, which
    is the only honest source of truth for what is live."""

    def test_flag_is_in_known_flags(self):
        import web_server
        names = [n for (n, _kind, _chain) in web_server._KNOWN_FLAGS]
        self.assertIn(FLAG, names)

    def test_flag_is_registered_as_a_default_off_bool(self):
        import web_server
        entry = [e for e in web_server._KNOWN_FLAGS if e[0] == FLAG][0]
        self.assertEqual(entry[1], 'bool')
        self.assertIsNone(entry[2])


if __name__ == '__main__':
    unittest.main()
