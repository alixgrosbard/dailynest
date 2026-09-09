"""Coverage for submitted_email_extractor.py (codebase-cleanup plan item
2.1) — the standalone extraction path for a texted photo/note (SMS) or a
forward to save@, moved out of the 12,000+ line ClaudeParser class.

Three things this file proves:
  (a) the flag wiring in forward_in._default_parser (OFF returns a
      ClaudeParser exactly as before; ON returns the new
      SubmittedEmailExtractor);
  (b) the dedicated extraction PROMPT text is byte-identical between the
      old (ClaudeParser._build_user_submitted_prompt) and new
      (SubmittedEmailExtractor._build_user_submitted_prompt) code paths,
      for the same inputs — the strongest possible ground truth, since it
      diffs against the actual current source rather than a
      hand-transcribed expectation;
  (c) given a fixed MOCKED model response, SubmittedEmailExtractor.
      parse_emails() applies the same post-extraction passes ClaudeParser's
      user_submitted path does: past-date filtering (+ _last_past_dropped),
      and the marketing/promo-sender backstop.

No network, no real Anthropic/API key needed — the model client is
monkeypatched at llm_client.make_client, the same seam
tests/test_sms_ocr_outage_honesty.py and tests/test_llm_client.py use.
"""

import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import llm_client
import submitted_email_extractor as see


KNOWN_CHILDREN = [{'name': 'Jack', 'school': 'PS 1', 'current_grade': '2nd'}]


class _FakeTextBlock:
    def __init__(self, text):
        self.type = 'text'
        self.text = text


class _FakeResponse:
    """Shaped like anthropic.types.Message just enough for
    llm_client.response_text() and claude_usage.log() to handle it. No
    `.usage` attribute -> claude_usage.log() returns early (its own
    documented fail-soft behavior), so this test never touches a DB."""
    def __init__(self, payload: dict, stop_reason='end_turn'):
        self.content = [_FakeTextBlock(json.dumps(payload))]
        self.stop_reason = stop_reason
        self.model = 'claude-sonnet-4-6'


class _FakeClient:
    def __init__(self, payload: dict):
        self.payload = payload
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeResponse(self.payload)


def _patch_client(monkeypatch, payload):
    fake = _FakeClient(payload)
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: fake)
    return fake


def _email(body, sender='mom@example.com', subject='Text from you'):
    return {
        'id': 'sms-TEST123',
        'gmail_id': 'sms-TEST123',
        'subject': subject,
        'body': body,
        'sender': sender,
        'source_sender': sender,
    }


# ---------------------------------------------------------------------
# (a) flag wiring in forward_in._default_parser
# ---------------------------------------------------------------------

class _DB:
    def get_user_priorities(self, uid):
        return {'priorities': [], 'watch_keywords': [], 'skip_topics': []}

    def get_user_children(self, uid):
        return []


def test_flag_off_returns_claude_parser(monkeypatch):
    """Default (unset) SUBMITTED_EMAIL_STANDALONE_EXTRACTOR: _default_parser
    must still build a real ClaudeParser instance, exactly as before this
    change — the OFF path is byte-identical."""
    monkeypatch.delenv('SUBMITTED_EMAIL_STANDALONE_EXTRACTOR', raising=False)
    monkeypatch.setattr('main.load_config', lambda: {'claude': {}},
                        raising=False)
    import forward_in
    import claude_parser

    parser = forward_in._default_parser(
        _DB(), {'id': 'u1', 'display_name': 'Alix'}, 'America/New_York')
    assert isinstance(parser, claude_parser.ClaudeParser)
    assert parser.user_submitted is True


def test_flag_on_returns_standalone_extractor(monkeypatch):
    """SUBMITTED_EMAIL_STANDALONE_EXTRACTOR=1: _default_parser must return
    the new SubmittedEmailExtractor instead, with the same constructor
    inputs (user_name, known_children, timezone, user_submitted...)."""
    monkeypatch.setenv('SUBMITTED_EMAIL_STANDALONE_EXTRACTOR', '1')
    monkeypatch.setattr('main.load_config', lambda: {'claude': {}},
                        raising=False)
    import forward_in

    parser = forward_in._default_parser(
        _DB(), {'id': 'u1', 'display_name': 'Alix'}, 'America/New_York')
    assert isinstance(parser, see.SubmittedEmailExtractor)
    assert parser.user_submitted is True
    assert parser.user_name == 'Alix'
    assert parser.timezone == 'America/New_York'


