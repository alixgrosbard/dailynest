"""AI-cost plan Step E: does LOW reasoning read pictures as well as
today's default, for less money — proof-first, flag off by default.

This file has two jobs. The first is llm_client/sms_media unit coverage:
the env parse, the vendor-and-model gating on `reasoning_kwargs`, the
usage/thinking readers, the byte-identical-when-unset contract on the
outgoing request, and the fail-open fallback when a provider rejects the
reasoning control outright (a live flag flip must never be able to stop
picture reading from working). The second is `image_effort_bench.py`
itself: the pack is internally consistent (nothing is EXPECTED that was
not actually DRAWN), the matching helpers behave, and `run()` reaches the
right verdict from a scripted (never real) provider across the four
shapes the plan cares about — effort applied and cheaper, effort applied
but something real was lost, effort unverifiable, and the endpoint simply
refusing the control.

No test here makes a network call. Every `sms_media.ocr_image_outcome`
call in this file is against an injected fake client or a monkeypatched
function.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import image_effort_bench
import llm_client
import sms_media
import web_server


# ---------------------------------------------------------------------------
# Shared fakes (deliberately local, not imported from another test file —
# same convention as test_image_ocr_outcomes.py's own _Resp/_Block/_ScriptedClient)
# ---------------------------------------------------------------------------

JPEG = b'\xff\xd8jpeg-bytes'


class _Block:
    def __init__(self, type_, text=None, thinking=None):
        self.type = type_
        if text is not None:
            self.text = text
        if thinking is not None:
            self.thinking = thinking


class _Usage:
    def __init__(self, input_tokens=None, output_tokens=None,
                 cache_read_input_tokens=None, reasoning_tokens=None,
                 output_tokens_details=None):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cache_read_input_tokens = cache_read_input_tokens
        self.reasoning_tokens = reasoning_tokens
        if output_tokens_details is not None:
            self.output_tokens_details = output_tokens_details


class _Details:
    def __init__(self, reasoning_tokens=None):
        self.reasoning_tokens = reasoning_tokens


class _Resp:
    def __init__(self, text, stop_reason='end_turn', usage=None,
                 thinking_text=None):
        blocks = []
        if thinking_text is not None:
            blocks.append(_Block('thinking', thinking=thinking_text))
        blocks.append(_Block('text', text=text))
        self.content = blocks
        self.stop_reason = stop_reason
        self.usage = usage


class _StatusError(Exception):
    def __init__(self, status, msg=''):
        super().__init__(msg or f'status {status}')
        self.status_code = status


class _ScriptedCaptureClient:
    """Same idiom as test_image_ocr_outcomes.py's _ScriptedClient, plus it
    records every kwargs dict handed to `.create` so a test can inspect
    exactly what went over the wire on each attempt."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        outer = self

        class _Messages:
            def create(self, **kw):
                outer.calls.append(kw)
                step = outer.script.pop(0)
                if isinstance(step, BaseException):
                    raise step
                return step

        self.messages = _Messages()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(sms_media, '_sleep', lambda s: None)
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ('IMAGE_OCR_REASONING_EFFORT', 'ONESHOT_XAI_ENABLED'):
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# 1. llm_client.image_reasoning_effort / image_reasoning_scope
# ---------------------------------------------------------------------------

def test_effort_unset_is_none(monkeypatch):
    monkeypatch.delenv('IMAGE_OCR_REASONING_EFFORT', raising=False)
    assert llm_client.image_reasoning_effort() is None


def test_effort_blank_is_none(monkeypatch):
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', '   ')
    assert llm_client.image_reasoning_effort() is None


def test_effort_literal_default_is_none(monkeypatch):
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'default')
    assert llm_client.image_reasoning_effort() is None


def test_effort_accepts_case_and_whitespace(monkeypatch):
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'LOW ')
    assert llm_client.image_reasoning_effort() == 'low'


def test_effort_budget_form(monkeypatch):
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'budget:2048')
    assert llm_client.image_reasoning_effort() == 'budget:2048'


def test_effort_budget_clamps_in_kwargs_not_in_the_parse(monkeypatch):
    """image_reasoning_effort() itself never clamps -- the clamp is
    reasoning_kwargs's job, so the raw request stays inspectable."""
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'budget:10')
    assert llm_client.image_reasoning_effort() == 'budget:10'
    monkeypatch.setattr(llm_client, 'oneshot_xai_enabled', lambda: True)
    kw = llm_client.reasoning_kwargs('budget:10', 'grok-4.6')
    assert kw == {'thinking': {'type': 'enabled', 'budget_tokens': 1024}}


def test_effort_garbage_is_none(monkeypatch):
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'garbage')
    assert llm_client.image_reasoning_effort() is None
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'budget:notanumber')
    assert llm_client.image_reasoning_effort() is None


def test_image_reasoning_scope_values(monkeypatch):
    monkeypatch.delenv('IMAGE_OCR_REASONING_EFFORT', raising=False)
    assert llm_client.image_reasoning_scope() == 'default'
    for raw, expect in (('low', 'low'), ('medium', 'medium'),
                        ('high', 'high'), ('budget:1500', 'budget')):
        monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', raw)
        assert llm_client.image_reasoning_scope() == expect
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'nonsense')
    assert llm_client.image_reasoning_scope() == 'default'


