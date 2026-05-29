"""B-15: rule 2b (Reminder / Confirmation / Update / Clarification
emails) was skipping these emails entirely when subject suggested
they're follow-ups, even when the body restated the date. This caused
Mia / Sheera / Franny & Roma / Caroline birthday parties to be missing
from the look-ahead even though their dates were in the email body.

Anchor cases from Alix's 2026-05-29 inspect-emails audit:
  - "Reminder to RSVP to Mia's 7th Birthday Party" (May 31 in body)
    -> emitted only action item, NO event
  - "Update: Franny & Roma's 7th Birthday" (May 30 in body) -> same
  - "Caroline's 5th Birthday Party Reminder" (date in body) -> same
  - "You are confirmed for Sheera's 4th Birthday Party" (JSON-LD
    startDate in body) -> emitted NOTHING

Rewrite mirrors B-12's structure for rule 2e:
  STEP 1: ALWAYS check the body for an explicit date. If found,
          extract as event (with the date). For "Reminder to RSVP"
          subjects, also emit the standard RSVP action item alongside.
  STEP 2: ONLY if no date anywhere -> skip entirely.

Confirmation emails ("You are confirmed for X") with date in body
still emit the event so the parent sees it in look-ahead, but should
NOT emit a new RSVP action (the RSVP is already done).

Existing RSVP action items in the DB are NOT being retired — Alix's
2026-05-29 product call: those nags ARE useful when she hasn't RSVP'd.
The bug was the missing event, not the action item.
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


# ----- Rule 2b leads with the date check (positional) ----------

def test_rule_2b_leads_with_date_check_like_2e():
    """B-12 fixed rule 2e by leading with "check body for date".
    Rule 2b needs the same structural fix — currently buries 'skip'
    first with override as an afterthought."""
    src = _read_parser_source()
    idx = src.find('REMINDER / RSVP')
    assert idx > -1, 'expected rule 2b section to exist'
    rule_block = src[idx:idx + 3000]
    rule_lower = rule_block.lower()

    date_check_markers = (
        'if the body contains an explicit',
        'if the body has an explicit',
        'first, check the body',
        'check the body for',
        'always check the body',
        'is there a date in the body',
        'look in the body for',
        'check first',
        'step 1',
    )
    fallback_markers = (
        'skip entirely',
        'skip the email',
        'do not extract',
        "don't extract",
    )
    first_date = min(
        (rule_lower.find(m) for m in date_check_markers if m in rule_lower),
        default=-1,
    )
    first_fallback = min(
        (rule_lower.find(m) for m in fallback_markers if m in rule_lower),
        default=-1,
    )
    assert first_date > -1, 'rule 2b must include a "check body for date" step'
    assert first_fallback > -1, 'rule 2b must still have the skip fallback'
    assert first_date < first_fallback, (
        f'rule 2b: date check at char {first_date} must come BEFORE '
        f'the skip fallback at char {first_fallback}'
    )


# ----- Rule 2b recognizes follow-up subject patterns -------------

def test_rule_2b_recognizes_confirmed_and_update_patterns():
    """5 of 11 Paperless Post emails in Alix's 2026-05-29 audit had
    subjects like "You are confirmed for X" / "Update: X" /
    "Clarification: X" and emitted nothing. Rule 2b should explicitly
    call out these patterns so the LLM knows the date-check applies
    to all follow-up shapes, not just literal "Reminder:"."""
    src = _read_parser_source().lower()
    confirmation_patterns = (
        'you are confirmed',
        'confirmed for',
        'update:',
        'clarification',
    )
    found = sum(1 for p in confirmation_patterns if p in src)
    assert found >= 2, (
        f'rule 2b should name at least 2 follow-up subject patterns '
        f'(Confirmed / Update / Clarification), got {found}'
    )


# ----- Rule 2b recognizes JSON-LD startDate signal --------------

def test_rule_2b_recognizes_jsonld_startdate_signal():
    """The "You are confirmed" Paperless Post emails carry schema.org
    JSON-LD with startDate. Rule 2b should treat that as a date signal
    just like rule 2e does."""
    src = _read_parser_source().lower()
    assert 'startdate' in src, (
        'rule 2b should recognize schema.org "startDate" JSON-LD as a '
        'date signal so confirmation emails surface the event'
    )


# ----- Rule 2b explicitly says "extract event" when date found --

def test_rule_2b_says_extract_event_when_date_found():
    """The rule should be unambiguous: when the body has a date, emit
    an event. Not just 'don't skip', but actively 'extract event'."""
    src = _read_parser_source()
    idx = src.find('REMINDER / RSVP')
    rule_block = src[idx:idx + 3000]
    rule_lower = rule_block.lower()

    extract_markers = (
        'extract as event',
        'extract as a real event',
        'extract a real event',
        'extract the event',
        'extract it as an event',
        'emit an event',
        'emit the event',
        'create an event',
    )
    assert any(m in rule_lower for m in extract_markers), (
        'rule 2b must explicitly instruct event extraction when the '
        'date is found in the body'
    )


# ----- Anchor case from Alix's audit referenced in the rule -----

def test_rule_2b_names_the_anchor_case():
    """Future readers (LLM included) shouldn't need to dig through
    history to know why this rule is structured this way. The 2026-
    05-29 anchor — confirmation-shaped Paperless Post emails missing
    events — should be named in the rule."""
    src = _read_parser_source().lower()
    assert ('mia' in src or 'sheera' in src or 'paperless post'
            in src and '2026-05-29' in src), (
        'rule should include an anchor reference to the 2026-05-29 '
        'audit so the LLM and future maintainers know what bug this '
        'is preventing'
    )


# ----- Confirmation emails should NOT emit a new RSVP action ----

def test_rule_2b_distinguishes_rsvp_request_vs_confirmation():
    """A 'Reminder to RSVP' email is asking the parent to act. A
    'You are confirmed for X' email is post-RSVP. The rule should
    distinguish them so confirmation emails only emit the event and
    don't pile on a duplicate RSVP nag."""
    src = _read_parser_source().lower()
    # Look for guidance distinguishing the two cases
    distinction_markers = (
        'you are confirmed',
        'already rsvp',
        'post-rsvp',
        'confirmation',
        'no new action',
        'event only',
    )
    found = sum(1 for m in distinction_markers if m in src)
    assert found >= 2, (
        f'rule 2b should distinguish RSVP-request follow-ups from '
        f'post-RSVP confirmation emails so the latter don\'t emit a '
        f'duplicate "Open invitation" action. Found {found} markers.'
    )
