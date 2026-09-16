"""WRITER_PROMPT_CACHE_PREFIX — AI-cost plan Step D.

Pins: OFF is byte-identical (no marker, no `system` kwarg); ON splits the
prompt into a stable rulebook with no family name, kid name, date, or
email number, and a briefing body carrying all of that; the split point
survives one-brain rules 13/14, Sunday planning, the xAI vs Anthropic
kwargs shape, and a JSON-nudge retry. `WRITER_PROMPT_CACHE_PREFIX_ACCOUNTS`
only narrows.
"""

import re
import sys
import types
from datetime import date
from email.utils import parsedate_to_datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import oneshot_digest as od

PARENT = {'display_name': 'Sam Rivera', 'email': 'sam.rivera@example.com'}
OTHER_PARENT = {'display_name': 'Jamie Chen', 'email': 'jamie.chen@example.com'}
KIDS = [
    {'name': 'Avery', 'grade': 2, 'school': 'Maple Street Elementary'},
    {'name': 'Rowan', 'grade': -1, 'school': 'Maple Street Elementary'},
]
OTHER_KIDS = [{'name': 'Poppy', 'grade': 4, 'school': 'Riverside Academy'}]
EMAILS = [{
    'gmail_id': 'em-1',
    'sender': 'Maple Street Elementary <office@maplestreet.example.org>',
    'subject': 'Curriculum Night this Thursday',
    'date': 'Mon, 08 Sep 2025 09:12:00 -0400',
    'body': 'Join us Thursday at 6:30pm in Room 214 for Curriculum Night.',
}]
TODAY = '2025-09-15'  # Monday
SUNDAY_TODAY = '2026-09-06'  # Sunday, per CLAUDE.md's Sunday planning ship


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ('WRITER_PROMPT_CACHE_PREFIX',
                 'WRITER_PROMPT_CACHE_PREFIX_ACCOUNTS',
                 'ONESHOT_XAI_ENABLED', 'ONESHOT_ONE_BRAIN_TWO_LAYER',
                 'ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS',
                 'SUNDAY_PLANNING', 'SUNDAY_PLANNING_ACCOUNTS',
                 'ONESHOT_JSON_NUDGE_RETRY'):
        monkeypatch.delenv(name, raising=False)
    yield


def _build(profile=PARENT, kids=KIDS, emails=EMAILS, today=TODAY,
           one_brain=None, cache_prefix=None):
    return od.build_oneshot_prompt(
        profile, kids, emails, today, remember_block='', extra_rules='',
        one_brain_override=one_brain, cache_prefix_override=cache_prefix)


# --------------------------------------------------------------------------
# OFF path stays byte-identical
# --------------------------------------------------------------------------

class TestOff:

    @pytest.mark.parametrize('one_brain', [True, False])
    def test_no_marker_when_off(self, one_brain):
        p = _build(one_brain=one_brain, cache_prefix=False)
        assert od.PROMPT_SPLIT_MARKER not in p

    @pytest.mark.parametrize('one_brain', [True, False])
    def test_create_kwargs_has_no_system_when_off(self, one_brain):
        p = _build(one_brain=one_brain, cache_prefix=False)
        kw = od._oneshot_create_kwargs('claude-sonnet-4-6', p)
        assert 'system' not in kw
        assert 'extra_headers' not in kw
        assert len(kw['messages']) == 1
        assert kw['messages'][0]['content'] == p

    def test_env_off_by_default(self):
        assert od.prompt_cache_prefix_enabled() is False
        assert od.prompt_cache_prefix_enabled_for(PARENT['email']) is False


# --------------------------------------------------------------------------
# ON: the split contract
# --------------------------------------------------------------------------

