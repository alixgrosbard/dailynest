"""The pre-auth paste demo at /try.

Nothing here calls the real model. Every test that needs a parse result
injects it by monkeypatching paste_demo.parse_pasted_text, the same way
the SMS tests inject theirs — and one test pins that by making the real
parser factory explode if anything reaches for it.
"""

import json

import pytest

import paste_demo


@pytest.fixture(autouse=True)
def _clean_limits():
    paste_demo.reset_rate_limits()
    yield
    paste_demo.reset_rate_limits()


@pytest.fixture(autouse=True)
def _no_real_model(monkeypatch):
    """A real Anthropic call from the test suite is a bug, not a flake."""
    def _explode():
        raise AssertionError('paste demo tried to build a real parser')
    monkeypatch.setattr(paste_demo, '_build_parser', _explode)


def _parsed(events=(), actions=(), changes=(), brings=()):
    return {'events': list(events), 'action_items': list(actions),
            'schedule_changes': list(changes), 'items_to_bring': list(brings)}


def _inject(monkeypatch, parsed):
    monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                        lambda text, parser_factory=None: parsed)


REAL_EMAIL = (
    "Maple Grove Elementary\n"
    "Field trip to the aquarium on Friday, September 18. Permission slips "
    "are due back to the office by Wednesday, September 16. Please pack a "
    "bag lunch for Ella.\n")


# ------------------------------------------------------------- the gate

