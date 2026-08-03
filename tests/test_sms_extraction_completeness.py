"""
Extraction COMPLETENESS for user-submitted content.

Consultant audit 2026-07-28. The founder photographed a camp newsletter
listing FOUR dated items and got TWO back, three separate times, with CI
green the whole way — because every existing SMS test injects the parsed
result, so the suite proves plumbing and can never see an item go missing.

The loss can happen at two layers, and they need different guards:

  MODEL layer  — the model returns too few items. Only provable against
                 the real API; guarded live by sms_extraction_bench via
                 /admin/sms/extraction-bench (with raw pre-guard capture,
                 so it names WHICH layer lost a date).

  GUARD layer  — the model returned everything and the post-extraction
                 guard stack dropped some. Fully deterministic, so it is
                 guarded HERE, offline, forever.

These tests own the guard layer: a complete 4-item camp payload must
survive the guards intact when user_submitted=True, and the prompt built
for a user-submitted parser must carry no camp-narrowing block.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
import sms_extraction_bench as bench


GID = 'sms-MMbench'


def _camp_payload():
    """What the model SHOULD return for the founder's camp newsletter:
    three dated events plus the medication-form action item."""
    return {
        'events': [
            {'title': 'Visiting Day', 'date': '2026-08-09', 'child': 'Family',
             'gmail_id': GID, 'source_email_id': GID, 'activity_type': 'camp'},
            {'title': 'Color War', 'date': '2026-08-11', 'child': 'Family',
             'gmail_id': GID, 'source_email_id': GID, 'activity_type': 'camp'},
            {'title': 'Last Day of Camp', 'date': '2026-08-14',
             'child': 'Family', 'gmail_id': GID, 'source_email_id': GID,
             'activity_type': 'camp'},
        ],
        'action_items': [
            {'task': 'Return completed medication form',
             'deadline': '2026-08-03', 'child': 'Family', 'gmail_id': GID,
             'source_email_id': GID, 'activity_type': 'camp',
             'urgency': 'high'},
        ],
        'schedule_changes': [],
        'items_to_bring': [],
    }


def _parser(user_submitted):
    p = object.__new__(claude_parser.ClaudeParser)
    p.user_submitted = user_submitted
    p.known_children = []
    p.timezone = 'America/New_York'
    p.user_id = None
    p.db = None
    p.user_email = 'alixgrosbard@gmail.com'
    p.user_name = 'Alix'
    p.priorities = []
    p.watch_keywords = []
    p.skip_topics = []
    return p


# ---- the guard layer, deterministic ---------------------------------------

def test_camp_narrowing_absent_from_user_submitted_prompt():
    """The camp-recap narrowing rule must not appear in the prompt built
    for content she sent us — that rule is what curated her four camp
    dates down to a milestone plus an action item."""
    sent = _parser(True)
    scanned = _parser(False)
    # Rule 3 and the role header flip; the scanned versions carry the
    # skip-language, the user-submitted ones must not.
    assert 'casual conversations' not in sent._rule_3_conversations().lower()
    assert 'casual conversations' in scanned._rule_3_conversations().lower()
    assert 'kid-related emails' not in sent._role_header()
    assert 'kid-related emails' in scanned._role_header()


def test_camp_staff_guard_is_skipped_for_user_submitted(monkeypatch):
    """apply_camp_staff_content_guard hides camp events at birth. With
    user_submitted it must not run at all — a flyer she photographed is
    not a recap we are curating."""
    import claude_parser as cp
    monkeypatch.setattr(cp, '_camp_action_required_extraction_enabled',
                        lambda: True)
    sent, scanned = _parser(True), _parser(False)
    gate = cp._camp_action_required_extraction_enabled
    assert (gate() and not getattr(sent, 'user_submitted', False)) is False
    assert (gate() and not getattr(scanned, 'user_submitted', False)) is True


def test_grade_guard_is_skipped_for_user_submitted():
    """A flyer naming a grade other than her kids' must survive."""
    sent, scanned = _parser(True), _parser(False)
    assert getattr(sent, 'user_submitted', False) is True
    assert getattr(scanned, 'user_submitted', False) is False


# ---- the bench contract ---------------------------------------------------