class TestOn:

    def test_marker_present_exactly_once(self):
        p = _build(cache_prefix=True)
        assert p.count(od.PROMPT_SPLIT_MARKER) == 1

    def test_marker_present_exactly_once_via_env(self, monkeypatch):
        monkeypatch.setenv('WRITER_PROMPT_CACHE_PREFIX', '1')
        p = _build(cache_prefix=None)
        assert p.count(od.PROMPT_SPLIT_MARKER) == 1

    def test_stable_excludes_family_content(self):
        p = _build(cache_prefix=True)
        stable, body = od.split_cached_prompt(p)
        assert stable is not None
        for needle in ('Sam', 'Avery', 'Rowan', TODAY,
                       'Curriculum Night this Thursday', 'EMAIL 1'):
            assert needle not in stable, needle
        assert 'THIS BRIEFING' in body
        for needle in ('Sam', 'Avery', 'Rowan', TODAY,
                       'Curriculum Night this Thursday'):
            assert needle in body, needle

    def test_body_excludes_remember_block_from_stable(self):
        remember = 'REMEMBER: last time you told us to skip PTA emails.'
        p = od.build_oneshot_prompt(
            PARENT, KIDS, EMAILS, TODAY, remember_block=remember,
            extra_rules='', cache_prefix_override=True)
        stable, body = od.split_cached_prompt(p)
        assert remember not in stable
        assert remember in body

    def test_stable_identical_across_families_days_windows(self):
        p1 = _build(profile=PARENT, kids=KIDS, today=TODAY, cache_prefix=True)
        p2 = _build(profile=OTHER_PARENT, kids=OTHER_KIDS,
                    today='2025-11-03', emails=[{
                        'gmail_id': 'em-9', 'sender': 'x@example.org',
                        'subject': 'Different subject entirely',
                        'date': 'Mon, 03 Nov 2025 08:00:00 -0400',
                        'body': 'Some other body text altogether.',
                    }], cache_prefix=True)
        s1, _ = od.split_cached_prompt(p1)
        s2, _ = od.split_cached_prompt(p2)
        assert s1 == s2

    def test_stable_differs_by_one_brain_value(self):
        p_true = _build(one_brain=True, cache_prefix=True)
        p_false = _build(one_brain=False, cache_prefix=True)
        s_true, _ = od.split_cached_prompt(p_true)
        s_false, _ = od.split_cached_prompt(p_false)
        assert s_true != s_false


# --------------------------------------------------------------------------
# One-brain rules 13/14
# --------------------------------------------------------------------------

class TestOneBrainDecisionRules:

    def test_stable_carries_ignored_fields_and_rule_text(self):
        p = _build(one_brain=True, cache_prefix=True)
        stable, _ = od.split_cached_prompt(p)
        assert '"ignored_email_nums": [int]' in stable
        assert '"ignored_source_email_nums": [int]' in stable
        assert 'THIS BRIEFING' in stable
        assert re.search(r'\b13\.', stable)
        assert re.search(r'\b14\.', stable)

    def test_body_lists_primary_emails_when_flagged(self):
        emails = [dict(EMAILS[0]), {
            'gmail_id': 'em-2', 'sender': 'x@example.org',
            'subject': 'Needs a decision', 'date': EMAILS[0]['date'],
            'body': 'Some body.', '_ledger_requires_decision': True,
        }]
        p = od.build_oneshot_prompt(
            PARENT, KIDS, emails, TODAY, remember_block='', extra_rules='',
            one_brain_override=True, cache_prefix_override=True)
        stable, body = od.split_cached_prompt(p)
        assert 'PRIMARY EMAILS needing your explicit decision (rule 13): [2]' in body
        assert '(rule 13): [2]' not in stable
        assert '[2]' not in stable

    def test_body_lists_published_source_emails_when_flagged(self):
        emails = [dict(EMAILS[0]), {
            'gmail_id': 'em-2', 'sender': 'x@example.org', 'subject': 'x',
            'date': EMAILS[0]['date'], 'body': 'y',
        }, {
            'gmail_id': 'em-3', 'sender': 'x@example.org',
            'subject': 'Published fact', 'date': EMAILS[0]['date'],
            'body': 'z', '_ledger_direct_source': True,
        }]
        p = od.build_oneshot_prompt(
            PARENT, KIDS, emails, TODAY, remember_block='', extra_rules='',
            one_brain_override=True, cache_prefix_override=True)
        stable, body = od.split_cached_prompt(p)
        assert ('PUBLISHED SOURCE FACT EMAILS to account for (rule 14): [3]'
                in body)
        assert '(rule 14): [3]' not in stable
        assert '[3]' not in stable

    def test_body_omits_lists_when_neither_flag_set(self):
        p = od.build_oneshot_prompt(
            PARENT, KIDS, EMAILS, TODAY, remember_block='', extra_rules='',
            one_brain_override=True, cache_prefix_override=True)
        _stable, body = od.split_cached_prompt(p)
        assert 'PRIMARY EMAILS' not in body
        assert 'PUBLISHED SOURCE FACT EMAILS' not in body


