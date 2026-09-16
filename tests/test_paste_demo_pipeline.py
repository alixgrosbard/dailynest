"""/try runs the PRODUCTION post-extraction pipeline, not raw extraction.

The defect this pins: the founder pasted her real phase-in email ("Your
child is in GROUP A" + the full A/B day grid) into /try and got BOTH
groups back, because paste_demo called _parse_user_submitted_batch and
stopped. Production's pipeline (PHASE_IN_GROUP_SCOPE etc.) would have
hidden the Group-B-only rows. One pipeline, no mirror: paste_demo now
calls ClaudeParser.run_post_extraction_pipeline on the extraction result,
in a no-user mode (db=None, user_id=None, known_children=[]) and with
inbox semantics (user_submitted=False for the pipeline only).

Nothing here calls the real model. The harness builds a REAL ClaudeParser
configured exactly as paste_demo._build_parser does, with the model seam
faked (same idiom as test_phase_in_pipeline): the dedicated user-submitted
prompt returns the injected payload, every other model call (completeness
pass, camp passes) returns empty.

Specimen dates are September 2026 — like the other phase-in tests, move
them forward when the real clock passes them (the pipeline's past-date
filter runs on the real clock).
"""

import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import paste_demo
from claude_parser import ClaudeParser
from tests.phasein_fixture import MODEL_RESPONSE, SPECIMEN_EMAIL

# The flags the production incident ran under (ON in prod per the brief).
PROD_FLAGS = ('PHASE_IN_GROUP_SCOPE', 'PHASE_IN_DAY_COLLAPSE',
              'DEDUP_CROSS_DATE_GUARD')