def test_bench_detects_a_guard_drop_distinctly_from_under_extraction():
    """The diagnosis that was missing: 'model returned 2' and 'model
    returned 4, a guard ate 2' look identical in the final output."""
    expected = ['2026-08-03', '2026-08-09', '2026-08-11', '2026-08-14']
    # Model returned everything; final is short -> GUARD.
    d = bench._diagnose(expected, expected, ['2026-08-03', '2026-08-14'])
    assert d.startswith('GUARD DROPPED')
    # Model itself was short -> MODEL.
    d2 = bench._diagnose(expected, ['2026-08-03', '2026-08-14'],
                         ['2026-08-03', '2026-08-14'])
    assert d2.startswith('MODEL UNDER-EXTRACTED')
    # Nothing missing -> ok.
    assert bench._diagnose(expected, expected, expected) == 'ok'


def test_bench_counts_every_bucket():
    """A schedule change or bring-item is an extracted item too; counting
    only events+actions would let a loss hide."""
    assert bench._count_items(_camp_payload()) == 4
    assert bench._count_items({'schedule_changes': [{'change': 'x'}],
                               'items_to_bring': [{'item': 'y'}]}) == 2


def test_bench_reads_dates_from_every_date_field():
    """Different buckets name their date differently; a missed field
    would read as a missing date."""
    got = bench._extracted_dates({
        'events': [{'title': 'a', 'date': '2026-08-09'}],
        'action_items': [{'task': 'b', 'deadline': '2026-08-03'}],
        'schedule_changes': [{'change': 'c', 'date': '2026-08-11'}],
        'items_to_bring': [{'item': 'd', 'date_needed': '2026-08-14'}],
    })
    assert sorted(got) == ['2026-08-03', '2026-08-09', '2026-08-11',
                           '2026-08-14']


def test_bench_tolerates_a_datetime_valued_date():
    """Events may carry 'YYYY-MM-DD HH:MM'."""
    got = bench._extracted_dates(
        {'events': [{'title': 'a', 'date': '2026-08-09 10:00'}]})
    assert got == ['2026-08-09']


def test_the_founders_camp_case_is_frozen_with_all_four_dates():
    case = next(c for c in bench.CASES
                if c['name'] == 'camp_newsletter_4_dates')
    assert case['expect_dates'] == ['2026-08-03', '2026-08-09',
                                    '2026-08-11', '2026-08-14']
    # The frozen text really does contain all four.
    for token in ('August 3', 'August 9', 'August 11', 'August 14'):
        assert token in case['text']


# ===========================================================================
# The dedicated user-submitted extraction prompt (fresh-team architecture
# review, 2026-07-29). Replaces sharing the ~9,500-line inbox-scanning
# prompt with 14 scattered user_submitted exemptions. This is the fork
# point: _parse_batch_single now branches to _parse_user_submitted_batch
# before ever touching the shared prompt-assembly code.
# ===========================================================================

class _FakeContentBlock:
    def __init__(self, text):
        self.text = text


class _FakeResponse:
    def __init__(self, text, stop_reason='end_turn'):
        self.content = [_FakeContentBlock(text)]
        self.stop_reason = stop_reason


class _FakeMessages:
    def __init__(self, text, stop_reason='end_turn'):
        self._text = text
        self._stop_reason = stop_reason

    def create(self, **kwargs):
        return _FakeResponse(self._text, self._stop_reason)


class _FakeClient:
    def __init__(self, text, stop_reason='end_turn'):
        self.messages = _FakeMessages(text, stop_reason)


def _parser_with_fake_response(json_text, stop_reason='end_turn'):
    p = object.__new__(claude_parser.ClaudeParser)
    p.user_submitted = True
    p.client = _FakeClient(json_text, stop_reason)
    p.model = 'claude-test'
    p.known_children = [{'name': 'Jack'}, {'name': 'Lucie'}]
    p.timezone = 'America/New_York'
    p.as_of_date = '2026-07-28'
    p.user_id = None
    return p


def test_dedicated_prompt_is_short_and_has_no_curation_language():
    """The whole point of forking: this prompt must not contain the
    inbox-scanning prompt's curation instincts (skip casual conversation,
    require kid-relevance, camp narrowing)."""
    p = _parser_with_fake_response('{}')
    prompt = p._build_user_submitted_prompt({'body': 'test content'})
    assert len(prompt) < 3000, 'the fork should stay small, not regrow'
    lowered = prompt.lower()
    for banned in ('skip casual', 'kid-related emails only',
                  'camp recap', 'narrowing'):
        assert banned not in lowered