# ---------------------------------------------------------------------------
# 2. llm_client.reasoning_kwargs
# ---------------------------------------------------------------------------

def test_reasoning_kwargs_empty_with_xai_off(monkeypatch):
    monkeypatch.setattr(llm_client, 'oneshot_xai_enabled', lambda: False)
    assert llm_client.reasoning_kwargs('low', 'grok-4.6') == {}


def test_reasoning_kwargs_empty_when_effort_unset_or_default():
    assert llm_client.reasoning_kwargs(None, 'grok-4.6') == {}
    assert llm_client.reasoning_kwargs('', 'grok-4.6') == {}
    assert llm_client.reasoning_kwargs('default', 'grok-4.6') == {}


def test_reasoning_kwargs_low_with_xai_on_and_grok_model(monkeypatch):
    monkeypatch.setattr(llm_client, 'oneshot_xai_enabled', lambda: True)
    assert llm_client.reasoning_kwargs('low', 'grok-4.6') == {
        'extra_body': {'reasoning_effort': 'low'}}


def test_reasoning_kwargs_budget_maps_to_thinking(monkeypatch):
    monkeypatch.setattr(llm_client, 'oneshot_xai_enabled', lambda: True)
    kw = llm_client.reasoning_kwargs('budget:4096', 'grok-4.6')
    assert kw == {'thinking': {'type': 'enabled', 'budget_tokens': 4096}}


def test_reasoning_kwargs_empty_for_non_grok_model(monkeypatch):
    """A model that does not resolve to grok never gets the control, even
    with xAI on and an effort asked for -- this is the guard that stops a
    stray env value from 400ing a real Anthropic call."""
    monkeypatch.setattr(llm_client, 'oneshot_xai_enabled', lambda: True)
    monkeypatch.setattr(llm_client, 'resolve_model',
                        lambda m: 'claude-sonnet-4-6')
    assert llm_client.reasoning_kwargs('low', 'claude-sonnet-4-6') == {}


# ---------------------------------------------------------------------------
# 3. llm_client.usage_summary / thinking_chars
# ---------------------------------------------------------------------------

def test_usage_summary_on_none_usage():
    class Resp:
        usage = None
    out = llm_client.usage_summary(Resp())
    assert out == {'input_tokens': None, 'output_tokens': None,
                   'cache_read_input_tokens': None,
                   'reasoning_tokens': None, 'raw': None,
                   'input_includes_cache': False, 'billed_usd': None,
                   'reasoning_effort_applied': None, 'transport': None}


def test_usage_summary_object_with_details():
    usage = _Usage(input_tokens=10, output_tokens=20,
                   cache_read_input_tokens=5,
                   output_tokens_details=_Details(reasoning_tokens=7))

    class Resp:
        pass
    r = Resp()
    r.usage = usage
    out = llm_client.usage_summary(r)
    assert out['input_tokens'] == 10
    assert out['output_tokens'] == 20
    assert out['cache_read_input_tokens'] == 5
    assert out['reasoning_tokens'] == 7
    assert out['raw'] is not None


def test_usage_summary_object_without_details_falls_back_to_top_level():
    usage = _Usage(input_tokens=1, output_tokens=2, reasoning_tokens=3)

    class Resp:
        pass
    r = Resp()
    r.usage = usage
    out = llm_client.usage_summary(r)
    assert out['reasoning_tokens'] == 3


def test_usage_summary_reasoning_tokens_none_means_not_reported():
    """Absent is None, not 0 -- the bench needs to tell 'reported zero
    reasoning' apart from 'never mentions reasoning at all'."""
    usage = _Usage(input_tokens=1, output_tokens=2)

    class Resp:
        pass
    r = Resp()
    r.usage = usage
    assert llm_client.usage_summary(r)['reasoning_tokens'] is None


def test_usage_summary_dict_shaped_usage():
    class Resp:
        pass
    r = Resp()
    r.usage = {'input_tokens': 9, 'output_tokens': 4,
              'reasoning_tokens': 1}
    out = llm_client.usage_summary(r)
    assert out['input_tokens'] == 9
    assert out['output_tokens'] == 4
    assert out['reasoning_tokens'] == 1
    assert out['raw'] == {'input_tokens': 9, 'output_tokens': 4,
                          'reasoning_tokens': 1}


def test_usage_summary_never_raises_on_a_broken_object():
    class Weird:
        @property
        def usage(self):
            raise RuntimeError('boom')
    out = llm_client.usage_summary(Weird())
    assert out['input_tokens'] is None


def test_thinking_chars_object_and_dict_blocks_and_ignores_other_types():
    class Obj:
        pass
    thinking_obj = Obj()
    thinking_obj.type = 'thinking'
    thinking_obj.thinking = 'abc'
    text_obj = Obj()
    text_obj.type = 'text'
    text_obj.text = 'not counted'
    thinking_dict = {'type': 'thinking', 'thinking': 'de'}

    class Resp:
        pass
    r = Resp()
    r.content = [thinking_obj, text_obj, thinking_dict]
    assert llm_client.thinking_chars(r) == len('abc') + len('de')