# --------------------------------------------------------------------------
# Sunday planning
# --------------------------------------------------------------------------

class TestSundayPlanning:

    def test_sunday_blocks_land_in_stable_not_body(self):
        try:
            from sunday_planning import writer_enabled_for
        except ImportError:
            pytest.skip('sunday_planning module unavailable')
        if not writer_enabled_for(PARENT['email'], SUNDAY_TODAY):
            pytest.skip('sunday_planning not reachable for this fixture')
        p = od.build_oneshot_prompt(
            PARENT, KIDS, EMAILS, SUNDAY_TODAY, remember_block='',
            extra_rules='', one_brain_override=True,
            cache_prefix_override=True)
        stable, body = od.split_cached_prompt(p)
        assert 'SUNDAY PLANNING' in stable
        assert 'ALREADY HANDLED' in stable
        assert 'SUNDAY PLANNING' not in body
        assert 'ALREADY HANDLED' not in body


# --------------------------------------------------------------------------
# _oneshot_create_kwargs: xAI vs Anthropic
# --------------------------------------------------------------------------

class TestCreateKwargs:

    def test_xai_gets_string_system_and_conv_id_header(self, monkeypatch):
        monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
        p = _build(cache_prefix=True)
        stable, body = od.split_cached_prompt(p)
        kw = od._oneshot_create_kwargs('grok-4.6', p)
        assert isinstance(kw['system'], str)
        assert kw['system'] == stable
        header = kw['extra_headers']['x-grok-conv-id']
        assert header.startswith('dn-writer-')
        assert header == od.prompt_cache_key(stable)
        assert kw['messages'] == [{'role': 'user', 'content': body}]

    def test_xai_key_stable_and_distinct(self, monkeypatch):
        # The stable rulebook carries no family content at all — two
        # different families on the same one_brain setting share the exact
        # same rulebook (that is the point of the cache prefix). The key
        # only changes when the rulebook itself changes, e.g. one_brain on
        # vs off.
        monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
        p1 = _build(one_brain=True, cache_prefix=True)
        p1b = _build(profile=OTHER_PARENT, kids=OTHER_KIDS, one_brain=True,
                     cache_prefix=True)
        p2 = _build(one_brain=False, cache_prefix=True)
        kw1 = od._oneshot_create_kwargs('grok-4.6', p1)
        kw1b = od._oneshot_create_kwargs('grok-4.6', p1b)
        kw2 = od._oneshot_create_kwargs('grok-4.6', p2)
        assert (kw1['extra_headers']['x-grok-conv-id']
                == kw1b['extra_headers']['x-grok-conv-id'])
        assert (kw1['extra_headers']['x-grok-conv-id']
                != kw2['extra_headers']['x-grok-conv-id'])

    def test_anthropic_gets_block_system_with_cache_control(self):
        p = _build(cache_prefix=True)
        stable, body = od.split_cached_prompt(p)
        kw = od._oneshot_create_kwargs('claude-sonnet-4-6', p)
        assert isinstance(kw['system'], list)
        assert len(kw['system']) == 1
        block = kw['system'][0]
        assert block['type'] == 'text'
        assert block['text'] == stable
        assert block['cache_control'] == {'type': 'ephemeral'}
        assert 'extra_headers' not in kw
        assert kw['messages'] == [{'role': 'user', 'content': body}]


# --------------------------------------------------------------------------
# split_cached_prompt edge cases
# --------------------------------------------------------------------------

