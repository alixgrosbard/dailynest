"""Fixture for the ACTIVITY_ROUTING_AGE_BOUND prompt tests.

NON-VACUITY IS THE WHOLE POINT OF THIS FILE. The ACTIVITY ROUTING clause only
renders when at least one child carries a typed `activities` value
(`any_activities`), and the HISTORICAL CONTEXT ROUTING clause only renders when
`_format_historical_entities` returns lines (`any_historical`). A fixture that
misses either condition makes both prompt tests pass while proving nothing —
the clause under test would simply never appear in the string being compared.
So this family has BOTH: three kids with typed activities, and a fake entity DB
that returns real person/place/activity rows.

The shape mirrors the live defect: a multi-kid household where one kid's
activity list gives her the broadest semantic reach, which is exactly the kid
the abstention ratchet turns into a fixed point.
"""

FIXTURE_CHILDREN = [
    {
        'name': 'Nell',
        'school': 'Ridgeway Academy',
        'class_identifier': '4B',
        'keywords': ['Nellie', 'Eleanor'],
        'activities': ['ballet', 'swim team', 'piano'],
        # current_grade (TEXT) is what the Settings inline-grades UI writes and
        # what the grade-mismatch guard reads first.
        'current_grade': '4th',
    },
    {
        'name': 'Wren',
        'school': 'Ridgeway Academy',
        'class_identifier': '1A',
        'keywords': 'Wrennie',
        'activities': ['soccer'],
        # Legacy INTEGER `grade` only, with current_grade blank — exercises the
        # fallback leg of the same read order.
        'current_grade': '',
        'grade': 1,
    },
    {
        'name': 'Otto',
        'school': 'Halstead Day School',
        'class_identifier': 'K',
        'activities': ['chess club'],
        'allergies': ['peanuts'],
        # No grade on file at all — the roster must simply omit Otto rather
        # than invent an age.
    },
]


class FakeEntityDB:
    """Minimal stand-in for Database, exposing only what
    `_format_historical_entities` calls. Deterministic per child so the golden
    is stable."""

    _ROWS = {
        'Nell': {
            'person': [{'name': 'Miss Odile', 'role_hint': 'ballet teacher'},
                       {'name': 'Coach Varga', 'role_hint': 'swim'}],
            'place': [{'name': 'Studio 3'}, {'name': 'Northside Pool'}],
            'activity': [{'name': 'winter recital rehearsal'}],
        },
        'Wren': {
            'person': [{'name': 'Coach Ellis', 'role_hint': 'soccer'}],
            'place': [{'name': 'Fielder Park Pitch 7'}],
            'activity': [],
        },
        'Otto': {
            'person': [],
            'place': [{'name': 'Halstead Lower School'}],
            'activity': [{'name': 'chess ladder'}],
        },
    }

    def list_entities_for_child(self, user_id, child_name, entity_type=None,
                                limit=6):
        return list(self._ROWS.get(child_name, {}).get(entity_type, []))[:limit]

    # --- stubs so the FULL-prompt test is deterministic and warning-free. ---
    # `_parse_batch_single` also asks for kid-history priors and sender-kid
    # bindings. Both are fail-soft, but leaving them missing prints a warning
    # and leans on exception handling for prompt content, which is not a
    # property a byte-comparison test should depend on. Empty = those blocks
    # contribute nothing, so the only variable left is ACTIVITY ROUTING.
    def get_child_history(self, user_id, child_name=None, **kw):
        return []

    def list_sender_kid_bindings_grouped(self, user_id, limit=30):
        return []


def build_parser(parser_module, db=None, user_id='u-fixture'):
    """Construct a ClaudeParser over the fixture family."""
    return parser_module.ClaudeParser(
        known_children=FIXTURE_CHILDREN,
        user_id=user_id,
        db=db if db is not None else FakeEntityDB(),
    )
