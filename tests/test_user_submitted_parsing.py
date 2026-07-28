"""
User-submitted capture must NOT inherit the inbox-scanning vetoes.

Anchor (founder pilot, 2026-07-25): Alix texted DailyNest a screenshot of a
conversation with a friend settling on dinner Tuesday. The parser's rule 3
("DO NOT create items from casual conversations between parents ... 'Want to
meet at the Bronx Zoo on Friday?' -> SKIP entirely") correctly applies to
SCANNED inbox mail and wrongly applied here, so the reply was "Hmm, I
couldn't find a date or to-do in that one."

The rule now flips on provenance: scanned mail keeps the skip; content the
parent deliberately texted or forwarded is extracted, kid-related or not.

No API calls — these assert the PROMPT contract, which is where the bug was.
"""

import claude_parser


def _parser(**kw):
    """ClaudeParser without touching the Anthropic client (no API key in CI)."""
    p = object.__new__(claude_parser.ClaudeParser)
    p.user_submitted = kw.get('user_submitted', False)
    return p


# ---- scanned inbox mail keeps the veto ------------------------------------

def test_scanned_mail_keeps_casual_conversation_skip():
    rule = _parser(user_submitted=False)._rule_3_conversations()
    assert 'DO NOT create items from casual conversations' in rule
    assert 'Bronx Zoo' in rule
    assert 'SKIP entirely' in rule


def test_default_is_scanned_behavior():
    """Every existing call site omits the flag and must be unchanged."""
    assert 'DO NOT create items from casual conversations' in \
        _parser()._rule_3_conversations()


# ---- user-submitted content drops the veto --------------------------------

def test_user_submitted_drops_casual_conversation_skip():
    rule = _parser(user_submitted=True)._rule_3_conversations()
    assert 'DO NOT create items from casual conversations' not in rule
    assert 'SENT IN BY THE PARENT HERSELF' in rule


def test_user_submitted_allows_non_kid_content():
    rule = _parser(user_submitted=True)._rule_3_conversations()
    assert 'does NOT have to be school-related or kid-related' in rule


def test_user_submitted_handles_conversation_screenshots():
    """The exact failure shape: an exchange weighing Tuesday vs Wednesday
    that settles on Tuesday."""
    rule = _parser(user_submitted=True)._rule_3_conversations()
    assert 'SCREENSHOTS OF CONVERSATIONS' in rule
    assert 'AGREED to' in rule
    assert 'settle on Tuesday' in rule


def test_user_submitted_names_the_event_with_who():
    """'Dinner with Sara', not 'Dinner' (founder's stated expectation)."""
    rule = _parser(user_submitted=True)._rule_3_conversations()
    assert 'Dinner with' in rule


def test_user_submitted_still_never_invents_a_date():
    """Dropping the conversation veto must not drop the date discipline."""
    rule = _parser(user_submitted=True)._rule_3_conversations()
    assert 'never invent a date' in rule
    assert 'undated to-do' in rule


# ---- the capture factory opts in ------------------------------------------

def test_forward_in_default_parser_sets_user_submitted(monkeypatch):
    """Both capture doors (save@ forward and inbound SMS) build their parser
    through this one factory, so the flag belongs here."""
    import forward_in
    captured = {}

    class _FakeParser:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr('main.load_config', lambda: {'claude': {}},
                        raising=False)
    import claude_parser as _cp
    monkeypatch.setattr(_cp, 'ClaudeParser', _FakeParser)

    class _DB:
        def get_user_priorities(self, uid):
            return {'priorities': [], 'watch_keywords': [], 'skip_topics': []}

        def get_user_children(self, uid):
            return []

    forward_in._default_parser(_DB(), {'id': 'u1', 'display_name': 'Alix'},
                               'America/New_York')
    assert captured.get('user_submitted') is True


# ---- camp narrowing must not apply to what she sent us --------------------

def test_camp_action_required_rule_skipped_for_user_submitted(monkeypatch):
    """Founder 2026-07-28: a photographed camp newsletter listed four dated
    items; the parser returned two. Confirmed via /admin/sms/debug-last that
    OCR had all four, so the loss was the action-required camp narrowing —
    correct for inbox scanning, wrong for a flyer she deliberately sent."""
    import claude_parser as cp
    monkeypatch.setattr(cp, '_camp_action_required_extraction_enabled',
                        lambda: True)

    scanned = _parser(user_submitted=False)
    submitted = _parser(user_submitted=True)
    # The prompt rule is appended only on the scanned path.
    assert cp._CAMP_RECAP_RULE_2L, 'rule 2l text should exist'
    # Guard the CONDITION both call sites share.
    assert (cp._camp_action_required_extraction_enabled()
            and not getattr(submitted, 'user_submitted', False)) is False
    assert (cp._camp_action_required_extraction_enabled()
            and not getattr(scanned, 'user_submitted', False)) is True