class TestSplitCachedPrompt:

    def test_plain_string_returns_none_and_same_string(self):
        stable, dynamic = od.split_cached_prompt('just a plain prompt')
        assert stable is None
        assert dynamic == 'just a plain prompt'

    def test_two_markers_treated_as_plain(self):
        marked = f'a{od.PROMPT_SPLIT_MARKER}b{od.PROMPT_SPLIT_MARKER}c'
        stable, dynamic = od.split_cached_prompt(marked)
        assert stable is None
        assert dynamic == marked

    def test_marker_with_empty_half_is_plain(self):
        marked = f'{od.PROMPT_SPLIT_MARKER}body only'
        stable, dynamic = od.split_cached_prompt(marked)
        assert stable is None
        assert od.PROMPT_SPLIT_MARKER not in dynamic
        assert 'body only' in dynamic

    def test_marker_with_empty_body_half_is_plain(self):
        marked = f'stable only{od.PROMPT_SPLIT_MARKER}'
        stable, dynamic = od.split_cached_prompt(marked)
        assert stable is None
        assert od.PROMPT_SPLIT_MARKER not in dynamic
        assert 'stable only' in dynamic


# --------------------------------------------------------------------------
# Flag narrowing
# --------------------------------------------------------------------------

class TestNarrowing:

    def test_off_by_default(self):
        assert od.prompt_cache_prefix_enabled_for('a@b.com') is False

    def test_narrows_to_named_email(self, monkeypatch):
        monkeypatch.setenv('WRITER_PROMPT_CACHE_PREFIX', '1')
        monkeypatch.setenv('WRITER_PROMPT_CACHE_PREFIX_ACCOUNTS', 'a@b.com')
        assert od.prompt_cache_prefix_enabled_for('a@b.com') is True
        assert od.prompt_cache_prefix_enabled_for('c@d.com') is False

    def test_flag_off_ignores_accounts_list(self, monkeypatch):
        monkeypatch.setenv('WRITER_PROMPT_CACHE_PREFIX_ACCOUNTS', 'a@b.com')
        assert od.prompt_cache_prefix_enabled_for('a@b.com') is False

    def test_unset_accounts_means_everyone_when_flag_on(self, monkeypatch):
        monkeypatch.setenv('WRITER_PROMPT_CACHE_PREFIX', '1')
        assert od.prompt_cache_prefix_enabled_for('anyone@x.com') is True


# --------------------------------------------------------------------------
# Nudge retry keeps the system prefix
# --------------------------------------------------------------------------

class _FakeResp:
    def __init__(self, text):
        self.content = [types.SimpleNamespace(type='text', text=text)]
        self.usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)


class _FakeClient:
    def __init__(self, texts):
        self._texts = list(texts)
        self.calls = []
        outer = self

        class _Messages:
            def create(self, **kw):
                outer.calls.append(kw)
                return _FakeResp(outer._texts.pop(0))

        self.messages = _Messages()


class TestNudgeKeepsSystemPrefix:

    def test_nudge_retry_keeps_system_and_body_first(self):
        p = _build(cache_prefix=True)
        stable, body = od.split_cached_prompt(p)
        good_json = '{"events": [], "action_items": [], "summary": "x"}'
        client = _FakeClient([good_json])
        resp = _FakeResp("I'm not going to do that.")
        data, _used = od._extract_json_or_nudge(
            client, 'claude-sonnet-4-6', p, resp, user_id='u1',
            caller='test.cache')
        assert data['summary'] == 'x'
        assert len(client.calls) == 1
        kw = client.calls[0]
        assert 'system' in kw
        assert kw['system'][0]['text'] == stable
        assert len(kw['messages']) == 3
        assert kw['messages'][0] == {'role': 'user', 'content': body}


# --------------------------------------------------------------------------
# cached_input_tokens / _log_prompt_cache
# --------------------------------------------------------------------------

class TestCachedInputTokens:

    def test_reads_cache_read_input_tokens(self):
        resp = types.SimpleNamespace(
            usage=types.SimpleNamespace(cache_read_input_tokens=42))
        assert od.cached_input_tokens(resp) == 42

    def test_none_when_absent(self):
        resp = types.SimpleNamespace(usage=types.SimpleNamespace())
        assert od.cached_input_tokens(resp) is None

    def test_none_when_usage_missing(self):
        resp = types.SimpleNamespace()
        assert od.cached_input_tokens(resp) is None

    def test_none_when_value_is_none(self):
        resp = types.SimpleNamespace(
            usage=types.SimpleNamespace(cache_read_input_tokens=None))
        assert od.cached_input_tokens(resp) is None

    def test_dict_usage(self):
        resp = types.SimpleNamespace(usage={'cache_read_input_tokens': 7})
        assert od.cached_input_tokens(resp) == 7


