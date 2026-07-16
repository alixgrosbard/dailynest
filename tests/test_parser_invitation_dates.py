"""B-12 regression: when an invitation-service email (Paperless Post,
Evite, Greenvelope, Partiful, Punchbowl) has the date IN THE BODY,
the parser MUST extract it as an event — not fall back to the
"Open invitation to RSVP" action item.

Anchor case from Alix's 2026-05-29 digest: 4 birthday parties this
weekend (Roma & Franny Sat May 30, Mia Sun May 31, Sheera Sun May 31)
were all missing as events, only present as the "Open Paperless Post
invitation to RSVP" action item — even though each email's plain-text
body has a "** When" block with the date in plain-text.

Root cause: rule 2e in the parser prompt has a long block telling the
LLM "Paperless Post → action item" and the override "IF body contains
explicit Month Day, extract event normally" is the LAST sentence. The
LLM is keying on the service name and missing the override.

These tests guard:
- The "date in body wins" rule appears EARLY in 2e (the first
  guidance the LLM reads about invitation emails)
- The "** When" pattern is explicitly called out (it's the structured
  marker Paperless Post / Evite / Greenvelope all use)
- The abbreviated weekday format "Sat. May. 30" is recognized as a date
- The 4 service names are all named
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def _read_parser_source() -> str:
    src_path = os.path.join(
        os.path.dirname(__file__), '..', 'claude_parser.py'
    )
    with open(src_path, 'r', encoding='utf-8') as f:
        return f.read()


# ----- "Date in body wins" must lead the rule --------------------

def test_invitation_rule_leads_with_date_check():
    """When the LLM reads rule 2e, the FIRST guidance should be 'check
    the body for an explicit date — if found, extract as event'. The
    fallback 'no date in body → action item' should be SECOND."""
    src = _read_parser_source()
    # Find the start of rule 2e — there are multiple "2e" markers due
    # to numbering drift, so anchor on the unique phrase.
    idx = src.find('INVITATION')
    assert idx > -1, 'expected the INVITATION rule to exist somewhere'
    rule_block = src[idx:idx + 2500]  # ~2500 chars covers the rule
    # Find positions of the two guidance halves
    date_check_markers = (
        'if the body contains an explicit',
        'if the body has an explicit',
        'first, check the body',
        'check the body for',
        'always check the body',
        'if the email body contains',
        'is there a date in the body',
        'look in the body for',
        'check first',
        'date in the body',
    )
    fallback_markers = (
        'action item, not event',
        'open <service> invitation',
        'open greenvelope',
        'open paperless post',
    )
    first_date_pos = min(
        (rule_block.lower().find(m) for m in date_check_markers if m in rule_block.lower()),
        default=-1,
    )
    first_fallback_pos = min(
        (rule_block.lower().find(m) for m in fallback_markers if m in rule_block.lower()),
        default=-1,
    )
    assert first_date_pos > -1, (
        'invitation rule must include a "check the body for an explicit date" check'
    )
    assert first_fallback_pos > -1, (
        'invitation rule must still mention the action-item fallback'
    )
    assert first_date_pos < first_fallback_pos, (
        f'the "date in body wins" check must appear BEFORE the action-item '
        f'fallback in the rule. date-check at char {first_date_pos}, '
        f'fallback at char {first_fallback_pos}'
    )


# ----- "** When" section pattern -----------------------------

def test_when_section_pattern_is_called_out():
    """Paperless Post / Evite / Greenvelope all use a "** When" block
    in their plain-text body. The parser prompt should explicitly name
    this pattern as a strong date signal."""
    src = _read_parser_source().lower()
    assert '** when' in src or 'when:' in src or '"when"' in src, (
        'rule should call out the "** When" pattern that invite services use'
    )


# ----- Abbreviated weekday format ------------------------------

def test_abbreviated_weekday_format_recognized():
    """The Paperless Post date format is 'Sat. May. 30' or 'Sun. May.
    31' — abbreviated weekday + abbreviated month with periods. Make
    sure this format appears as a recognized date pattern."""
    src = _read_parser_source()
    # At least one example of this format in the rule
    assert ('Sat. May' in src or 'Sun. May' in src
            or 'Sat.' in src and 'May.' in src), (
        'rule should include an example of the abbreviated weekday '
        'format used by Paperless Post / Evite invites'
    )


# ----- All 4 invitation services named --------------------------

def test_all_invitation_services_named():
    src = _read_parser_source().lower()
    for svc in ('paperless post', 'evite', 'greenvelope', 'partiful', 'punchbowl'):
        assert svc in src, f'rule should name {svc} as an invitation service'


# ----- The override is decisive (not a suggestion) -------------

def test_override_is_decisive():
    """The override clause must use decisive language ('MUST extract',
    'always', 'no matter') so the LLM doesn't treat it as a soft
    suggestion to be overridden by the action-item pattern."""
    src = _read_parser_source().lower()
    # Find a sentence about the date check
    decisive_markers = (
        'must extract as event',
        'always extract as event',
        'extract as a real event',
        'must extract a real event',
        'always emit an event',
        'always create an event',
        'extract the event',
    )
    assert any(m in src for m in decisive_markers), (
        'override should use decisive language so the LLM treats '
        'date-in-body as a hard signal, not a soft hint'
    )


# ----- Host-note description must be omitted (2026-07-16 class fix) ------

def test_invitation_description_is_logistics_only():
    """The parser prompt must tell the LLM that an invitation event's
    description carries LOGISTICS ONLY and the host's casual personal
    message must be omitted (leave the description empty rather than quote
    the host). Founder anchor: 'Omg golf cart riding??' was rendered daily
    as the description of Lucie's pool party."""
    src = _read_parser_source().lower()
    assert 'logistics only' in src, (
        'invitation rule should say the description field is LOGISTICS ONLY'
    )
    # The host's personal/casual message must be explicitly called out as
    # something to omit.
    assert ("host's personal message" in src
            or 'personal message' in src), (
        "rule should name the host's personal message as the thing to omit"
    )
    assert ('omit' in src or 'leave the description empty' in src), (
        'rule should instruct the LLM to omit / leave-empty rather than quote'
    )


def test_invitation_description_names_the_anchor():
    """The founder anchor 'Omg golf cart riding??' should appear as the
    concrete example so the rule is unambiguous about what a host note is."""
    src = _read_parser_source().lower()
    assert 'golf cart' in src, (
        'rule should include the founder anchor as a concrete host-note example'
    )