def test_thinking_chars_zero_when_no_content():
    class Resp:
        content = None
    assert llm_client.thinking_chars(Resp()) == 0


# ---------------------------------------------------------------------------
# 4. sms_media.ocr_image_outcome: byte-identity when the flag is unset
# ---------------------------------------------------------------------------

def test_request_is_byte_identical_when_flag_unset(monkeypatch):
    client = _ScriptedCaptureClient([_Resp('Field trip Friday')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_TEXT
    assert set(client.calls[0].keys()) == {'model', 'max_tokens', 'messages'}
    assert out.reasoning_effort == ''


def test_injected_legacy_client_carries_low_control_body(
        monkeypatch):
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'low')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    client = _ScriptedCaptureClient([_Resp('Field trip Friday')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert client.calls[0]['extra_body'] == {'reasoning_effort': 'low'}
    assert out.reasoning_effort == 'low'


def test_explicit_default_bypasses_the_live_flag(monkeypatch):
    """The bench's 'default' arm must ask for nothing even while the live
    flag is set to 'low' elsewhere -- that is how it can compare 'today'
    against a candidate in the same process."""
    monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', 'low')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    client = _ScriptedCaptureClient([_Resp('Field trip Friday')])
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=client, reasoning_effort='default')
    assert 'extra_body' not in client.calls[0]
    assert 'thinking' not in client.calls[0]
    assert out.reasoning_effort == ''


# ---------------------------------------------------------------------------
# 5. sms_media.ocr_image_outcome: rejected-control fallback
# ---------------------------------------------------------------------------

def test_rejected_reasoning_control_falls_back_and_retries(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    err = _StatusError(400, 'Unknown parameter: reasoning_effort')
    client = _ScriptedCaptureClient([err, _Resp('Picture Day Oct 3')])
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=client, reasoning_effort='budget:2048')
    assert out.status == sms_media.STATUS_TEXT
    assert out.attempts == 2
    assert len(client.calls) == 2
    assert out.reasoning_effort == 'rejected:budget:2048'
    assert 'thinking' in client.calls[0]
    assert 'thinking' not in client.calls[1]
    assert any('provider rejected the reasoning control' in line
              for line in out.log)


def test_rejection_marker_matches_thinking_and_unrecognized_too(
        monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    for phrasing in ("unrecognized parameter: thinking",
                    "unexpected parameter 'thinking'",
                    "the 'thinking' field is not supported"):
        err = _StatusError(400, phrasing)
        client = _ScriptedCaptureClient([err, _Resp('ok')])
        out = sms_media.ocr_image_outcome(
            JPEG, 'image/jpeg', client=client,
            reasoning_effort='budget:2048')
        assert out.status == sms_media.STATUS_TEXT, phrasing
        assert out.reasoning_effort == 'rejected:budget:2048', phrasing


def test_invalid_image_error_does_not_trigger_the_fallback(monkeypatch):
    """A 400 about the IMAGE, not the reasoning control, must stay a
    normal provider_rejected failure -- one attempt, no retry, no
    reasoning_effort label rewrite."""
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    err = _StatusError(
        400, "{'code': 'invalid_image', 'error': 'Image has 437 total "
             "pixels (23x19), which is below the minimum of 512 pixels.'}")
    client = _ScriptedCaptureClient([err, _Resp('never')])
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=client, reasoning_effort='budget:2048')
    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'provider_rejected'
    assert out.attempts == 1
    assert len(client.calls) == 1


def test_rejection_fallback_consumes_budget_not_a_fresh_one(monkeypatch):
    """The strip-and-retry spends one of the same MAX_ATTEMPTS tries; the
    retry that follows counts as attempt 2, not a fresh attempt 1."""
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    err = _StatusError(400, 'unknown parameter: reasoning_effort')
    client = _ScriptedCaptureClient([err, _StatusError(500, 'blip'),
                                     _Resp('third try')])
    monkeypatch.setattr(sms_media, '_sleep', lambda s: None)
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=client, reasoning_effort='budget:2048')
    assert out.status == sms_media.STATUS_TEXT
    assert out.attempts == 3
    assert len(client.calls) == 3
    assert 'thinking' not in client.calls[1]
    assert 'thinking' not in client.calls[2]


def test_second_400_after_the_strip_is_a_normal_terminal_failure(
        monkeypatch):
    """Once the control is gone, a later 400 -- even one whose text still
    happens to mention the control -- is about the picture and must NOT
    be retried leniently. Fallback fires exactly once."""
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    err1 = _StatusError(400, 'unknown parameter: reasoning_effort')
    err2 = _StatusError(400, 'invalid_image: below the minimum of 512 '
                             'pixels (reasoning unrelated)')
    client = _ScriptedCaptureClient([err1, err2, _Resp('never')])
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=client, reasoning_effort='budget:2048')
    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'provider_rejected'
    assert out.retryable is False
    assert out.attempts == 2
    assert len(client.calls) == 2
    assert out.reasoning_effort == 'rejected:budget:2048'
    assert sum('provider rejected the reasoning control' in line
               for line in out.log) == 1