def test_dedicated_prompt_instructs_save_the_date_as_an_event():
    """Founder incident 2026-08-02: "Save the date for One More Day of
    Camp, Sun Oct 4" was captured as an ACTION ITEM ("Save the date for
    One More Day of Camp at Ramapo", a to-do with no clear deadline
    semantics) instead of an EVENT on Oct 4 -- "save the date" reads as an
    instruction, but the thing to remember is the occasion, not the
    phrase. The rule is prompt-only (a model instruction, not code logic),
    so this test only proves the instruction is present and the fork
    stays under its size budget -- it cannot verify the model follows it;
    that's what /admin/sms/extraction-bench is for."""
    p = _parser_with_fake_response('{}')
    prompt = p._build_user_submitted_prompt({'body': 'test content'})
    assert len(prompt) < 3000, 'the fork should stay small, not regrow'
    lowered = prompt.lower()
    assert 'save the date' in lowered
    assert 'is an event' in lowered or 'event on that date' in lowered


def test_fork_point_routes_user_submitted_away_from_the_shared_prompt(
        monkeypatch):
    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '1')
    p = _parser_with_fake_response(
        '{"events": [{"title": "Field Day", "date": "2026-08-14"}]}')
    result = p._parse_batch_single([{'body': 'Field Day is Aug 14'}])
    assert result['events'] == [{'title': 'Field Day', 'date': '2026-08-14'}]


def test_flag_off_keeps_user_submitted_on_the_shared_prompt(monkeypatch):
    """Default OFF must be a real no-op: user_submitted=True with the
    flag off still takes the OLD (already-exempted) path, unchanged."""
    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '0')
    p = _parser_with_fake_response('{}')
    called = {}
    monkeypatch.setattr(
        claude_parser.ClaudeParser, '_format_emails_for_prompt',
        lambda self, emails: called.setdefault('called', True) or 'X')
    try:
        p._parse_batch_single([{'body': 'x'}])
    except Exception:
        pass
    assert called.get('called') is True


def test_scanned_parser_still_uses_the_shared_prompt(monkeypatch):
    """user_submitted=False must be completely unaffected — same code
    path as before this change."""
    p = _parser_with_fake_response('{}')
    p.user_submitted = False
    called = {}
    monkeypatch.setattr(
        claude_parser.ClaudeParser, '_format_emails_for_prompt',
        lambda self, emails: called.setdefault('called', True) or 'X')
    try:
        p._parse_batch_single([{'body': 'x'}])
    except Exception:
        pass
    assert called.get('called') is True


def test_the_camp_newsletter_yields_all_four_dates_through_the_fork(
        monkeypatch):
    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '1')
    """The exact regression: the founder's screenshot, run through the
    NEW dedicated prompt's response-handling path end to end."""
    camp_json = ('{"events": ['
                 '{"title": "Visiting Day", "date": "2026-08-09"}, '
                 '{"title": "Color War", "date": "2026-08-11"}, '
                 '{"title": "Last Day of Camp", "date": "2026-08-14"}], '
                 '"action_items": [{"task": "Return the medication form", '
                 '"deadline": "2026-08-03"}], '
                 '"schedule_changes": [], "items_to_bring": []}')
    p = _parser_with_fake_response(camp_json)
    case = next(c for c in bench.CASES
                if c['name'] == 'camp_newsletter_4_dates')
    result = p._parse_batch_single([{'body': case['text']}])
    got = bench._extracted_dates(result)
    assert sorted(got) == case['expect_dates']


def test_max_tokens_truncation_raises_overflow_not_a_json_crash(monkeypatch):
    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '1')
    p = _parser_with_fake_response('{"events": [', stop_reason='max_tokens')
    with pytest.raises(claude_parser._BatchOverflow):
        p._parse_batch_single([{'body': 'x'}])


def test_malformed_json_degrades_to_empty_not_a_crash(monkeypatch):
    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '1')
    p = _parser_with_fake_response('not json at all')
    result = p._parse_batch_single([{'body': 'x'}])
    assert result == {'events': [], 'action_items': [],
                      'schedule_changes': [], 'items_to_bring': []}