class TestLogPromptCache:

    def test_prints_when_flag_on(self, monkeypatch, capsys):
        monkeypatch.setenv('WRITER_PROMPT_CACHE_PREFIX', '1')
        resp = types.SimpleNamespace(
            usage=types.SimpleNamespace(
                cache_read_input_tokens=0, input_tokens=500))
        od._log_prompt_cache(resp, 'test.caller')
        out = capsys.readouterr().out
        assert '[oneshot] prompt-cache' in out
        assert 'caller=test.caller' in out
        assert 'cached=0' in out

    def test_silent_when_flag_off_and_no_hit(self, capsys):
        resp = types.SimpleNamespace(
            usage=types.SimpleNamespace(
                cache_read_input_tokens=0, input_tokens=500))
        od._log_prompt_cache(resp, 'test.caller')
        out = capsys.readouterr().out
        assert out == ''

    def test_prints_when_flag_off_but_hit(self, capsys):
        resp = types.SimpleNamespace(
            usage=types.SimpleNamespace(
                cache_read_input_tokens=300, input_tokens=200))
        od._log_prompt_cache(resp, 'test.caller')
        out = capsys.readouterr().out
        assert 'cached=300' in out


# --------------------------------------------------------------------------
# prompt_cache_bench module
# --------------------------------------------------------------------------

import prompt_cache_bench as pcb
import benchmark_quality as bq


class TestPromptCacheBench:

    def test_fixture_dates_are_explicit_and_coherent_with_its_as_of_day(self):
        as_of = date.fromisoformat(pcb.TODAY_ISO_DEFAULT)
        assert pcb.FIXTURE_VERSION == '2025-09-09-explicit-dates-v2'
        assert all(parsedate_to_datetime(email['date']).date() < as_of
                   for email in pcb._BENCH_EMAILS)
        for facts in pcb._EXPECTED_FACTS.values():
            for fact in facts:
                if fact['date']:
                    assert date.fromisoformat(fact['date']) >= as_of
        assert 'Friday, September 12' in pcb._BENCH_EMAILS[3]['body']
        assert 'Monday, September 22' in pcb._BENCH_EMAILS[3]['body']
        assert 'Monday, September 15' in pcb._BENCH_EMAILS[6]['body']

    def test_build_layouts_split_stable_matches_and_has_no_kid_names(self):
        layouts = pcb.build_layouts()
        assert layouts['split_stable_matches'] is True
        stable, _ = od.split_cached_prompt(layouts['prompts']['split']['A'])
        assert stable is not None
        assert 'Avery' not in stable
        assert 'Rowan' not in stable

    def test_dry_run_makes_no_network_call(self, monkeypatch):
        def _boom(model):
            raise AssertionError('dry run must not build a client')
        monkeypatch.setattr(od, '_oneshot_client', _boom)
        report = pcb.run(execute=False, runs=1)
        assert report['executed'] is False
        assert report['planned_calls'] == 4

    def test_execute_with_fake_client_shows_cache_reuse(self, monkeypatch):
        good_json = ('{"events": [{"title": "Curriculum Night"}], '
                     '"action_items": [], "summary": "x"}')

        class _Resp:
            def __init__(self, cached):
                self.model = 'grok-4.6-native'
                self.input_includes_cache = True
                self.stop_reason = 'end_turn'
                self.content = [types.SimpleNamespace(
                    type='text', text=good_json)]
                self.usage = types.SimpleNamespace(
                    input_tokens=1500, output_tokens=50,
                    cache_read_input_tokens=cached)

        class _FakeMessages:
            def create(self, **kw):
                cached = 3000 if 'system' in kw else 0
                return _Resp(cached)

        class _FakeClient:
            def __init__(self):
                self.messages = _FakeMessages()

        monkeypatch.setattr(od, '_oneshot_client', lambda model: _FakeClient())
        monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)

        report = pcb.run(execute=True, runs=1)
        # A cache hit cannot turn an unbound, incomplete model response into
        # a passing cost claim.
        assert report['cache']['all_runs_reuse'] is True
        assert report['letters']['quality_verdict'] == 'incomplete or invalid rows'
        assert report['verdict'] == 'not demonstrated'
        assert report['models_observed'] == ['grok-4.6-native']
        assert all(call['input_includes_cache'] is True
                   for call in report['calls'])
        assert all(call['attempt_count'] == 1 for call in report['calls'])

    def test_temperature_retry_marks_call_cost_unknown(self, monkeypatch):
        good_json = '{"events": [], "action_items": []}'

        class _Resp:
            model = 'claude-sonnet-4-6'
            stop_reason = 'end_turn'
            usage = types.SimpleNamespace(input_tokens=100, output_tokens=10,
                                          cache_read_input_tokens=0)
            content = [types.SimpleNamespace(type='text', text=good_json)]

        class _Messages:
            def __init__(self):
                self.calls = 0
            def create(self, **kw):
                self.calls += 1
                if self.calls % 2:
                    raise TypeError('temperature is not accepted')
                return _Resp()

        class _Client:
            def __init__(self):
                self.messages = _Messages()

        monkeypatch.setattr(od, '_oneshot_client', lambda model: _Client())
        monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
        report = pcb.run(execute=True, runs=1)

        assert all(call['attempt_count'] == 2 for call in report['calls'])
        assert all(call['cost_usd'] is None for call in report['calls'])
        assert report['cost']['lower_total_cost'] is False

    def test_only_completed_stop_reasons_qualify(self):
        assert pcb._completed_stop_reason('end_turn') is True
        assert pcb._completed_stop_reason('completed') is True
        assert pcb._completed_stop_reason('max_tokens') is False
        assert pcb._completed_stop_reason(None) is False