# ---------------------------------------------------------------------------
# 6. sms_media.ocr_image_outcome: usage/thinking populate the outcome
# ---------------------------------------------------------------------------

def test_usage_and_thinking_chars_populate_every_status(monkeypatch):
    usage = _Usage(input_tokens=123, output_tokens=45, reasoning_tokens=9)
    client = _ScriptedCaptureClient(
        [_Resp('Field trip Friday', usage=usage, thinking_text='hmm 12345')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.usage['input_tokens'] == 123
    assert out.usage['output_tokens'] == 45
    assert out.usage['reasoning_tokens'] == 9
    assert out.thinking_chars == len('hmm 12345')

    usage2 = _Usage(input_tokens=1, output_tokens=1)
    client2 = _ScriptedCaptureClient([_Resp('NONE', usage=usage2)])
    out2 = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client2)
    assert out2.status == sms_media.STATUS_NO_TEXT
    assert out2.usage['input_tokens'] == 1


def test_failed_outcome_has_empty_usage_defaults():
    client = _ScriptedCaptureClient([_StatusError(401, 'nope')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_FAILED
    assert out.usage == {}
    assert out.thinking_chars == 0


# ---------------------------------------------------------------------------
# 7. image_effort_bench.build_pack(): internal consistency
# ---------------------------------------------------------------------------

_EXPECTED_CATEGORIES = {
    'narrow_flyer', 'image_calendar', 'dense_newsletter', 'invitation',
    'low_res', 'correction', 'decorative', 'tiny_logo', 'schedule_table',
    'permission_slip', 'photographed_flyer', 'multi_kid_roster',
}


def test_pack_has_at_least_twelve_cases_covering_every_category():
    pack = image_effort_bench.build_pack()
    assert len(pack) >= 12
    categories = {c['category'] for c in pack}
    assert _EXPECTED_CATEGORIES <= categories


def test_pack_pngs_open_with_pillow_and_sizes_match():
    from PIL import Image
    for case in image_effort_bench.build_pack():
        im = Image.open(__import__('io').BytesIO(case['png']))
        im.load()
        assert im.size == (case['width'], case['height'])
        assert case['content_type'] == 'image/png'


def test_pack_expected_facts_nonempty_except_decorative_and_tiny_logo():
    for case in image_effort_bench.build_pack():
        if case['category'] in ('decorative', 'tiny_logo'):
            continue
        assert case['expected_facts'], case['name']


def test_pack_is_self_consistent_facts_are_a_subset_of_what_was_drawn():
    """Every expected fact must be provably contained in that case's own
    drawn_lines -- the pack can never expect something it did not draw."""
    for case in image_effort_bench.build_pack():
        drawn = image_effort_bench.normalize(' '.join(case['drawn_lines']))
        for fact in case['expected_facts']:
            nf = image_effort_bench.normalize(fact)
            assert nf in drawn, (case['name'], fact)
        for anchor, fact, _gap in case['relations']:
            assert image_effort_bench.normalize(anchor) in drawn, \
                (case['name'], anchor)
            assert image_effort_bench.normalize(fact) in drawn, \
                (case['name'], fact)


def test_decorative_case_expects_nothing():
    pack = {c['name']: c for c in image_effort_bench.build_pack()}
    dec = pack['decorative']
    assert dec['expect_none'] is True
    assert dec['expected_facts'] == []
    assert dec['relations'] == []


def test_tiny_logo_accepts_multiple_statuses():
    pack = {c['name']: c for c in image_effort_bench.build_pack()}
    tiny = pack['tiny_logo']
    assert set(tiny.get('accept_statuses') or ()) >= {'no_text', 'text'}


def test_pack_is_deterministic_across_calls():
    p1 = image_effort_bench.build_pack()
    p2 = image_effort_bench.build_pack()
    for c1, c2 in zip(p1, p2):
        assert c1['png'] == c2['png'], c1['name']


# ---------------------------------------------------------------------------
# 8. Matching helpers
# ---------------------------------------------------------------------------

def test_normalize_case_and_punctuation_and_curly_quotes():
    assert image_effort_bench.normalize("Rowan\u2019s   Party!!") == \
        "rowan s party"
    assert image_effort_bench.normalize('Sept19-Sept20') == 'sept19 sept20'


def test_fact_found_basic():
    text = 'Saturday, October 4 at 2:00 PM\nRSVP by September 27'
    assert image_effort_bench.fact_found(text, 'Saturday, October 4 at 2:00 PM')
    assert image_effort_bench.fact_found(text, 'RSVP by September 27')
    assert not image_effort_bench.fact_found(text, 'Sunday, November 5')


def test_fact_found_empty_fact_is_false():
    assert not image_effort_bench.fact_found('anything', '')
    assert not image_effort_bench.fact_found('anything', '   ')


def test_relation_holds_within_gap():
    text = 'Fri 3   Picture Day'
    assert image_effort_bench.relation_holds(text, 'Fri 3', 'Picture Day', 20)


def test_relation_fails_beyond_gap():
    text = 'Fri 3' + (' ' * 200) + 'Picture Day'
    assert not image_effort_bench.relation_holds(
        text, 'Fri 3', 'Picture Day', 20)


def test_relation_checks_every_occurrence_of_the_anchor():
    """A short anchor like a bare day number can repeat; the relation must
    hold if ANY occurrence satisfies the gap, not only the first."""
    text = 'Fri 3 nothing here at all. Fri 3 Picture Day'
    assert image_effort_bench.relation_holds(text, 'Fri 3', 'Picture Day', 20)


def test_relation_missing_anchor_or_fact_is_false():
    assert not image_effort_bench.relation_holds('no anchor here', 'Fri 3',
                                                  'Picture Day', 40)
    assert not image_effort_bench.relation_holds('Fri 3 only', 'Fri 3',
                                                  'Picture Day', 40)


# ---------------------------------------------------------------------------
# 9. run(execute=False): dry run
# ---------------------------------------------------------------------------

def test_dry_run_reports_planned_counts_and_makes_no_model_call():
    report = image_effort_bench.run(execute=False)
    assert report['executed'] is False
    assert report['arms'] == ['default', 'low']
    assert report['repeats'] == 2
    assert len(report['pack_summary']) == len(image_effort_bench.build_pack())
    assert report['planned_ocr_calls'] == \
        len(image_effort_bench.build_pack()) * 2 * 2
    assert report['planned_writer_calls'] == 0
    assert 'no model call was made' in report['note']


def test_dry_run_with_letter_reports_planned_writer_calls():
    report = image_effort_bench.run(execute=False, letter=True)
    assert report['planned_writer_calls'] == 2 * len(report['arms'])


def test_dry_run_unknown_arms_fall_back_to_default():
    report = image_effort_bench.run(execute=False, arms=('not-a-real-arm',))
    assert report['arms'] == list(image_effort_bench.DEFAULT_ARMS)


def test_dry_run_repeats_clamped_to_range():
    assert image_effort_bench.run(execute=False, repeats=0)['repeats'] == 1
    assert image_effort_bench.run(execute=False, repeats=99)['repeats'] == 10


# ---------------------------------------------------------------------------
# 10. run(execute=True): scripted verdicts
# ---------------------------------------------------------------------------

def _by_png():
    return {c['png']: c for c in image_effort_bench.build_pack()}


def _value_to_arm():
    return {v: k for k, v in image_effort_bench.ARMS.items()}


def _correct_status(case):
    return (sms_media.STATUS_NO_TEXT if case['expect_none']
           else sms_media.STATUS_TEXT)


def test_run_execute_passes_when_effort_applied_and_cheaper(monkeypatch):
    by_png = _by_png()
    value_to_arm = _value_to_arm()
    usage_by_arm = {
        'default': {'input_tokens': 500, 'output_tokens': 200,
                    'cache_read_input_tokens': None,
                    'reasoning_tokens': 100, 'raw': {}},
        'low': {'input_tokens': 500, 'output_tokens': 100,
                'cache_read_input_tokens': None,
                'reasoning_tokens': 20, 'raw': {}},
    }

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                caller='', reasoning_effort=None):
        case = by_png[png]
        arm = value_to_arm.get(reasoning_effort, 'default')
        usage = dict(usage_by_arm[arm])
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(case['drawn_lines']),
            attempts=1, reasoning_effort=reasoning_effort or '',
            usage=usage, thinking_chars=usage['reasoning_tokens'] * 3)

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=2)
    assert report['effort_evidence']['applied'] is True
    assert report['verdict'] == 'passes', report['reasons']
    assert report['reasons'] == []
    assert report['summary']['low']['estimated_cost_usd'] < \
        report['summary']['default']['estimated_cost_usd']