def test_flag_off_variants_all_return_claude_parser(monkeypatch):
    """Garbage / explicit-off values behave like unset — same house idiom
    every other simple bool flag reader in this codebase uses."""
    monkeypatch.setattr('main.load_config', lambda: {'claude': {}},
                        raising=False)
    import forward_in
    import claude_parser
    for v in ('0', 'false', 'no', 'off', 'garbage', ''):
        monkeypatch.setenv('SUBMITTED_EMAIL_STANDALONE_EXTRACTOR', v)
        parser = forward_in._default_parser(
            _DB(), {'id': 'u1', 'display_name': 'Alix'}, 'America/New_York')
        assert isinstance(parser, claude_parser.ClaudeParser), v


# ---------------------------------------------------------------------
# (b) the dedicated prompt is byte-identical, old path vs new module
# ---------------------------------------------------------------------

def _bare_claude_parser(**attrs):
    """ClaudeParser instance without running __init__ (no Anthropic client
    needed) — same trick tests/test_user_submitted_parsing.py uses."""
    import claude_parser
    p = object.__new__(claude_parser.ClaudeParser)
    p.known_children = attrs.get('known_children', [])
    p.as_of_date = attrs.get('as_of_date')
    p.timezone = attrs.get('timezone')
    return p


def test_prompt_is_byte_identical_to_claude_parser():
    """The strongest ground truth available: build BOTH the old
    (ClaudeParser._build_user_submitted_prompt) and new
    (SubmittedEmailExtractor._build_user_submitted_prompt) prompts for the
    exact same inputs and assert they are the same string, character for
    character. This is not a hand-transcribed expectation — it diffs
    directly against claude_parser.py's own live source."""
    email = _email('Field trip permission slip due Friday. Bring $10 for '
                    'the museum.')
    old = _bare_claude_parser(
        known_children=KNOWN_CHILDREN, as_of_date='2026-09-10',
        timezone='America/New_York')
    new = see.SubmittedEmailExtractor.__new__(see.SubmittedEmailExtractor)
    new.known_children = KNOWN_CHILDREN
    new.as_of_date = '2026-09-10'
    new.timezone = 'America/New_York'

    old_prompt = old._build_user_submitted_prompt(email)
    new_prompt = new._build_user_submitted_prompt(email)
    assert old_prompt == new_prompt


def test_prompt_identical_with_no_known_children():
    email = _email('Remind me to pick up dry cleaning Tuesday.')
    old = _bare_claude_parser(known_children=[], as_of_date='2026-09-10',
                              timezone='America/New_York')
    new = see.SubmittedEmailExtractor.__new__(see.SubmittedEmailExtractor)
    new.known_children = []
    new.as_of_date = '2026-09-10'
    new.timezone = 'America/New_York'
    assert (old._build_user_submitted_prompt(email)
            == new._build_user_submitted_prompt(email))


# ---------------------------------------------------------------------
# (c) parse_emails() end to end against a fixed mocked model response
# ---------------------------------------------------------------------

def _make_extractor(monkeypatch):
    monkeypatch.delenv('TODO_SURFACE', raising=False)   # ambient default: ON
    return see.SubmittedEmailExtractor(
        model='claude-sonnet-4-6', user_name='Alix',
        known_children=KNOWN_CHILDREN, user_id='u1', db=None,
        timezone='America/New_York', user_submitted=True)


def _visible(items, *fields):
    """Project only the customer-visible fields, so internal bookkeeping
    keys (_routing_source, _child_model_raw, _attribution_evidence, ...)
    that different passes may or may not stamp don't make an otherwise-
    correct assertion brittle."""
    out = []
    for it in items:
        out.append({f: it.get(f) for f in fields})
    return out