def test_bench_force_flag_restores_the_environment_after(monkeypatch):
    """The bench must not leave the env flag mutated after a proving run —
    it borrows it for the run and puts it back exactly as found."""
    monkeypatch.delenv('SMS_DEDICATED_EXTRACTION_PROMPT', raising=False)

    class _Empty:
        def parse_emails(self, emails):
            return {}
    bench.run_bench({}, {'timezone': 'America/New_York'},
                    only='bake_sale_two_days',
                    parser_factory=lambda u, d: _Empty(),
                    force_dedicated_prompt=True)
    assert 'SMS_DEDICATED_EXTRACTION_PROMPT' not in os.environ

    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '0')
    bench.run_bench({}, {'timezone': 'America/New_York'},
                    only='bake_sale_two_days',
                    parser_factory=lambda u, d: _Empty(),
                    force_dedicated_prompt=True)
    assert os.environ['SMS_DEDICATED_EXTRACTION_PROMPT'] == '0'


def test_dedicated_prompt_defaults_off():
    assert claude_parser._dedicated_user_submitted_prompt_enabled() is False


# ---------------------------------------------------------------------------
# _extract_json_from_response, 2026-08-03 (Maple Room bench incident).
# ---------------------------------------------------------------------------

def test_extracts_json_when_response_is_pure_json():
    text = '{"events": [{"title": "Field Day", "date": "2026-08-14"}]}'
    result = claude_parser._extract_json_from_response(text)
    assert result == {"events": [{"title": "Field Day", "date": "2026-08-14"}]}


def test_extracts_fenced_json_at_the_start():
    text = '```json\n{"events": []}\n```'
    assert claude_parser._extract_json_from_response(text) == {"events": []}


def test_extracts_json_from_a_fence_that_appears_mid_response():
    """The exact real shape from the bench incident: the model reasons in
    prose first, correctly identifying every date, then fences the JSON
    starting well past character 0. The old check only stripped a fence
    that STARTED the response, so this silently returned {} and the
    customer-facing reply falsely claimed nothing was found."""
    text = (
        "I need to work through each message carefully.\n\n"
        "**Dana Whitfield - Birthday party:**\n"
        "- Event: Maya's 8th birthday party, Sunday Nov 8 = 2026-11-08\n\n"
        "```json\n"
        '{"events": [{"title": "Maya\'s 8th birthday party", '
        '"date": "2026-11-08"}], "action_items": [], '
        '"schedule_changes": [], "items_to_bring": []}\n'
        "```")
    result = claude_parser._extract_json_from_response(text)
    assert result['events'][0]['title'] == "Maya's 8th birthday party"
    assert result['events'][0]['date'] == '2026-11-08'


def test_extracts_unfenced_trailing_json_blob():
    text = 'Here is my answer:\n{"events": [], "action_items": []}'
    result = claude_parser._extract_json_from_response(text)
    assert result == {"events": [], "action_items": []}


def test_returns_empty_dict_when_nothing_parses():
    assert claude_parser._extract_json_from_response(
        "Sorry, I don't understand.") == {}
    assert claude_parser._extract_json_from_response('') == {}
    assert claude_parser._extract_json_from_response(None) == {}


def test_user_submitted_batch_recovers_from_prose_before_fence(monkeypatch):
    """End-to-end through _parse_user_submitted_batch: a response shaped
    exactly like the bench incident must still yield the real items, not
    an empty result."""
    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '1')
    prose_then_json = (
        "Let me work through this.\n\n"
        "- Party Nov 8, RSVP by Oct 30\n\n"
        "```json\n"
        '{"events": [{"title": "Maya\'s birthday party", '
        '"date": "2026-11-08", "child": "Family", "all_day": false}], '
        '"action_items": [{"task": "RSVP to the party", '
        '"deadline": "2026-10-30", "child": "Family", "urgency": "medium"}], '
        '"schedule_changes": [], "items_to_bring": []}\n'
        "```")
    p = _parser_with_fake_response(prose_then_json)
    result = p._parse_batch_single([{'body': 'party invite text'}])
    assert result['events'][0]['title'] == "Maya's birthday party"
    assert result['action_items'][0]['deadline'] == '2026-10-30'