def test_run_execute_keeps_current_when_candidate_misses_a_fact_once(
        monkeypatch):
    by_png = _by_png()
    value_to_arm = _value_to_arm()
    usage_by_arm = {
        'default': {'input_tokens': 500, 'output_tokens': 200,
                    'cache_read_input_tokens': None,
                    'reasoning_tokens': 100, 'raw': {}},
        'low': {'input_tokens': 500, 'output_tokens': 100,
                'cache_read_input_tokens': None,
                'reasoning_tokens': 20, 'raw': {}},
    }
    DROPPED_FACT = 'Saturday, October 4'
    seen = 0

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                caller='', reasoning_effort=None):
        nonlocal seen
        case = by_png[png]
        arm = value_to_arm.get(reasoning_effort, 'default')
        lines = list(case['drawn_lines'])
        if arm == 'low' and case['name'] == 'narrow_flyer' and seen == 0:
            lines = [ln for ln in lines if DROPPED_FACT not in ln]
            seen += 1
        usage = dict(usage_by_arm[arm])
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(lines), attempts=1,
            reasoning_effort=reasoning_effort or '', usage=usage,
            thinking_chars=usage['reasoning_tokens'] * 3)

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=2)
    assert report['verdict'] == 'keep current reasoning'
    joined_reasons = ' '.join(report['reasons'])
    assert DROPPED_FACT in joined_reasons
    assert 'narrow_flyer' in joined_reasons


