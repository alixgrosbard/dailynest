"""Tests for radar_extract (Phase 3 of the Radar rebuild — Stage 2 Understand).

The new extraction call: ONE Claude call per source document emitting the
single item shape ({things: [...]}). SHADOW-ONLY — not wired into production.
TDD: this file was written before radar_extract.py was implemented.

Fake-llm pattern mirrors radar_resolver / semantic_reconciliation: the llm is
injected, tests stay hermetic.
"""

import json

import pytest

from radar_extract import (
    BODY_CAP,
    build_extraction_prompt,
    extract_document,
    fold_rsvp_twins,
    parse_llm_response,
    validate_spans,
)


TODAY = '2026-06-11'

ROSTER = [
    {'name': 'Jack', 'school': 'PS 87', 'camp': 'Ramapo', 'grade': '2nd grade'},
    {'name': 'Lucie', 'school': 'PS 87', 'camp': None, 'grade': 'Kindergarten'},
]


def _doc(body, subject='Owen birthday', sender='rsvp@partiful.com',
         date='Tue, 09 Jun 2026 19:00:00 -0400', doc_id='m-1'):
    return {'id': doc_id, 'sender': sender, 'subject': subject,
            'date': date, 'body': body}


# The Benny invite fixture: one party, four instructions, one RSVP — the
# canonical one-thing shape (Alix's digest 2026-06-08: this email shipped as
# FIVE separate rows).
BENNY_BODY = (
    "You're invited to Benny's 7th birthday party on Saturday June 20 at "
    "Asphalt Green. Please arrive promptly at 10:30 AM. Kids should wear "
    "Knicks gear. Note: siblings cannot be accommodated at the party. "
    "Drop-off is optional - parents are welcome to stay. "
    "RSVP by Monday June 15."
)

BENNY_ONE_THING = {
    'things': [{
        'title': "Benny's 7th birthday party",
        'kind': 'dated',
        'date': '2026-06-20',
        'time': '10:30',
        'end_date': None,
        'kids': ['Jack'],
        'audience': 'kid',
        'org': None,
        'location': 'Asphalt Green',
        'details': [
            {'text': 'Arrive promptly at 10:30 AM',
             'span': 'Please arrive promptly at 10:30 AM'},
            {'text': 'Wear Knicks gear', 'span': 'Kids should wear Knicks gear'},
            {'text': 'No siblings',
             'span': 'siblings cannot be accommodated at the party'},
            {'text': 'Drop-off optional', 'span': 'Drop-off is optional'},
        ],
        'rsvp': {'required': True, 'by': '2026-06-15',
                 'span': 'RSVP by Monday June 15'},
        'span': "Benny's 7th birthday party on Saturday June 20",
    }]
}


def _fake_llm(payload):
    """An llm_call(prompt)->text that returns a canned JSON payload and
    records the prompt it was called with."""
    calls = []

    def _call(prompt):
        calls.append(prompt)
        return json.dumps(payload)

    _call.calls = calls
    return _call


# ---------------------------------------------------------------- prompt shape