# Every env flag read inside run_post_extraction_pipeline (for the
# flags-off equivalence read).
ALL_PIPELINE_FLAGS = PROD_FLAGS + (
    'CAMP_DETECTION_ENABLED', 'CAMP_EXTRACTION_FALLBACK',
    'FIRST_SESSION_MARKING', 'FAMILY_CATCH_ALL_DEMOTION',
    'TEXT_DATE_AUTHORITY', 'CONTENT_QUALITY_FIXES', 'SC_MARKETING_HIDE',
    'SHARED_CAMP_FANOUT', 'CAMP_WIDE_KIDS', 'COLLECTIVE_KIDS_EXPANSION',
    'EXPLICIT_NAME_ATTRIBUTION', 'GRADE_LEVEL_ATTRIBUTION_VETO',
    'SOURCE_ATTRIBUTION_COHERENCE', 'MULTI_DATE_LIST_EXTRACTION',
    'RELATIVE_DAY_NORMALIZATION', 'THEME_EVENT_SYNTHESIS',
    'TITLE_KID_OVERRIDE_ENABLED', 'ATTRIBUTION_CLUE_ROUTING',
    'CAMP_ACTION_REQUIRED_EXTRACTION', 'CAMP_RECAP_FOLD',
)


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self, payload=None):
        text = json.dumps(payload if payload is not None else {
            'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []})
        self.content = [types.SimpleNamespace(text=text)]


def _demo_parser(model_payload):
    """A real ClaudeParser in paste_demo's exact no-user configuration,
    model seam faked. 'A parent sent you this herself' is the dedicated
    user-submitted prompt's marker line."""
    class _FakeMessages:
        def create(self, **kwargs):
            prompt = kwargs['messages'][0]['content']
            if 'A parent sent you this herself' in prompt:
                return _FakeResp(model_payload)
            return _FakeResp()

    parser = ClaudeParser(known_children=[], user_id=None, db=None,
                          timezone='America/New_York', user_submitted=True)
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    parser._usage_caller = 'paste_demo'
    return parser


def _run(model_payload, text=None):
    parser = _demo_parser(model_payload)
    parser.as_of_date = min(
        event['date'][:10] for event in MODEL_RESPONSE['events'])
    return paste_demo.parse_pasted_text(
        text if text is not None else SPECIMEN_EMAIL['body'],
        parser_factory=lambda: parser)


def _titles(items):
    return [i.get('title') or '' for i in (items or [])]


def _set_flags(monkeypatch, on, off=()):
    for f in on:
        monkeypatch.setenv(f, '1')
    for f in off:
        monkeypatch.delenv(f, raising=False)


# ---------------------------------------------------------------------------
# The founder's specimen, prod-matching flags ON
# ---------------------------------------------------------------------------

class TestSpecimenWithProdFlags:
    def test_group_b_only_row_never_renders(self, monkeypatch):
        _set_flags(monkeypatch, PROD_FLAGS)
        parsed = _run(MODEL_RESPONSE)
        assert 'Group B only' not in ' | '.join(_titles(parsed['events']))

    def test_group_b_row_lands_in_the_hidden_sidecar_not_deleted(
            self, monkeypatch):
        # In the real product this is the recoverable Hidden footer; the
        # demo simply never renders sidecar rows. Either way: not deleted.
        _set_flags(monkeypatch, PROD_FLAGS)
        parsed = _run(MODEL_RESPONSE)
        hidden = [h for h in (parsed.get('_hidden_events') or [])
                  if h.get('hidden_reason') == 'other_group']
        assert len(hidden) == 1
        assert 'Lunch for Group B only' in hidden[0]['title']

    def test_group_a_and_whole_group_rows_survive(self, monkeypatch):
        _set_flags(monkeypatch, PROD_FLAGS)
        parsed = _run(MODEL_RESPONSE)
        blob = ' | '.join(_titles(parsed['events']))
        assert 'Group A' in blob
        assert 'School closed — Yom Kippur' in blob

    def test_demo_rows_carry_no_other_group_row(self, monkeypatch):
        # End to end through build_rows: the rendered sample digest shows
        # ONLY rows that apply to this family.
        _set_flags(monkeypatch, PROD_FLAGS)
        parsed = _run(MODEL_RESPONSE)
        rows = paste_demo.build_rows(parsed, today_iso='2026-09-01')
        assert rows, 'specimen must not hit the quality floor'
        assert not any('Group B only' in r['title'] for r in rows)

    def test_flag_off_pipeline_keeps_the_group_b_row(self, monkeypatch):
        # The scoping is the FLAG's doing, not the demo's: flag off, the
        # pipeline (dedup and all) still runs but hides nothing.
        _set_flags(monkeypatch, (), off=ALL_PIPELINE_FLAGS)
        parsed = _run(MODEL_RESPONSE)
        assert 'Group B only' in ' | '.join(_titles(parsed['events']))
        assert not parsed.get('_hidden_events')


# ---------------------------------------------------------------------------
# db=None safety — the pipeline in no-user mode, every pass
# ---------------------------------------------------------------------------

MIXED_FIXTURE = {
    'events': [
        {'title': 'Aquarium field trip', 'date': '2026-09-18',
         'child': 'Ella'},
        {'title': 'Spring concert', 'date': '2020-04-01', 'child': 'Ella'},
    ],
    'action_items': [
        {'task': 'Return the permission slip', 'deadline': '2026-09-16',
         'child': 'Ella', 'item_type': 'form'},
    ],
    'schedule_changes': [
        {'change': 'Early dismissal', 'date': '2026-09-18',
         'child': 'Family'},
    ],
    'items_to_bring': [
        {'item': 'Bag lunch', 'date_needed': '2026-09-18', 'child': 'Ella'},
    ],
}

MIXED_TEXT = (
    'Maple Grove Elementary\n'
    'Field trip to the aquarium on Friday, September 18. Early dismissal '
    'that day. Permission slips are due back by Wednesday, September 16. '
    'Please pack a bag lunch for Ella.\n')


class TestNoUserSafety:
    def test_pipeline_completes_on_mixed_fixture_with_prod_flags(
            self, monkeypatch):
        _set_flags(monkeypatch, PROD_FLAGS)
        parsed = _run(MIXED_FIXTURE, text=MIXED_TEXT)
        assert set(parsed) >= {'events', 'action_items',
                               'schedule_changes', 'items_to_bring'}

    def test_no_pass_throws_even_caught_with_every_flag_on(
            self, monkeypatch, capsys):
        # Pass wrappers swallow exceptions and print '... failed'. A pass
        # that throws on db=None and gets caught is NOT 'skips cleanly' —
        # this fails the test so the missing guard gets added.
        _set_flags(monkeypatch, ALL_PIPELINE_FLAGS)
        parser = _demo_parser(MIXED_FIXTURE)
        # Match the demo path exactly: _run_production_pipeline flips to
        # inbox semantics before calling. (With user_submitted=True the
        # grade guard's _SkipRelevanceGuard skip-idiom prints 'failed',
        # which is the SMS path's pre-existing noise, not a db=None bug.)
        parser.user_submitted = False
        parser.run_post_extraction_pipeline(
            {k: list(v) for k, v in MIXED_FIXTURE.items()},
            [{'id': 'paste-demo', 'subject': 'Pasted email',
              'body': MIXED_TEXT, 'sender': 'paste-demo'}])
        out = capsys.readouterr().out
        # Both wrapper vocabularies for a caught exception: 'failed' and
        # 'skipped (non-fatal)'. Either one here means a pass threw on
        # db=None instead of skipping cleanly.
        assert 'failed' not in out, out
        assert 'skipped' not in out, out

    def test_no_pass_throws_on_the_specimen_with_prod_flags(
            self, monkeypatch, capsys):
        _set_flags(monkeypatch, PROD_FLAGS)
        _run(MODEL_RESPONSE)
        out = capsys.readouterr().out
        assert 'failed' not in out, out
        assert 'skipped' not in out, out

    def test_past_rows_filtered_against_todays_real_clock(self, monkeypatch):
        # Replay clock pin: a pasted email has no date header; as_of_date
        # stays None, so _pipeline_today is today's date in the parser tz
        # and the 2020 event is dropped while 2026-09 rows survive.
        _set_flags(monkeypatch, (), off=ALL_PIPELINE_FLAGS)
        parser = _demo_parser(MIXED_FIXTURE)
        assert parser.as_of_date is None
        parsed = paste_demo.parse_pasted_text(
            MIXED_TEXT, parser_factory=lambda: parser)
        titles = _titles(parsed['events'])
        assert 'Spring concert' not in titles
        assert 'Aquarium field trip' in titles


# ---------------------------------------------------------------------------
# Flags-off equivalence — pipeline-on-demo vs raw extraction
# ---------------------------------------------------------------------------

class TestFlagsOffEquivalence:
    def test_clean_fixture_loses_nothing_and_keeps_every_row(
            self, monkeypatch):
        """With every pipeline flag unset, no visible row of a clean
        (dup-free, future-dated) extraction is lost or retitled.

        NOT byte-identical, deliberately: always-on production passes
        still act — urgency recompute writes 'urgency' from deadline
        distance, to-do promotion may surface a dated to-do as an event,
        evidence stamping adds _attribution_evidence. Those are the
        product's behavior; the demo showing them is the point.
        """
        _set_flags(monkeypatch, (), off=ALL_PIPELINE_FLAGS)
        parsed = _run(MIXED_FIXTURE, text=MIXED_TEXT)
        assert 'Aquarium field trip' in _titles(parsed['events'])
        assert [a['task'] for a in parsed['action_items']] == [
            'Return the permission slip']
        assert [c['change'] for c in parsed['schedule_changes']] == [
            'Early dismissal']
        assert [b['item'] for b in parsed['items_to_bring']] == [
            'Bag lunch']

    def test_specimen_flags_off_matches_production_flags_off_shape(
            self, monkeypatch):
        """The demo now reproduces production's flags-off behavior on the
        specimen EXACTLY — including its known defect (the date-blind
        same-email dedup collapsing 13 events, keeping the Group-B row).
        Same pin as test_phase_in_pipeline.test_flags_off_is_todays_behavior;
        that is the 'one pipeline, no mirror' proof."""
        _set_flags(monkeypatch, (), off=ALL_PIPELINE_FLAGS)
        parsed = _run(MODEL_RESPONSE)
        assert sorted((e.get('date') or '')[:10]
                      for e in parsed['events']) == [
            '2026-09-09', '2026-09-11', '2026-09-15', '2026-09-18',
            '2026-09-21', '2026-09-22']
        assert any('Group B only' in t for t in _titles(parsed['events']))


# ---------------------------------------------------------------------------
# Fail-open + seams
# ---------------------------------------------------------------------------

class TestFailOpen:
    def test_pipeline_error_degrades_to_raw_extraction_not_floor(self):
        class _Boom:
            def _parse_user_submitted_batch(self, emails):
                return {k: list(v) for k, v in MIXED_FIXTURE.items()}

            def run_post_extraction_pipeline(self, all_results, emails):
                raise RuntimeError('pipeline exploded')

        parsed = paste_demo.parse_pasted_text(
            MIXED_TEXT, parser_factory=_Boom)
        assert 'Aquarium field trip' in _titles(parsed['events'])

    def test_fake_parser_without_pipeline_method_passes_through(self):
        # The offline seam the existing /try tests use: extraction-only
        # fakes keep working unchanged.
        class _ExtractOnly:
            def _parse_user_submitted_batch(self, emails):
                return {k: list(v) for k, v in MIXED_FIXTURE.items()}

        parsed = paste_demo.parse_pasted_text(
            MIXED_TEXT, parser_factory=_ExtractOnly)
        assert 'Spring concert' in _titles(parsed['events'])

    def test_extraction_items_get_source_fields_stamped(self):
        class _ExtractOnly:
            def _parse_user_submitted_batch(self, emails):
                return {'events': [{'title': 'Field trip',
                                    'date': '2026-09-18'}],
                        'action_items': [], 'schedule_changes': [],
                        'items_to_bring': []}

        parsed = paste_demo.parse_pasted_text(
            MIXED_TEXT, parser_factory=_ExtractOnly)
        ev = parsed['events'][0]
        assert ev['gmail_id'] == 'paste-demo'
        assert ev['source_sender'] == 'paste-demo'