def test_run_execute_unverifiable_when_no_signal_differs(monkeypatch):
    by_png = _by_png()

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                caller='', reasoning_effort=None):
        case = by_png[png]
        usage = {'input_tokens': 400, 'output_tokens': 150,
                'cache_read_input_tokens': None,
                'reasoning_tokens': None, 'raw': {}}
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(case['drawn_lines']),
            attempts=1, reasoning_effort=reasoning_effort or '',
            usage=usage, thinking_chars=0)

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=2)
    assert report['effort_evidence']['applied'] is None
    assert report['verdict'] == 'keep current reasoning: effort not verifiably applied'


def test_run_execute_blocks_a_candidate_fact_missing_in_both_arms(monkeypatch):
    by_png = _by_png()
    value_to_arm = _value_to_arm()
    dropped = 'Saturday, October 4'

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                 caller='', reasoning_effort=None):
        case = by_png[png]
        arm = value_to_arm.get(reasoning_effort, 'default')
        lines = [line for line in case['drawn_lines'] if dropped not in line]
        usage = {'input_tokens': 500,
                 'output_tokens': 100 if arm == 'low' else 200,
                 'cache_read_input_tokens': None,
                 'reasoning_tokens': 20 if arm == 'low' else 100, 'raw': {}}
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(lines), attempts=1,
            reasoning_effort=reasoning_effort or '', usage=usage,
            thinking_chars=usage['reasoning_tokens'] * 3)

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=2)
    assert report['verdict'] == 'keep current reasoning'
    assert any('candidate missed required OCR facts' in reason
               for reason in report['reasons'])


def test_run_execute_rejected_by_endpoint(monkeypatch):
    by_png = _by_png()
    value_to_arm = _value_to_arm()

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                caller='', reasoning_effort=None):
        case = by_png[png]
        arm = value_to_arm.get(reasoning_effort, 'default')
        usage = {'input_tokens': 400, 'output_tokens': 150,
                'cache_read_input_tokens': None,
                'reasoning_tokens': None, 'raw': {}}
        label = ('rejected:' + str(reasoning_effort)) if arm == 'low' else ''
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(case['drawn_lines']),
            attempts=1, reasoning_effort=label, usage=usage,
            thinking_chars=0)

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=2)
    assert report['effort_evidence']['applied'] is False
    assert report['effort_evidence']['outcome'] == 'rejected'
    assert report['effort_evidence']['note'].startswith('rejected by endpoint')
    assert report['verdict'] == \
        'keep current reasoning: endpoint rejected the control'
    assert any('endpoint rejected the control' in r
               for r in report['reasons'])
    assert report['summary']['low']['rejected_controls'] > 0


def test_run_execute_accepted_but_not_honored(monkeypatch):
    """Provider takes the control (no 400) and reports reasoning tokens,
    but the candidate arm thinks just as much as default -- that is a
    different sentence from 'rejected' and the report must say so."""
    by_png = _by_png()
    value_to_arm = _value_to_arm()

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                caller='', reasoning_effort=None):
        case = by_png[png]
        arm = value_to_arm.get(reasoning_effort, 'default')
        usage = {'input_tokens': 400, 'output_tokens': 150,
                'cache_read_input_tokens': None,
                'reasoning_tokens': 900, 'raw': {}}
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(case['drawn_lines']),
            attempts=1, reasoning_effort=(reasoning_effort or ''),
            usage=usage, thinking_chars=0)

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=2)
    assert report['effort_evidence']['applied'] is False
    assert report['effort_evidence']['outcome'] == 'not_honored'
    assert report['verdict'] == ('keep current reasoning: endpoint accepted '
                                 'the control but did not honor it')
    assert report['summary']['low']['rejected_controls'] == 0


def test_run_execute_never_raises_on_a_call_that_throws(monkeypatch):
    def fake_ocr(png, content_type, client=None, attempts_used=0,
                caller='', reasoning_effort=None):
        raise RuntimeError('provider is down')

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=1)
    assert report['executed'] is True
    for call in report['calls']:
        assert call['status'] == 'error'


def test_effort_evidence_does_not_treat_more_output_as_low_applied():
    evidence = image_effort_bench._effort_evidence(
        {'reasoning_tokens': None, 'thinking_chars_total': 0,
         'output_tokens': 100, 'rejected_controls': 0},
        {'reasoning_tokens': None, 'thinking_chars_total': 0,
         'output_tokens': 140, 'rejected_controls': 0})
    assert evidence['applied'] is None
    assert evidence['outcome'] == 'unverifiable'


def test_estimate_cost_accounts_for_cached_input_at_cached_rate():
    # xAI's response reports 500k normal input separately from 500k cached
    # input. At $2/M and $0.50/M this is $1.25, not the old $1 estimate.
    assert image_effort_bench._estimate_cost_usd(
        'grok-4.6', 500_000, 0, 500_000) == pytest.approx(1.25)