class TestFlagGate:
    def test_404_when_flag_unset(self, client, monkeypatch):
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        assert client.get('/try').status_code == 404

    def test_404_when_flag_off(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '0')
        assert client.get('/try').status_code == 404

    def test_200_when_flag_on(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        assert client.get('/try').status_code == 200

    def test_truthy_spellings_all_enable(self, client, monkeypatch):
        for v in ('1', 'true', 'yes', 'on', 'TRUE'):
            monkeypatch.setenv('PASTE_DEMO_ENABLED', v)
            assert client.get('/try').status_code == 200, v

    def test_preview_param_opens_page_while_flag_off(self, client, monkeypatch):
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        resp = client.get('/try?preview=1')
        assert resp.status_code == 200

    def test_parse_endpoint_404s_when_flag_off_and_no_preview(self, client,
                                                              monkeypatch):
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        resp = client.post('/try/parse', json={'text': REAL_EMAIL})
        assert resp.status_code == 404

    def test_parse_endpoint_open_to_preview_while_flag_off(self, client,
                                                           monkeypatch):
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        _inject(monkeypatch, _parsed())
        resp = client.post('/try/parse?preview=1', json={'text': REAL_EMAIL})
        assert resp.status_code == 200

    def test_preview_page_points_its_post_at_the_preview_endpoint(
            self, client, monkeypatch):
        # Without this the founder's page renders and her parse 404s.
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        body = client.get('/try?preview=1').get_data(as_text=True)
        assert '/try/parse?preview=1' in body

    def test_fleet_on_page_posts_to_the_clean_url(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert '"/try/parse"' in body


class TestPageContent:
    def test_headline_and_ctas_render(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert 'Paste a school email.' in body
        assert 'Connect Gmail' in body
        assert 'Paste another' in body

    def test_says_we_do_not_save_it(self, client, monkeypatch):
        # We persist nothing, and the page has to say so.
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert "don't save it" in body

    def test_not_indexable(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert 'noindex' in body


# ----------------------------------------------------------- cost control

class TestInputCap:
    def test_oversized_input_rejected(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        huge = 'a' * (paste_demo.MAX_INPUT_CHARS + 1)
        resp = client.post('/try/parse', json={'text': huge})
        assert resp.status_code == 413
        assert 'longer than we can read' in resp.get_json()['message']

    def test_oversized_input_never_reaches_the_parser(self, client,
                                                      monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        calls = []
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: calls.append(text) or _parsed())
        client.post('/try/parse',
                    json={'text': 'a' * (paste_demo.MAX_INPUT_CHARS + 1)})
        assert calls == []

    def test_oversized_input_does_not_burn_a_rate_limit_slot(self, client,
                                                             monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        for _ in range(paste_demo.IP_PARSES_PER_HOUR + 3):
            client.post('/try/parse',
                        json={'text': 'a' * (paste_demo.MAX_INPUT_CHARS + 1)})
        # A free rejection must leave her full allowance intact.
        resp = client.post('/try/parse', json={'text': REAL_EMAIL})
        assert resp.status_code == 200

    def test_too_short_input_rejected(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        resp = client.post('/try/parse', json={'text': 'hi'})
        assert resp.status_code == 413
        assert 'Paste a bit more' in resp.get_json()['message']


class TestRateLimit:
    def test_per_ip_limit_trips(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        for i in range(paste_demo.IP_PARSES_PER_HOUR):
            r = client.post('/try/parse', json={'text': REAL_EMAIL})
            assert r.status_code == 200, f'refused on allowed try {i + 1}'
        r = client.post('/try/parse', json={'text': REAL_EMAIL})
        assert r.status_code == 429
        assert r.get_json()['reason'] == 'rate_limit_ip'
        assert 'an hour' in r.get_json()['message']

    def test_limit_is_per_ip_not_global(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        for _ in range(paste_demo.IP_PARSES_PER_HOUR):
            client.post('/try/parse', json={'text': REAL_EMAIL},
                        headers={'X-Forwarded-For': '1.1.1.1'})
        blocked = client.post('/try/parse', json={'text': REAL_EMAIL},
                              headers={'X-Forwarded-For': '1.1.1.1'})
        other = client.post('/try/parse', json={'text': REAL_EMAIL},
                            headers={'X-Forwarded-For': '2.2.2.2'})
        assert blocked.status_code == 429
        assert other.status_code == 200

    def test_a_refused_parse_costs_no_tokens(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        calls = []
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: calls.append(text) or _parsed())
        for _ in range(paste_demo.IP_PARSES_PER_HOUR + 4):
            client.post('/try/parse', json={'text': REAL_EMAIL})
        assert len(calls) == paste_demo.IP_PARSES_PER_HOUR

    def test_global_backstop_trips(self, monkeypatch):
        monkeypatch.setattr(paste_demo, 'GLOBAL_PARSES_PER_HOUR', 3)
        monkeypatch.setattr(paste_demo, 'IP_PARSES_PER_HOUR', 100)
        for i in range(3):
            ok, _ = paste_demo.reserve_parse(f'10.0.0.{i}')
            assert ok
        ok, why = paste_demo.reserve_parse('10.0.0.99')
        assert not ok and why == 'global'

    def test_window_rolls_off(self, monkeypatch):
        now = 1_000_000.0
        for _ in range(paste_demo.IP_PARSES_PER_HOUR):
            assert paste_demo.reserve_parse('9.9.9.9', now=now)[0]
        assert not paste_demo.reserve_parse('9.9.9.9', now=now)[0]
        later = now + paste_demo.RATE_WINDOW_SECONDS + 1
        assert paste_demo.reserve_parse('9.9.9.9', now=later)[0]

    def test_missing_client_ip_shares_one_bucket(self):
        # Fail closed: an unreadable address must not be an unlimited one.
        for _ in range(paste_demo.IP_PARSES_PER_HOUR):
            assert paste_demo.reserve_parse('')[0]
        assert not paste_demo.reserve_parse('')[0]


# ----------------------------------------------------------- the results

class TestQualityFloor:
    def test_empty_parse_shows_the_floor_message_not_a_thin_result(
            self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        data = client.post('/try/parse', json={'text': REAL_EMAIL}).get_json()
        assert data['ok'] is True
        assert data['floor'] is True
        assert data['rows'] == []
        assert "nothing dated in this one" in data['message']

    def test_undated_items_alone_hit_the_floor(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(
            events=[{'title': 'Book fair', 'date': '', 'child': 'Ella'}],
            actions=[{'task': 'Sign the form', 'deadline': ''}]))
        data = client.post('/try/parse', json={'text': REAL_EMAIL}).get_json()
        assert data['floor'] is True
        assert data['rows'] == []

    def test_failed_parse_is_a_floor_not_an_error(self, monkeypatch):
        # An Anthropic outage shows "try a different email", never a 500.
        monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                            lambda text, parser_factory=None: {})
        out = paste_demo.run_demo(REAL_EMAIL)
        assert out['ok'] is True and out['floor'] is True

    def test_past_dated_items_do_not_count_as_a_result(self):
        parsed = _parsed(events=[{'title': 'Spring concert',
                                  'date': '2020-04-01', 'child': 'Ella'}])
        assert paste_demo.build_rows(parsed, today_iso='2026-09-01') == []


class TestRows:
    def test_real_parse_becomes_digest_rows(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(
            events=[{'title': 'Aquarium field trip', 'date': '2026-09-18',
                     'child': 'Ella'}],
            actions=[{'task': 'Return the permission slip',
                      'deadline': '2026-09-16', 'child': 'Ella'}]))
        # Pin "today" so the fixture dates stay in the future forever.
        _real = paste_demo.build_rows
        monkeypatch.setattr(paste_demo, 'build_rows',
                            lambda p, today_iso=None: _real(
                                p, today_iso='2026-09-01'))
        data = client.post('/try/parse', json={'text': REAL_EMAIL}).get_json()
        assert data['floor'] is False
        assert [r['title'] for r in data['rows']] == [
            'Return the permission slip', 'Aquarium field trip']

    def test_rows_sort_by_date(self):
        parsed = _parsed(events=[
            {'title': 'Later thing', 'date': '2026-09-20', 'child': 'Ella'},
            {'title': 'Sooner thing', 'date': '2026-09-11', 'child': 'Ella'}])
        rows = paste_demo.build_rows(parsed, today_iso='2026-09-01')
        assert [r['title'] for r in rows] == ['Sooner thing', 'Later thing']

    def test_today_and_tomorrow_get_word_labels(self):
        parsed = _parsed(events=[
            {'title': 'Today thing', 'date': '2026-09-01'},
            {'title': 'Tomorrow thing', 'date': '2026-09-02'},
            {'title': 'Later thing', 'date': '2026-09-18'}])
        rows = paste_demo.build_rows(parsed, today_iso='2026-09-01')
        assert [r['date_label'] for r in rows] == [
            'Today', 'Tomorrow', 'Fri, Sep 18']

    def test_unattributed_item_reads_as_family(self):
        parsed = _parsed(events=[{'title': 'Picture day',
                                  'date': '2026-09-18'}])
        assert paste_demo.build_rows(parsed, today_iso='2026-09-01')[0][
            'kid'] == 'Family'

    def test_named_kid_keeps_a_distinct_pill_color(self):
        parsed = _parsed(events=[
            {'title': 'Field trip', 'date': '2026-09-18', 'child': 'Ella'},
            {'title': 'Picture day', 'date': '2026-09-19'}])
        rows = paste_demo.build_rows(parsed, today_iso='2026-09-01')
        assert rows[0]['colors'] != rows[1]['colors']

    def test_all_four_item_kinds_render(self):
        parsed = _parsed(
            events=[{'title': 'Field trip', 'date': '2026-09-18'}],
            actions=[{'task': 'Sign the slip', 'deadline': '2026-09-18'}],
            changes=[{'change': 'Early dismissal', 'date': '2026-09-18'}],
            brings=[{'item': 'Bag lunch', 'date_needed': '2026-09-18'}])
        kinds = {r['kind'] for r in
                 paste_demo.build_rows(parsed, today_iso='2026-09-01')}
        assert kinds == {'event', 'action', 'change', 'bring'}

    def test_row_count_is_capped(self):
        parsed = _parsed(events=[
            {'title': f'Thing {i}', 'date': '2026-09-18'} for i in range(40)])
        rows = paste_demo.build_rows(parsed, today_iso='2026-09-01')
        assert len(rows) == paste_demo.MAX_ROWS


class TestSourceLabel:
    def test_first_line_becomes_the_label(self):
        assert paste_demo.source_label(REAL_EMAIL) == 'Maple Grove Elementary'

    def test_subject_prefix_stripped(self):
        assert paste_demo.source_label(
            'Subject: Spirit Week\nDetails below') == 'Spirit Week'

    def test_prose_first_line_gets_no_label(self):
        # Better no label than a wrong one.
        assert paste_demo.source_label(
            'Hi everyone, just a quick note about next week and the '
            'upcoming trip to the aquarium.') == ''

    def test_email_address_first_line_gets_no_label(self):
        assert paste_demo.source_label('office@maplegrove.org\nHello') == ''


class TestNoPersistence:
    def test_pasted_text_is_never_written_anywhere(self, client, monkeypatch):
        # The honesty claim on the page ("we don't save it") is only true
        # if the response carries nothing that implies storage and the
        # module holds no reference after the call.
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(
            events=[{'title': 'Field trip', 'date': '2099-09-18'}]))
        secret = 'PASTED-SECRET-STRING'
        client.post('/try/parse', json={'text': REAL_EMAIL + secret})
        blob = json.dumps({k: str(v) for k, v in vars(paste_demo).items()
                           if not k.startswith('__')})
        assert secret not in blob


class TestUsageTagging:
    def test_parser_gets_the_demo_caller_tag(self, monkeypatch):
        # Spend has to be sliceable apart from real customer parses.
        class _FakeParser:
            def _parse_user_submitted_batch(self, emails):
                return _parsed()
        made = _FakeParser()
        monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                            paste_demo.parse_pasted_text)
        paste_demo.parse_pasted_text(REAL_EMAIL,
                                     parser_factory=lambda: made)
        assert paste_demo.USAGE_CALLER == 'paste_demo'

    def test_claude_parser_honors_the_override(self):
        # The one-line seam in claude_parser: _usage_caller wins when set,
        # and the SMS/save@ path (unset) keeps its own tag.
        import inspect
        import claude_parser
        src = inspect.getsource(claude_parser.ClaudeParser
                                ._parse_user_submitted_batch)
        assert "_usage_caller" in src
        assert "'parser_user_submitted'" in src