def test_past_date_dropped_and_last_past_dropped_set(monkeypatch):
    """One event with a PAST date, one with a future date. The past one
    must be filtered out of the render AND counted in
    _last_past_dropped — the exact contract sms_inbound._parse_only reads
    via getattr(parser, '_last_past_dropped', 0)."""
    past = (date.today() - timedelta(days=10)).isoformat()
    future = (date.today() + timedelta(days=10)).isoformat()
    payload = {
        'events': [
            {'title': 'Spring Recital', 'date': past, 'child': 'Jack',
             'all_day': True},
            {'title': 'Field Day', 'date': future, 'child': 'Jack',
             'all_day': True},
        ],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)

    result = extractor.parse_emails([_email('Spring Recital was great! '
                                            'Field Day is coming up.')])

    assert set(result.keys()) == {'events', 'action_items',
                                  'schedule_changes', 'items_to_bring'}
    titles = [e.get('title') for e in result['events']]
    assert titles == ['Field Day']
    assert extractor._last_past_dropped == 1


def test_all_four_buckets_survive_with_future_dates(monkeypatch):
    """One event, one action item, one schedule change, one item to bring,
    all dated in the future, all for the same registered kid — the shape
    ClaudeParser's user_submitted path produces for a clean multi-item
    text. Every field name matches the interface contract exactly."""
    future = (date.today() + timedelta(days=14)).isoformat()
    payload = {
        'events': [{'title': 'Field Day', 'date': future, 'child': 'Jack',
                    'all_day': True}],
        'action_items': [{'task': 'Return the permission slip',
                          'deadline': future, 'child': 'Jack',
                          'urgency': 'medium'}],
        'schedule_changes': [{'change': 'Pickup moves to 3pm', 'date': future,
                              'new_time': '15:00', 'child': 'Family'}],
        'items_to_bring': [{'item': 'Sunscreen', 'date_needed': future,
                            'child': 'Jack'}],
    }
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)

    result = extractor.parse_emails([_email(
        'Field Day is coming up. Return the permission slip. Pickup '
        'moves to 3pm that day. Bring sunscreen.')])

    assert _visible(result['events'], 'title', 'date', 'child') == [
        {'title': 'Field Day', 'date': future, 'child': 'Jack'}]
    assert _visible(result['action_items'], 'task', 'deadline', 'child') == [
        {'task': 'Return the permission slip', 'deadline': future,
         'child': 'Jack'}]
    assert _visible(result['schedule_changes'], 'change', 'date') == [
        {'change': 'Pickup moves to 3pm', 'date': future}]
    assert _visible(result['items_to_bring'], 'item', 'date_needed',
                    'child') == [
        {'item': 'Sunscreen', 'date_needed': future, 'child': 'Jack'}]
    assert extractor._last_past_dropped == 0
    # gmail_id / source_sender / thread_id stitched from the ONE source
    # email onto every kid-bearing item, exactly like claude_parser.py's
    # merge loop.
    assert result['events'][0]['gmail_id'] == 'sms-TEST123'
    assert result['action_items'][0]['source_sender'] == 'mom@example.com'


def test_marketing_sender_backstop_still_applies(monkeypatch):
    """_enforce_promo_backstop must still drop items whose source is a
    denylisted marketing/commerce domain (smart_scanner.SmartScanner.
    EXCLUDE_SENDER_DOMAINS), same as ClaudeParser's user_submitted path.
    Every item in a one-email batch shares that email's sender, so this is
    exercised as its own scenario rather than mixed into the mixed-bucket
    test above."""
    future = (date.today() + timedelta(days=5)).isoformat()
    payload = {
        'events': [{'title': 'Open House', 'date': future, 'child': 'Family',
                    'all_day': True}],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)

    result = extractor.parse_emails([_email(
        'Open house this weekend!', sender='listings@zillow.com')])

    assert result['events'] == []
    assert extractor._last_past_dropped == 0


def test_last_past_dropped_counts_across_all_four_buckets(monkeypatch):
    """_last_past_dropped is a SUM across events/schedule_changes/
    action_items/items_to_bring, not just events — matches
    claude_parser.py's documented contract exactly."""
    past = (date.today() - timedelta(days=3)).isoformat()
    payload = {
        'events': [{'title': 'Old Assembly', 'date': past, 'child': 'Jack',
                    'all_day': True}],
        'action_items': [{'task': 'Return the old form', 'deadline': past,
                          'child': 'Jack', 'urgency': 'low'}],
        'schedule_changes': [],
        'items_to_bring': [{'item': 'Old permission slip',
                            'date_needed': past, 'child': 'Jack'}],
    }
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)

    result = extractor.parse_emails([_email('Everything from last week.')])

    assert result['events'] == []
    assert result['action_items'] == []
    assert result['items_to_bring'] == []
    assert extractor._last_past_dropped == 3