def test_run_execute_fails_closed_when_an_arm_has_a_missing_ocr_output(
        monkeypatch):
    by_png = _by_png()
    value_to_arm = _value_to_arm()

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                 caller='', reasoning_effort=None):
        case = by_png[png]
        arm = value_to_arm.get(reasoning_effort, 'default')
        if arm == 'default' and case['name'] == 'narrow_flyer':
            raise RuntimeError('provider is down')
        usage = {'input_tokens': 500,
                 'output_tokens': 100 if arm == 'low' else 200,
                 'cache_read_input_tokens': None,
                 'reasoning_tokens': 20 if arm == 'low' else 100,
                 'raw': {}}
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(case['drawn_lines']),
            attempts=1, reasoning_effort=reasoning_effort or '', usage=usage,
            thinking_chars=usage['reasoning_tokens'] * 3)

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=1)
    assert report['verdict'] == 'keep current reasoning'
    assert any('missing or incomplete OCR output' in reason
               for reason in report['reasons'])


def test_letter_check_compares_source_bound_rows_instead_of_titles(
        monkeypatch):
    by_png = _by_png()
    value_to_arm = _value_to_arm()

    def fake_ocr(png, content_type, client=None, attempts_used=0,
                 caller='', reasoning_effort=None):
        case = by_png[png]
        arm = value_to_arm.get(reasoning_effort, 'default')
        usage = {'input_tokens': 500,
                 'output_tokens': 100 if arm == 'low' else 200,
                 'cache_read_input_tokens': None,
                 'reasoning_tokens': 20 if arm == 'low' else 100,
                 'raw': {}}
        return sms_media.OcrOutcome(
            _correct_status(case), text='\n'.join(case['drawn_lines']),
            attempts=1, reasoning_effort=reasoning_effort or '', usage=usage,
            thinking_chars=usage['reasoning_tokens'] * 3)

    def fake_rows(transcript, case_name, arm, model=None, today_iso=None):
        return ([{'kind': 'event', 'source_email_id': f'bench-{case_name}',
                  'title': 'fall festival',
                  'date': '2025-09-20' if arm == 'low' else '2025-09-19',
                  'time': '', 'child': 'Family'}], [], {})

    monkeypatch.setattr(sms_media, 'ocr_image_outcome', fake_ocr)
    monkeypatch.setattr(image_effort_bench, '_letter_rows_from_transcript',
                        fake_rows)
    report = image_effort_bench.run(
        execute=True, arms=('default', 'low'), repeats=1, letter=True)
    assert report['verdict'] == 'keep current reasoning'
    assert report['letter']['golden_missing']
    assert 'letter_date_mismatches' not in report['letter']


def test_letter_golden_rejects_swapped_dates_and_wrong_child():
    rows = [
        {'kind': 'event', 'title': 'picture day',
         'date': '2025-10-10', 'time': '', 'child': 'Family',
         'source_email_id': 'bench-image_calendar'},
        {'kind': 'event', 'title': 'early dismissal',
         'date': '2025-10-03', 'time': '', 'child': 'Family',
         'source_email_id': 'bench-image_calendar'},
        {'kind': 'event', 'title': 'board game night',
         'date': '2025-10-17', 'time': '', 'child': 'Family',
         'source_email_id': 'bench-image_calendar'},
        {'kind': 'event', 'title': 'fall festival',
         'date': '2025-10-24', 'time': '', 'child': 'Avery',
         'source_email_id': 'bench-image_calendar'},
    ]
    missing = image_effort_bench._letter_golden_missing(
        rows, 'image_calendar')
    assert {row['fact'] for row in missing} == {
        'picture day', 'early dismissal', 'fall festival'}


def test_letter_golden_rejects_extra_same_date_wrong_title_or_child():
    rows = [
        {'kind': 'event', 'title': 'picture day', 'date': '2025-10-03',
         'time': '', 'child': 'Family', 'source_email_id': 'bench-image_calendar'},
        {'kind': 'event', 'title': 'picture day reminder', 'date': '2025-10-03',
         'time': '', 'child': 'Avery', 'source_email_id': 'bench-image_calendar'},
    ]
    extras = image_effort_bench._letter_unexpected_rows(
        rows, 'image_calendar')
    assert len(extras) == 1


def test_letter_golden_accepts_unknown_schoolwide_audience():
    rows = [
        {'kind': 'event', 'title': 'picture day', 'date': '2025-10-03',
         'time': '', 'child': 'Unknown', 'source_email_id': 'bench-image_calendar'},
        {'kind': 'event', 'title': 'early dismissal', 'date': '2025-10-10',
         'time': '', 'child': 'Unknown', 'source_email_id': 'bench-image_calendar'},
        {'kind': 'event', 'title': 'board game night', 'date': '2025-10-17',
         'time': '', 'child': 'Unknown', 'source_email_id': 'bench-image_calendar'},
        {'kind': 'event', 'title': 'fall festival', 'date': '2025-10-24',
         'time': '', 'child': 'Unknown', 'source_email_id': 'bench-image_calendar'},
    ]
    assert image_effort_bench._letter_golden_missing(
        rows, 'image_calendar') == []
    assert image_effort_bench._letter_unexpected_rows(
        rows, 'image_calendar') == []


# ---------------------------------------------------------------------------
# 11. spawn(): background thread + shadow artifact
# ---------------------------------------------------------------------------