class TestPromptShape:
    def test_prompt_carries_roster_body_and_anchor(self):
        doc = _doc(BENNY_BODY)
        prompt = build_extraction_prompt(doc, ROSTER, today=TODAY)
        assert 'Jack' in prompt and 'Lucie' in prompt
        assert 'PS 87' in prompt          # school context for attribution
        assert 'Ramapo' in prompt         # camp context
        assert BENNY_BODY in prompt
        assert TODAY in prompt
        assert 'Tue, 09 Jun 2026' in prompt   # email's own send date (anchor)
        assert doc['sender'] in prompt

    def test_prompt_states_the_one_thing_rule_and_receipts(self):
        prompt = build_extraction_prompt(_doc(BENNY_BODY), ROSTER, today=TODAY)
        low = prompt.lower()
        assert 'one' in low and 'thing' in low
        assert 'span' in low              # date receipts
        assert 'rsvp' in low
        assert 'never' in low             # never guess a date

    def test_prompt_is_compact(self):
        # The founder's framing: read, decide, summarize by date — clarity
        # over rule-pile. ~1/4 the current parser's prompt: hard cap well
        # under the main parser's ~30k-char wall of rules.
        prompt = build_extraction_prompt(_doc('short body'), ROSTER, today=TODAY)
        assert len(prompt) < 8000

    def test_body_is_capped(self):
        doc = _doc('x' * (BODY_CAP + 5000))
        prompt = build_extraction_prompt(doc, ROSTER, today=TODAY)
        assert len(prompt) < BODY_CAP + 8000

    def test_empty_roster_is_fine(self):
        prompt = build_extraction_prompt(_doc(BENNY_BODY), [], today=TODAY)
        assert BENNY_BODY in prompt

    def test_prompt_states_details_brevity_rule(self):
        """Founder feedback 2026-06-12 ("Contexts are too long"): details
        must be SHORT NOTES (~12 words max), never full sentences copied
        verbatim unless already short; compound instructions split."""
        prompt = build_extraction_prompt(_doc(BENNY_BODY), ROSTER, today=TODAY)
        low = prompt.lower()
        assert 'short note' in low
        assert '12 words' in low
        assert 'verbatim' in low
        assert 'split' in low and 'compound' in low

    def test_brevity_rule_reaches_the_llm(self):
        """Prompt-content test through extract_document with a fake llm:
        the brevity rule is in the prompt the model actually receives
        (extraction behavior itself is model-side)."""
        llm = _fake_llm(BENNY_ONE_THING)
        extract_document(_doc(BENNY_BODY), ROSTER, llm, today=TODAY)
        assert len(llm.calls) == 1
        low = llm.calls[0].lower()
        assert 'short note' in low
        assert '12 words' in low


# ------------------------------------------------------------ response parsing