def test_empty_model_response_is_empty_result(monkeypatch):
    payload = {'events': [], 'action_items': [], 'schedule_changes': [],
              'items_to_bring': []}
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)
    result = extractor.parse_emails([_email('ok thanks!')])
    assert result == {'events': [], 'action_items': [],
                      'schedule_changes': [], 'items_to_bring': []}
    assert extractor._last_past_dropped == 0


def test_no_emails_returns_empty_without_a_model_call(monkeypatch):
    fake = _patch_client(monkeypatch, {})
    extractor = _make_extractor(monkeypatch)
    result = extractor.parse_emails([])
    assert result == {'events': [], 'action_items': [],
                      'schedule_changes': [], 'items_to_bring': []}
    assert not fake.calls


# ---------------------------------------------------------------------
# (d) the three gaps a code review found and a fix pass closed:
#     FAMILY_CATCH_ALL_DEMOTION, the real ledger_entries fetch, and the
#     DEADLINE_VS_OCCURRENCE_RULE fail-direction guard.
# ---------------------------------------------------------------------

TWO_KIDS = [
    {'name': 'Jack', 'school': 'PS 1', 'current_grade': '2nd'},
    {'name': 'Lucie', 'school': 'PS 1', 'current_grade': 'K'},
]


def test_family_catch_all_demotion_blanks_unsure_family(monkeypatch):
    """A 'Family' label on a single-kid-shaped activity (no whole-household
    words) with 2+ known children must be demoted to 'Unknown' — the same
    rule claude_parser.py applies unconditionally (not user_submitted-
    gated there), so it must not be skipped here either."""
    future = (date.today() + timedelta(days=5)).isoformat()
    payload = {
        'events': [{'title': 'Soccer practice', 'date': future,
                   'child': 'Family', 'all_day': True}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    extractor = see.SubmittedEmailExtractor(
        model='claude-sonnet-4-6', user_name='Alix',
        known_children=TWO_KIDS, user_id='u1', db=None,
        timezone='America/New_York', user_submitted=True)

    result = extractor.parse_emails(
        [_email('Soccer practice moved to Friday.')])

    assert result['events'][0]['child'] == 'Unknown'


def test_family_catch_all_demotion_off_by_default(monkeypatch):
    """FAMILY_CATCH_ALL_DEMOTION default ON (matches claude_parser.py's
    unconditional application), but an explicit off value must fully
    disable the pass and leave 'Family' untouched."""
    monkeypatch.setenv('FAMILY_CATCH_ALL_DEMOTION', '0')
    future = (date.today() + timedelta(days=5)).isoformat()
    payload = {
        'events': [{'title': 'Soccer practice', 'date': future,
                   'child': 'Family', 'all_day': True}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    extractor = see.SubmittedEmailExtractor(
        model='claude-sonnet-4-6', user_name='Alix',
        known_children=TWO_KIDS, user_id='u1', db=None,
        timezone='America/New_York', user_submitted=True)

    result = extractor.parse_emails(
        [_email('Soccer practice moved to Friday.')])

    assert result['events'][0]['child'] == 'Family'


class _LedgerDB(_DB):
    def __init__(self):
        self.ledger_calls = []

    def get_ledger_entries_for_user(self, uid):
        self.ledger_calls.append(uid)
        return [{'org': 'PS 1', 'child': 'Jack'}]


def test_ledger_entries_fetched_when_flags_on(monkeypatch):
    """LEDGER_ENABLED + LEDGER_KID_ATTRIBUTION both on: the evidence-bar
    pass must call db.get_ledger_entries_for_user and pass the real
    result through to stamp_attribution_evidence, not the previous
    hardcoded ledger_entries=None."""
    monkeypatch.setenv('LEDGER_ENABLED', '1')
    monkeypatch.setenv('LEDGER_KID_ATTRIBUTION', '1')
    future = (date.today() + timedelta(days=5)).isoformat()
    payload = {
        'events': [{'title': 'Field Day', 'date': future, 'child': 'Jack',
                   'all_day': True}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    db = _LedgerDB()
    extractor = see.SubmittedEmailExtractor(
        model='claude-sonnet-4-6', user_name='Alix',
        known_children=KNOWN_CHILDREN, user_id='u1', db=db,
        timezone='America/New_York', user_submitted=True)

    extractor.parse_emails([_email('Field Day is next week.')])

    assert db.ledger_calls == ['u1']


def test_ledger_entries_not_fetched_when_flags_off(monkeypatch):
    """Flags unset (the default): no ledger call at all — byte-identical
    to before the ledger consumer existed."""
    monkeypatch.delenv('LEDGER_ENABLED', raising=False)
    monkeypatch.delenv('LEDGER_KID_ATTRIBUTION', raising=False)
    future = (date.today() + timedelta(days=5)).isoformat()
    payload = {
        'events': [{'title': 'Field Day', 'date': future, 'child': 'Jack',
                   'all_day': True}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    db = _LedgerDB()
    extractor = see.SubmittedEmailExtractor(
        model='claude-sonnet-4-6', user_name='Alix',
        known_children=KNOWN_CHILDREN, user_id='u1', db=db,
        timezone='America/New_York', user_submitted=True)

    extractor.parse_emails([_email('Field Day is next week.')])

    assert db.ledger_calls == []


def test_deadline_vs_occurrence_guard_demotes_actionable_event(monkeypatch):
    """DEADLINE_VS_OCCURRENCE_RULE=1: an EVENT the model wrote that plainly
    carries a parent action (leading imperative verb) must be moved back to
    action_items by demote_action_events — the deterministic backstop
    behind event_vs_task_rubric_sms()'s prompt rule, moved verbatim from
    claude_parser.py so the standalone path gets the same safety net."""
    monkeypatch.setenv('DEADLINE_VS_OCCURRENCE_RULE', '1')
    future = (date.today() + timedelta(days=3)).isoformat()
    payload = {
        'events': [{'title': 'Submit the permission slip', 'date': future,
                   'child': 'Jack', 'all_day': True}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)

    result = extractor.parse_emails(
        [_email('Submit the permission slip by Friday.')])

    assert result['events'] == []
    titles = [a.get('task') or a.get('title') for a in result['action_items']]
    assert 'Submit the permission slip' in titles


def test_deadline_vs_occurrence_guard_off_by_default(monkeypatch):
    """Flag unset: the event stays an event — byte-identical to before the
    guard existed."""
    monkeypatch.delenv('DEADLINE_VS_OCCURRENCE_RULE', raising=False)
    future = (date.today() + timedelta(days=3)).isoformat()
    payload = {
        'events': [{'title': 'Submit the permission slip', 'date': future,
                   'child': 'Jack', 'all_day': True}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)

    result = extractor.parse_emails(
        [_email('Submit the permission slip by Friday.')])

    assert len(result['events']) == 1
    assert result['action_items'] == []


def test_caller_tag_is_submitted_email_extractor(monkeypatch):
    """The spec's new usage caller tag, so this path's spend is separately
    visible in the claude_calls ledger during the A/B period — must be
    'submitted_email_extractor', NOT the legacy 'parser_user_submitted'."""
    logged = {}

    def _fake_log(response, caller, model='', user_id=None):
        logged['caller'] = caller

    monkeypatch.setattr(see, '_log_claude', _fake_log, raising=False)
    # _parse_user_submitted_batch does `from claude_usage import log as
    # _log_claude` at call time, so patch the source module instead.
    import claude_usage
    monkeypatch.setattr(claude_usage, 'log', _fake_log)

    future = (date.today() + timedelta(days=1)).isoformat()
    payload = {'events': [{'title': 'X', 'date': future, 'child': 'Jack',
                           'all_day': True}],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    _patch_client(monkeypatch, payload)
    extractor = _make_extractor(monkeypatch)
    extractor.parse_emails([_email('X is Friday.')])

    assert logged.get('caller') == 'submitted_email_extractor'