def test_spawn_saves_a_shadow_artifact_with_the_verdict_in_the_subject(
        monkeypatch):
    captured = {}

    monkeypatch.setattr(
        image_effort_bench, 'run',
        lambda **kw: {'verdict': 'passes', 'bench': 'image_effort_bench'})

    def fake_save(source_email, subject, html):
        captured['source_email'] = source_email
        captured['subject'] = subject
        captured['html'] = html
        return '/tmp/fake-artifact.html'

    monkeypatch.setattr(image_effort_bench.oneshot_digest,
                        'save_shadow_artifact', fake_save)
    t = image_effort_bench.spawn(arms=('default', 'low'), repeats=1,
                                 letter=False)
    t.join(timeout=5)
    assert captured['subject'] == '[image effort bench] passes'
    assert 'passes' in captured['html']
    assert captured['source_email'] == \
        image_effort_bench.oneshot_digest.FOUNDER_SHADOW_TO


def test_spawn_saves_a_failure_artifact_when_run_raises(monkeypatch):
    captured = {}

    def boom(**kw):
        raise RuntimeError('kaboom')

    monkeypatch.setattr(image_effort_bench, 'run', boom)

    def fake_save(source_email, subject, html):
        captured['subject'] = subject
        captured['html'] = html
        return '/tmp/fake.html'

    monkeypatch.setattr(image_effort_bench.oneshot_digest,
                        'save_shadow_artifact', fake_save)
    t = image_effort_bench.spawn(arms=('default', 'low'), repeats=1)
    t.join(timeout=5)
    assert captured['subject'] == '[image effort bench failed]'
    assert 'kaboom' in captured['html']


# ---------------------------------------------------------------------------
# 12. Flag registry
# ---------------------------------------------------------------------------

def test_flag_registered_as_enum():
    reg = {name: kind for name, kind, _c in web_server._KNOWN_FLAGS}
    assert reg.get('IMAGE_OCR_REASONING_EFFORT') == 'enum'


def test_flag_registered_in_enum_flags_with_a_real_resolver():
    assert 'IMAGE_OCR_REASONING_EFFORT' in web_server._ENUM_FLAGS
    mod, fn, allowed, default, meaning = \
        web_server._ENUM_FLAGS['IMAGE_OCR_REASONING_EFFORT']
    assert mod == 'llm_client' and fn == 'image_reasoning_scope'
    assert default in allowed
    assert meaning.strip()
    import importlib
    assert callable(getattr(importlib.import_module(mod), fn))


def test_flags_readout_matches_the_live_resolver(monkeypatch):
    web_server.app.config['TESTING'] = True
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    with web_server.app.test_client() as c:
        for raw in (None, 'low', 'medium', 'high', 'budget:2048', 'junk'):
            if raw is None:
                monkeypatch.delenv('IMAGE_OCR_REASONING_EFFORT',
                                   raising=False)
            else:
                monkeypatch.setenv('IMAGE_OCR_REASONING_EFFORT', raw)
            resp = c.get('/admin/flags?key=test-admin-key')
            flags = resp.get_json()['flags']
            assert flags['IMAGE_OCR_REASONING_EFFORT']['value'] == \
                llm_client.image_reasoning_scope()


# ---------------------------------------------------------------------------
# 13. Admin route
# ---------------------------------------------------------------------------

@pytest.fixture
def bench_client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


def test_route_404_without_key(bench_client):
    r = bench_client.get('/admin/image-effort-bench')
    assert r.status_code == 404


def test_route_404_with_wrong_key(bench_client):
    r = bench_client.get('/admin/image-effort-bench?key=nope')
    assert r.status_code == 404


def test_route_dry_run_returns_the_report(bench_client):
    r = bench_client.get('/admin/image-effort-bench?key=test-admin-key')
    assert r.status_code == 200
    body = r.get_json()
    assert body['executed'] is False
    assert body['arms'] == ['default', 'low']


def test_route_dry_run_honors_arms_repeats_letter_params(bench_client):
    r = bench_client.get(
        '/admin/image-effort-bench?key=test-admin-key&arms=default,budget'
        '&repeats=1&letter=1')
    assert r.status_code == 200
    body = r.get_json()
    assert set(body['arms']) == {'default', 'budget'}
    assert body['repeats'] == 1
    assert body['planned_writer_calls'] == 2 * len(body['arms'])


def test_route_execute_starts_a_background_run_and_returns_immediately(
        bench_client, monkeypatch):
    started = {}

    def fake_spawn(**kw):
        started.update(kw)

        class _T:
            def join(self, timeout=None):
                pass
        return _T()

    monkeypatch.setattr(image_effort_bench, 'spawn', fake_spawn)
    r = bench_client.get(
        '/admin/image-effort-bench?key=test-admin-key&execute=1')
    assert r.status_code == 200
    body = r.get_json()
    assert body['status'] == 'started'
    assert started.get('repeats') == 2
    assert started.get('letter') is False


def test_route_unknown_arm_names_are_filtered(bench_client):
    r = bench_client.get(
        '/admin/image-effort-bench?key=test-admin-key'
        '&arms=default,not-a-real-arm')
    body = r.get_json()
    assert body['arms'] == ['default']