class TestBenchmarkQuality:

    def test_normalizes_one_brain_rows_with_source_date_time_and_child(self):
        emails = [{
            'gmail_id': 'source-1',
            'subject': 'Avery soccer practice',
            'date': 'Mon, 08 Sep 2025 09:12:00 -0400',
            'body': 'Avery has soccer practice on September 18 at 5:00pm.',
        }]
        data = {
            'events': [{
                'title': ' Avery: Soccer Practice ',
                'date': '2025-09-18', 'time': '5:00 pm', 'child': 'Avery',
                'source_subject': 'Avery soccer practice',
                'source_email_num': 1,
            }],
            'action_items': [],
        }

        rows, invalid = bq.normalize_one_brain_rows(
            data, emails, [{'name': 'Avery'}])

        assert invalid == []
        assert rows == [{
            'kind': 'event', 'source_email_id': 'source-1',
            'title': 'avery soccer practice', 'date': '2025-09-18',
            'time': '17:00', 'child': 'Avery', 'detail': '',
        }]

    def test_rejects_row_without_proven_source_identity(self):
        rows, invalid = bq.normalize_one_brain_rows(
            {'events': [{'title': 'Soccer practice', 'date': '2025-09-18',
                         'time': '17:00', 'child': 'Avery'}]},
            [], [{'name': 'Avery'}])

        assert rows == []
        assert invalid[0]['reason'] == 'missing source identity'

    def test_rejects_raw_row_the_production_normalizer_would_drop(self):
        rows, invalid = bq.normalize_one_brain_rows(
            {'events': [{'title': '', 'date': '2025-09-18', 'child': 'Avery'}],
             'action_items': 'not a list'}, [], [{'name': 'Avery'}])

        assert rows == []
        assert {item['reason'] for item in invalid} == {
            'missing title', 'unsupported row list'}

    def test_rejects_malformed_normalized_date_instead_of_slicing_it(self):
        rows, invalid = bq.normalize_one_brain_rows(
            {'events': [{'title': 'Soccer practice', 'date': 'not-a-date',
                         'child': 'Avery', 'source_subject': 'Soccer practice',
                         'source_email_num': 1}]},
            [{'gmail_id': 'source-1', 'subject': 'Soccer practice', 'body': ''}],
            [{'name': 'Avery'}])

        assert rows == []
        assert invalid[0]['reason'] == 'missing or malformed event date'

    def test_normalizes_and_binds_grouped_writer_rows(self):
        from oneshot_source_binding import build_registry
        emails = [{'gmail_id': 'source-1', 'subject': 'Soccer practice moved',
                   'body': 'Avery soccer practice is Wednesday September 18 at 5:00 pm.'}]
        ref = build_registry(emails, 'bench@example.com').entries[0].source_ref
        data = {'source_groups': [{'source_ref': ref, 'events': [{
            'title': 'Avery soccer practice', 'date': '2025-09-18',
            'time': '5:00 pm', 'child': 'Avery', 'description': 'Bring cleats.',
            'source_evidence': {'identity': 'Avery soccer practice',
                                'date': 'Wednesday September 18',
                                'time': '5:00 pm'},
        }], 'action_items': []}]}

        rows, invalid = bq.normalize_one_brain_rows(
            data, emails, [{'name': 'Avery'}], scope='bench@example.com')

        assert invalid == []
        assert rows[0]['source_email_id'] == 'source-1'
        assert rows[0]['detail'] == 'bring cleats'

    def test_rejects_blank_child_inside_group_before_normalization(self):
        from oneshot_source_binding import build_registry
        emails = [{'gmail_id': 'source-1', 'subject': 'Soccer practice moved',
                   'body': 'Avery soccer practice is Wednesday September 18 at 5:00 pm.'}]
        ref = build_registry(emails, 'bench@example.com').entries[0].source_ref
        data = {'source_groups': [{'source_ref': ref, 'events': [{
            'title': 'Soccer practice', 'date': '2025-09-18',
            'time': '5:00 pm', 'child': '',
            'source_evidence': {'identity': 'Avery soccer practice',
                                'date': 'Wednesday September 18',
                                'time': '5:00 pm'},
        }], 'action_items': []}]}

        rows, invalid = bq.normalize_one_brain_rows(
            data, emails, [{'name': 'Avery'}], scope='bench@example.com')

        assert rows == []
        assert invalid[0]['reason'] == 'missing child'

    def test_compare_counts_duplicate_rows_and_reports_missing_fact(self):
        expected = [
            {'kind': 'event', 'source_email_id': 'source-1',
             'title': 'soccer practice', 'date': '2025-09-18',
             'time': '17:00', 'child': 'Avery'},
            {'kind': 'event', 'source_email_id': 'source-1',
             'title': 'soccer practice', 'date': '2025-09-18',
             'time': '17:00', 'child': 'Avery'},
        ]
        comparison = bq.compare_semantic_rows(expected, expected[:1])

        assert comparison['matches'] is False
        assert comparison['missing'] == [expected[0]]
        assert comparison['unexpected'] == []

    def test_expected_fact_requires_source_date_child_and_meaningful_title_words(self):
        expected = [{
            'kind': 'event', 'source_email_id': 'source-1',
            'date': '2025-09-18', 'time': '17:00', 'child': 'Avery',
            'title_terms': ['soccer', 'practice'],
        }]
        actual = [{
            'kind': 'event', 'source_email_id': 'source-1',
            'title': 'Avery soccer practice', 'date': '2025-09-18',
            'time': '17:00', 'child': 'Avery',
        }]

        assert bq.compare_expected_facts(expected, actual)['matches'] is True
        wrong_child = [dict(actual[0], child='Rowan')]
        assert bq.compare_expected_facts(expected, wrong_child)['missing'] == expected
        extra = actual + [dict(actual[0], title='hallucinated extra')]
        comparison = bq.compare_expected_facts(expected, extra)
        assert comparison['unexpected']
        assert comparison['needs_review'] is True

    def test_unknown_alias_is_limited_to_the_explicit_schoolwide_fact(self):
        row = {'kind': 'event', 'source_email_id': 'source-1',
               'title': 'book fair', 'detail': '', 'date': '2025-09-18',
               'time': '', 'child': 'Unknown'}
        schoolwide = {'kind': 'event', 'source_email_id': 'source-1',
                      'date': '2025-09-18', 'time': '', 'child': 'Family',
                      'child_any_of': ['Family', 'Unknown'], 'terms': ['book']}
        named_child = {'kind': 'event', 'source_email_id': 'source-1',
                       'date': '2025-09-18', 'time': '', 'child': 'Avery',
                       'terms': ['book']}
        assert bq.compare_expected_facts([schoolwide], [row])['matches'] is True
        assert bq.compare_expected_facts([named_child], [row])['missing'] == [named_child]

    def test_schoolwide_event_and_pickup_action_can_satisfy_separate_facts(self):
        facts = [
            {'kind': 'event', 'source_email_id': 'source-1',
             'date': '2025-09-18', 'time': '12:15', 'child': 'Family',
             'child_any_of': ['Family', 'Unknown'],
             'row_group': 'early_pickup',
             'terms': ['early', 'dismissal', 'aftercare']},
            {'kind': 'action', 'source_email_id': 'source-1',
             'date': '2025-09-18', 'time': '', 'child': 'Family',
             'child_any_of': ['Family', 'Unknown'],
             'row_group': 'early_pickup',
             'terms': ['arrange', 'pickup'],
             'alternatives': [{'kind': 'event', 'time': '12:15',
                               'terms': ['pickup']}]},
        ]
        rows = [
            {'kind': 'event', 'source_email_id': 'source-1',
             'title': 'early dismissal', 'detail': 'aftercare unavailable',
             'date': '2025-09-18', 'time': '12:15', 'child': 'Unknown'},
            {'kind': 'action', 'source_email_id': 'source-1',
             'title': 'arrange pickup', 'detail': '',
             'date': '2025-09-18', 'time': '', 'child': 'Unknown'},
        ]
        assert bq.compare_expected_facts(facts, rows)['matches'] is True
        combined = [dict(rows[0], detail='aftercare unavailable; arrange pickup')]
        assert bq.compare_expected_facts(facts, combined)['matches'] is True
        missing_pickup = [dict(rows[0], detail='aftercare unavailable')]
        assert len(bq.compare_expected_facts(facts, missing_pickup)['missing']) == 1

    def test_term_groups_accept_equivalent_clock_and_cancellation_words(self):
        fact = {'kind': 'event', 'source_email_id': 'source-1',
                'date': '2025-09-18', 'time': '', 'child': 'Avery',
                'terms': ['practice'],
                'term_groups': [['6:00', '6pm'],
                                ['practice canceled', 'practice cancelled']]}
        equivalent = {'kind': 'event', 'source_email_id': 'source-1',
                      'title': 'practice cancelled', 'detail': 'meet at 6pm',
                      'date': '2025-09-18', 'time': '', 'child': 'Avery'}
        wrong_time = dict(equivalent, detail='meet after school')
        missing_cancel = dict(equivalent, title='practice update')
        assert bq.compare_expected_facts([fact], [equivalent])['matches'] is True
        assert bq.compare_expected_facts([fact], [wrong_time])['missing'] == [fact]
        assert bq.compare_expected_facts([fact], [missing_cancel])['missing'] == [fact]

    def test_optional_cancellation_is_narrow_and_consumed_once(self):
        fact = {'kind': 'event', 'source_email_id': 'source-1',
                'date': '2025-09-09', 'time': '', 'child': 'Avery',
                'optional': True, 'terms': ['practice', 'field', 'mowing'],
                'term_groups': [['practice canceled', 'practice cancelled']]}
        row = {'kind': 'event', 'source_email_id': 'source-1',
               'title': 'practice canceled', 'detail': 'field closed for mowing',
               'date': '2025-09-09', 'time': '', 'child': 'Avery'}
        assert bq.compare_expected_facts([fact], [])['matches'] is True
        assert bq.compare_expected_facts([fact], [row])['matches'] is True
        wrong_date = [dict(row, date='2025-09-10')]
        wrong_child = [dict(row, child='Rowan')]
        duplicate = [row, dict(row)]
        assert bq.compare_expected_facts([fact], wrong_date)['needs_review'] is True
        assert bq.compare_expected_facts([fact], wrong_child)['needs_review'] is True
        assert bq.compare_expected_facts([fact], duplicate)['needs_review'] is True


# --------------------------------------------------------------------------
# Flag registry
# --------------------------------------------------------------------------

class TestFlagRegistry:

    def test_both_names_registered(self):
        src = Path(__file__).resolve().parent.parent.joinpath(
            'web_server.py').read_text(errors='ignore')
        m = re.search(r'_KNOWN_FLAGS = \((.*?)\n\)\n', src, re.S)
        assert m, '_KNOWN_FLAGS not found in web_server.py'
        block = m.group(1)
        assert "'WRITER_PROMPT_CACHE_PREFIX'" in block
        assert "'WRITER_PROMPT_CACHE_PREFIX_ACCOUNTS'" in block