class TestParseLlmResponse:
    def test_clean_json(self):
        things, err = parse_llm_response(json.dumps(BENNY_ONE_THING))
        assert err is None
        assert len(things) == 1
        assert things[0]['title'] == "Benny's 7th birthday party"

    def test_json_wrapped_in_prose_and_fences(self):
        raw = "Here you go:\n```json\n" + json.dumps(BENNY_ONE_THING) + "\n```"
        things, err = parse_llm_response(raw)
        assert err is None
        assert len(things) == 1

    def test_garbage_returns_error_never_raises(self):
        things, err = parse_llm_response('not json at all')
        assert things == []
        assert err

    def test_missing_title_thing_is_skipped_not_fatal(self):
        payload = {'things': [{'kind': 'dated', 'date': '2026-06-20'},
                              {'title': 'Real thing', 'kind': 'dateless'}]}
        things, err = parse_llm_response(json.dumps(payload))
        assert err is None
        assert [t['title'] for t in things] == ['Real thing']

    def test_defaults_are_normalized(self):
        payload = {'things': [{'title': 'Picnic', 'date': '2026-06-20'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        t = things[0]
        assert t['kind'] == 'dated'           # derived from date presence
        assert t['kids'] == []
        assert t['details'] == []
        assert t['rsvp'] is None
        assert t['audience'] == 'kid'

    def test_string_details_are_coerced_to_dicts(self):
        payload = {'things': [{'title': 'Picnic', 'details': ['bring a hat']}]}
        things, _ = parse_llm_response(json.dumps(payload))
        assert things[0]['details'] == [{'text': 'bring a hat', 'span': None}]


# ------------------------------------------------------------- span validation

class TestSpanValidation:
    def _anchor(self):
        import datetime
        return datetime.date(2026, 6, 9)

    def test_valid_span_keeps_date(self):
        things, _ = parse_llm_response(json.dumps(BENNY_ONE_THING))
        out, notes = validate_spans(things, BENNY_BODY, self._anchor())
        assert out[0]['date'] == '2026-06-20'
        assert out[0]['kind'] == 'dated'

    def test_span_not_in_source_demotes_to_dateless_never_drops(self):
        payload = {'things': [{'title': 'Phantom trip', 'kind': 'dated',
                               'date': '2026-06-22',
                               'span': 'camp begins June 22'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, notes = validate_spans(things, BENNY_BODY, self._anchor())
        assert len(out) == 1                  # never dropped
        assert out[0]['date'] is None
        assert out[0]['kind'] == 'dateless'
        assert notes

    def test_missing_span_on_dated_thing_demotes(self):
        payload = {'things': [{'title': 'Picnic', 'kind': 'dated',
                               'date': '2026-06-20', 'span': None}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, _ = validate_spans(things, BENNY_BODY, self._anchor())
        assert out[0]['date'] is None
        assert out[0]['kind'] == 'dateless'

    def test_span_present_but_date_disagrees_demotes(self):
        # Span IS in the body but resolves to June 20, not the claimed 22nd.
        payload = {'things': [{'title': 'Party', 'kind': 'dated',
                               'date': '2026-06-22',
                               'span': 'party on Saturday June 20'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, notes = validate_spans(things, BENNY_BODY, self._anchor())
        assert out[0]['date'] is None
        assert notes

    def test_deadline_with_bad_receipt_becomes_dateless(self):
        payload = {'things': [{'title': 'Return the form', 'kind': 'deadline',
                               'date': '2026-06-30', 'span': 'due June 30'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, _ = validate_spans(things, BENNY_BODY, self._anchor())
        assert out[0]['kind'] == 'dateless'
        assert out[0]['date'] is None

    def test_rsvp_by_without_receipt_is_nulled_rsvp_kept(self):
        payload = {'things': [{
            'title': "Benny's 7th birthday party", 'kind': 'dated',
            'date': '2026-06-20',
            'span': "Benny's 7th birthday party on Saturday June 20",
            'rsvp': {'required': True, 'by': '2026-06-16',
                     'span': 'RSVP by Tuesday June 16'},
        }]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, _ = validate_spans(things, BENNY_BODY, self._anchor())
        assert out[0]['rsvp']['required'] is True
        assert out[0]['rsvp']['by'] is None

    def test_rsvp_by_with_valid_receipt_kept(self):
        things, _ = parse_llm_response(json.dumps(BENNY_ONE_THING))
        out, _ = validate_spans(things, BENNY_BODY, self._anchor())
        assert out[0]['rsvp']['by'] == '2026-06-15'

    def test_whitespace_normalized_span_matching(self):
        body = "Field day is\n  on  June 20 at the park."
        payload = {'things': [{'title': 'Field day', 'kind': 'dated',
                               'date': '2026-06-20',
                               'span': 'Field day is on June 20'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, _ = validate_spans(things, body, self._anchor())
        assert out[0]['date'] == '2026-06-20'

    def test_end_date_without_receipt_is_nulled(self):
        body = "Camp session runs July 1 - August 15 this year."
        payload = {'things': [{'title': 'Camp session', 'kind': 'dated',
                               'date': '2026-07-01', 'end_date': '2026-08-20',
                               'span': 'runs July 1 - August 15'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, _ = validate_spans(things, body, self._anchor())
        assert out[0]['date'] == '2026-07-01'
        assert out[0]['end_date'] is None

    def test_end_date_with_receipt_kept(self):
        body = "Camp session runs July 1 - August 15 this year."
        payload = {'things': [{'title': 'Camp session', 'kind': 'dated',
                               'date': '2026-07-01', 'end_date': '2026-08-15',
                               'span': 'runs July 1 - August 15'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, _ = validate_spans(things, body, self._anchor())
        assert out[0]['end_date'] == '2026-08-15'

    def test_dateless_thing_passes_untouched(self):
        payload = {'things': [{'title': 'Open the invitation',
                               'kind': 'dateless'}]}
        things, _ = parse_llm_response(json.dumps(payload))
        out, notes = validate_spans(things, BENNY_BODY, self._anchor())
        assert out[0]['kind'] == 'dateless'
        assert not notes


# -------------------------------------------------------------- RSVP twin fold

class TestFoldRsvpTwins:
    def test_party_plus_rsvp_deadline_folds_to_one_thing(self):
        # The RSVP double-emission fixture: the model misbehaves and emits the
        # party AND a separate RSVP deadline thing. The deterministic fold
        # collapses them: one thing, RSVP as a property.
        things = [
            {'title': "Benny's 7th birthday party", 'kind': 'dated',
             'date': '2026-06-20', 'rsvp': None, 'details': [],
             'span': 'x', 'kids': ['Jack']},
            {'title': "RSVP for Benny's birthday party", 'kind': 'deadline',
             'date': '2026-06-15', 'rsvp': None, 'details': [],
             'span': 'RSVP by Monday June 15', 'kids': ['Jack']},
        ]
        out, folded = fold_rsvp_twins(things)
        assert folded == 1
        assert len(out) == 1
        assert out[0]['title'] == "Benny's 7th birthday party"
        assert out[0]['rsvp'] == {'required': True, 'by': '2026-06-15',
                                  'span': 'RSVP by Monday June 15'}

    def test_distinct_honorees_never_fold(self):
        # Gabe/Celina lesson: RSVP for a DIFFERENT honoree stays standalone.
        things = [
            {'title': "Gabe's birthday party", 'kind': 'dated',
             'date': '2026-06-20', 'rsvp': None, 'details': [], 'kids': []},
            {'title': "RSVP for Celina's birthday party", 'kind': 'deadline',
             'date': '2026-06-15', 'rsvp': None, 'details': [], 'kids': []},
        ]
        out, folded = fold_rsvp_twins(things)
        assert folded == 0
        assert len(out) == 2

    def test_existing_rsvp_by_is_not_clobbered(self):
        things = [
            {'title': "Benny's birthday party", 'kind': 'dated',
             'date': '2026-06-20', 'details': [], 'kids': [],
             'rsvp': {'required': True, 'by': '2026-06-14', 'span': 'a'}},
            {'title': "RSVP for Benny's party", 'kind': 'deadline',
             'date': '2026-06-15', 'rsvp': None, 'details': [], 'kids': []},
        ]
        out, folded = fold_rsvp_twins(things)
        assert folded == 1
        assert out[0]['rsvp']['by'] == '2026-06-14'

    def test_non_rsvp_deadline_never_folds(self):
        things = [
            {'title': "Benny's birthday party", 'kind': 'dated',
             'date': '2026-06-20', 'rsvp': None, 'details': [], 'kids': []},
            {'title': "Buy a gift for Benny's party", 'kind': 'deadline',
             'date': '2026-06-19', 'rsvp': None, 'details': [], 'kids': []},
        ]
        out, folded = fold_rsvp_twins(things)
        assert folded == 0
        assert len(out) == 2


# ----------------------------------------------------------- extract_document

class TestExtractDocument:
    def test_benny_invite_is_one_thing_not_five(self):
        llm = _fake_llm(BENNY_ONE_THING)
        res = extract_document(_doc(BENNY_BODY), ROSTER, llm, today=TODAY)
        things = res['things']
        assert len(things) == 1
        t = things[0]
        assert t['kind'] == 'dated'
        assert t['date'] == '2026-06-20'
        assert len(t['details']) == 4
        assert t['rsvp']['required'] is True
        assert t['rsvp']['by'] == '2026-06-15'
        assert res['meta']['error'] is None
        # One Claude call per source document.
        assert len(llm.calls) == 1

    def test_rsvp_double_emission_is_folded(self):
        payload = {'things': [
            {'title': "Benny's 7th birthday party", 'kind': 'dated',
             'date': '2026-06-20',
             'span': "Benny's 7th birthday party on Saturday June 20"},
            {'title': "RSVP for Benny's birthday party", 'kind': 'deadline',
             'date': '2026-06-15', 'span': 'RSVP by Monday June 15'},
        ]}
        res = extract_document(_doc(BENNY_BODY), ROSTER,
                               _fake_llm(payload), today=TODAY)
        assert len(res['things']) == 1
        assert res['things'][0]['rsvp']['by'] == '2026-06-15'
        assert res['meta']['double_emissions_folded'] == 1

    def test_ten_event_newsletter_stays_ten_things(self):
        # Group, don't collapse, distinct things (founder rule).
        body_lines = []
        things = []
        for i in range(1, 11):
            line = f"Activity number {i} happens on June {i+10}."
            body_lines.append(line)
            things.append({'title': f'Activity number {i}', 'kind': 'dated',
                           'date': f'2026-06-{i+10:02d}',
                           'span': f'Activity number {i} happens on June {i+10}'})
        doc = _doc('\n'.join(body_lines), subject='June newsletter',
                   sender='news@ps87.org')
        res = extract_document(doc, ROSTER, _fake_llm({'things': things}),
                               today=TODAY)
        assert len(res['things']) == 10
        assert all(t['date'] for t in res['things'])
        assert res['meta']['double_emissions_folded'] == 0

    def test_adult_item_carries_empty_kids_and_audience(self):
        payload = {'things': [{'title': 'Parents Association Gala',
                               'kind': 'dated', 'date': '2026-06-20',
                               'kids': [], 'audience': 'adult',
                               'span': 'Gala on June 20'}]}
        doc = _doc('Join us for the Parents Association Gala on June 20!',
                   sender='pa@ps87.org')
        res = extract_document(doc, ROSTER, _fake_llm(payload), today=TODAY)
        assert res['things'][0]['kids'] == []
        assert res['things'][0]['audience'] == 'adult'

    def test_llm_exception_is_an_error_not_a_raise(self):
        def _boom(prompt):
            raise RuntimeError('api down')
        res = extract_document(_doc(BENNY_BODY), ROSTER, _boom, today=TODAY)
        assert res['things'] == []
        assert 'api down' in res['meta']['error']

    def test_garbage_response_is_an_error_not_a_raise(self):
        res = extract_document(_doc(BENNY_BODY), ROSTER,
                               lambda p: 'sorry, no', today=TODAY)
        assert res['things'] == []
        assert res['meta']['error']

    def test_receipt_stats_in_meta(self):
        payload = {'things': [
            {'title': 'Real party', 'kind': 'dated', 'date': '2026-06-20',
             'span': 'party on Saturday June 20', 'org': 'Partiful'},
            {'title': 'Phantom', 'kind': 'dated', 'date': '2026-06-22',
             'span': 'nonexistent receipt text'},
        ]}
        res = extract_document(_doc(BENNY_BODY), ROSTER,
                               _fake_llm(payload), today=TODAY)
        meta = res['meta']
        assert meta['dated_things'] == 1          # phantom got demoted
        assert meta['dated_with_receipt'] == 1
        assert meta['demoted_dateless'] == 1

    def test_anchor_is_email_send_date(self):
        # "this Friday" in a Tue Jun 9 email = Jun 12 — receipt must validate
        # against the EMAIL's date, not today.
        body = 'Pajama day is this Friday! See you there.'
        payload = {'things': [{'title': 'Pajama day', 'kind': 'dated',
                               'date': '2026-06-12',
                               'span': 'Pajama day is this Friday'}]}
        doc = _doc(body, subject='Pajama day',
                   date='Tue, 09 Jun 2026 08:00:00 -0400')
        res = extract_document(doc, ROSTER, _fake_llm(payload), today=TODAY)
        assert res['things'][0]['date'] == '2026-06-12'
