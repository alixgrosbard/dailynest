"""The pre-auth paste demo at /try.

Nothing here calls the real model. Every test that needs a parse result
injects it by monkeypatching paste_demo.parse_pasted_text, the same way
the SMS tests inject theirs — and one test pins that by making the real
parser factory explode if anything reaches for it.
"""

import json
import time

import pytest

import paste_demo

# Captured at import, BEFORE the autouse fixture below replaces it, so the
# usage-tag tests can exercise the real factory. Without this nothing in
# the suite ever touches _build_parser.
_REAL_BUILD_PARSER = paste_demo._build_parser


@pytest.fixture(autouse=True)
def _clean_limits():
    paste_demo.reset_rate_limits()
    paste_demo.reset_jobs()
    yield
    paste_demo.reset_rate_limits()
    paste_demo.reset_jobs()


@pytest.fixture(autouse=True)
def _no_real_model(monkeypatch):
    """A real Anthropic call from the test suite is a bug, not a flake."""
    def _explode():
        raise AssertionError('paste demo tried to build a real parser')
    monkeypatch.setattr(paste_demo, '_build_parser', _explode)


@pytest.fixture(autouse=True)
def _live_paste_on(monkeypatch):
    """This whole file is about the LIVE paste path, which now sits behind
    its own second flag (samples became the default experience on
    2026-07-31). tests/test_paste_demo_samples.py owns the flag-off case:
    no affordance, and both JSON endpoints 404."""
    monkeypatch.setenv('PASTE_DEMO_LIVE_ENABLED', '1')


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


def _collect(client, post_resp, timeout=5.0):
    """Poll a 202 through to its answer.

    The parse runs on a background thread now, so the POST only hands back
    a token. Tests that care about the RESULT go through this; tests that
    care about the refusal read the POST response directly.
    """
    body = post_resp.get_json() or {}
    url = body.get('poll_url')
    if not url:
        return body
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(url).get_json() or {}
        if data.get('status') != 'pending':
            return data
        time.sleep(0.01)
    raise AssertionError('parse job never finished')


def _run(client, text=REAL_EMAIL, url='/try/parse', **kw):
    """POST a paste and return (post_response, final_json)."""
    resp = client.post(url, json={'text': text}, **kw)
    if resp.status_code != 202:
        return resp, (resp.get_json() or {})
    return resp, _collect(client, resp)


def _pin_today(monkeypatch, today='2026-09-01'):
    """Freeze build_rows' notion of today so fixture dates stay future."""
    _real = paste_demo.build_rows
    monkeypatch.setattr(paste_demo, 'build_rows',
                        lambda p, today_iso=None: _real(p, today_iso=today))


def _drain(timeout=5.0):
    """Wait for every background parse to finish."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if paste_demo.inflight_count() == 0:
            return
        time.sleep(0.01)
    raise AssertionError('background parses never drained')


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
        assert resp.status_code == 202

    def test_result_endpoint_404s_when_flag_off_and_no_preview(
            self, client, monkeypatch):
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        assert client.get('/try/result/anything').status_code == 404

    def test_preview_poll_url_carries_the_preview_param(self, client,
                                                        monkeypatch):
        # The founder's session has to survive the POST -> poll hop too.
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        _inject(monkeypatch, _parsed())
        resp = client.post('/try/parse?preview=1', json={'text': REAL_EMAIL})
        assert resp.get_json()['poll_url'].endswith('?preview=1')
        assert _collect(client, resp)['floor'] is True

    def test_fleet_on_poll_url_is_clean(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        resp = client.post('/try/parse', json={'text': REAL_EMAIL})
        assert '?' not in resp.get_json()['poll_url']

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

    def test_oversized_input_does_not_burn_a_rate_limit_slot(
            self, client, monkeypatch, no_concurrency_cap):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        for _ in range(paste_demo.IP_PARSES_PER_HOUR + 3):
            client.post('/try/parse',
                        json={'text': 'a' * (paste_demo.MAX_INPUT_CHARS + 1)})
        # A free rejection must leave her full allowance intact.
        resp = client.post('/try/parse', json={'text': REAL_EMAIL})
        assert resp.status_code == 202

    def test_too_short_input_rejected(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        resp = client.post('/try/parse', json={'text': 'hi'})
        assert resp.status_code == 413
        assert 'Paste a bit more' in resp.get_json()['message']


@pytest.fixture
def no_concurrency_cap(monkeypatch):
    """Take MAX_INFLIGHT out of play.

    Two independent limits guard this endpoint and a test that loops fast
    can trip the wrong one: with the real MAX_INFLIGHT of 4, the fifth
    allowed parse races the first four threads finishing, so a rate-limit
    test could see 4 grants instead of 5 and fail for the wrong reason.
    The concurrency tests below do the mirror image (they raise the hourly
    cap) so each mechanism is measured alone.
    """
    monkeypatch.setattr(paste_demo, 'MAX_INFLIGHT', 1000)


class TestRateLimit:
    def test_per_ip_limit_trips(self, client, monkeypatch,
                                no_concurrency_cap):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        for i in range(paste_demo.IP_PARSES_PER_HOUR):
            r = client.post('/try/parse', json={'text': REAL_EMAIL})
            assert r.status_code == 202, f'refused on allowed try {i + 1}'
        r = client.post('/try/parse', json={'text': REAL_EMAIL})
        assert r.status_code == 429
        assert r.get_json()['reason'] == 'rate_limit_ip'
        assert 'an hour' in r.get_json()['message']

    def test_rotating_the_forwarded_header_buys_nothing(self, client,
                                                        monkeypatch,
                                                        no_concurrency_cap):
        """THE HOLE THIS TEST EXISTS FOR.

        The limiter used to read the FIRST hop of X-Forwarded-For, which
        Render APPENDS to, so the first hop is whatever the caller typed.
        Review rotated it and got 60 parses from one client. Here the last
        hop stays fixed (that is the entry Render's proxy adds, and
        ProxyFix(x_for=1) turns it into remote_addr) while the forged hops
        in front change every time. The cap must hold.
        """
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        granted = 0
        for i in range(paste_demo.IP_PARSES_PER_HOUR + 8):
            r = client.post(
                '/try/parse', json={'text': REAL_EMAIL},
                headers={'X-Forwarded-For': f'10.0.0.{i}, 203.0.113.7'})
            if r.status_code == 202:
                granted += 1
        assert granted == paste_demo.IP_PARSES_PER_HOUR

    def test_limit_is_per_ip_not_global(self, client, monkeypatch,
                                        no_concurrency_cap):
        # Two genuinely different clients, expressed the way the proxy
        # expresses them: the LAST hop is the real address.
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed())
        her = {'X-Forwarded-For': '198.51.100.4'}
        someone_else = {'X-Forwarded-For': '203.0.113.9'}
        for _ in range(paste_demo.IP_PARSES_PER_HOUR):
            client.post('/try/parse', json={'text': REAL_EMAIL}, headers=her)
        blocked = client.post('/try/parse', json={'text': REAL_EMAIL},
                              headers=her)
        other = client.post('/try/parse', json={'text': REAL_EMAIL},
                            headers=someone_else)
        assert blocked.status_code == 429
        assert other.status_code == 202

    def test_client_ip_ignores_the_raw_header(self):
        # Unit-level guard on the same thing: client_ip must not consult
        # X-Forwarded-For itself. remote_addr is already the trusted hop.
        class _Req:
            remote_addr = '203.0.113.7'
            headers = {'X-Forwarded-For': '9.9.9.9'}
        assert paste_demo.client_ip(_Req()) == '203.0.113.7'

    def test_a_refused_parse_costs_no_tokens(self, client, monkeypatch,
                                             no_concurrency_cap):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        calls = []
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: calls.append(text) or _parsed())
        for _ in range(paste_demo.IP_PARSES_PER_HOUR + 4):
            client.post('/try/parse', json={'text': REAL_EMAIL})
        _drain()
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
        _, data = _run(client)
        assert data['ok'] is True
        assert data['floor'] is True
        assert data['rows'] == []
        assert data['reason'] == 'nothing_dated'
        assert "nothing dated in this one" in data['message']

    def test_undated_items_alone_hit_the_floor(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(
            events=[{'title': 'Book fair', 'date': '', 'child': 'Ella'}],
            actions=[{'task': 'Sign the form', 'deadline': ''}]))
        _, data = _run(client)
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


class TestOverflowIsNotEmpty:
    """A max_tokens overflow means the email was PACKED, which is the best
    thing she could have pasted. Calling that 'nothing dated' was the one
    lie this page could not afford (review, 2026-07-31)."""

    def test_overflow_is_tagged_not_swallowed(self, monkeypatch):
        from claude_parser import _BatchOverflow

        class _Overflowing:
            def _parse_user_submitted_batch(self, emails):
                raise _BatchOverflow()

        parsed = paste_demo.parse_pasted_text(
            REAL_EMAIL, parser_factory=_Overflowing)
        assert parsed.get(paste_demo.ERROR_KEY) == 'overflow'

    def test_overflow_message_differs_from_the_empty_message(self,
                                                             monkeypatch):
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: {
                paste_demo.ERROR_KEY: 'overflow'})
        out = paste_demo.run_demo(REAL_EMAIL)
        assert out['reason'] == 'overflow'
        assert out['message'] == paste_demo.OVERFLOW_MESSAGE
        assert out['message'] != paste_demo.FLOOR_MESSAGE
        assert 'nothing dated' not in out['message']

    def test_a_genuine_empty_still_says_nothing_dated(self, monkeypatch):
        monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                            lambda text, parser_factory=None: _parsed())
        out = paste_demo.run_demo(REAL_EMAIL)
        assert out['reason'] == 'nothing_dated'
        assert out['message'] == paste_demo.FLOOR_MESSAGE

    def test_other_failures_are_still_the_plain_floor(self, monkeypatch):
        class _Broken:
            def _parse_user_submitted_batch(self, emails):
                raise RuntimeError('connection reset')
        parsed = paste_demo.parse_pasted_text(REAL_EMAIL,
                                              parser_factory=_Broken)
        assert parsed == {}
        assert paste_demo.run_demo(
            REAL_EMAIL,
            parser_factory=_Broken)['reason'] == 'nothing_dated'


class TestRows:
    def test_real_parse_becomes_digest_rows(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(
            events=[{'title': 'Aquarium field trip', 'date': '2026-09-18',
                     'child': 'Ella'}],
            actions=[{'task': 'Return the permission slip',
                      'deadline': '2026-09-16', 'child': 'Ella'}]))
        # Pin "today" so the fixture dates stay in the future forever.
        _pin_today(monkeypatch)
        _, data = _run(client)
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

    def test_build_rows_returns_everything_it_found(self):
        # The display cap belongs to run_demo, not here. build_rows used to
        # truncate, which is how the true total got lost before anyone
        # could report it.
        parsed = _parsed(events=[
            {'title': f'Thing {i}', 'date': '2026-09-18'} for i in range(40)])
        assert len(paste_demo.build_rows(
            parsed, today_iso='2026-09-01')) == 40


class TestNothingIsDroppedSilently:
    """Twelve dated items in, eight drawn, and `count: 8` told her the
    other four never existed — on a page whose entire argument is that we
    don't miss things (review, 2026-07-31)."""

    def _twelve(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(events=[
            {'title': f'Dated thing {i}', 'date': '2026-09-18'}
            for i in range(12)]))
        _pin_today(monkeypatch)
        return _run(client)[1]

    def test_count_reports_the_true_total_not_the_drawn_rows(
            self, client, monkeypatch):
        data = self._twelve(client, monkeypatch)
        assert data['count'] == 12

    def test_rows_are_still_capped_for_readability(self, client, monkeypatch):
        data = self._twelve(client, monkeypatch)
        assert len(data['rows']) == paste_demo.MAX_ROWS
        assert data['shown'] == paste_demo.MAX_ROWS

    def test_the_remainder_is_named(self, client, monkeypatch):
        data = self._twelve(client, monkeypatch)
        assert data['more'] == 12 - paste_demo.MAX_ROWS

    def test_nothing_extra_claimed_when_everything_fits(self, client,
                                                        monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(events=[
            {'title': 'Field trip', 'date': '2026-09-18'}]))
        _pin_today(monkeypatch)
        data = _run(client)[1]
        assert data['count'] == 1 and data['more'] == 0

    def test_page_renders_the_remainder_line(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert 'more dated items' in body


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
        _run(client, REAL_EMAIL + secret)
        blob = json.dumps({k: str(v) for k, v in vars(paste_demo).items()
                           if not k.startswith('__')})
        assert secret not in blob

    def test_a_collected_result_is_dropped_immediately(self, client,
                                                       monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        _inject(monkeypatch, _parsed(
            events=[{'title': 'Field trip', 'date': '2026-09-18'}]))
        _pin_today(monkeypatch)
        resp = client.post('/try/parse', json={'text': REAL_EMAIL})
        poll_url = resp.get_json()['poll_url']
        assert _collect(client, resp)['floor'] is False
        # Handed over once. A second poll finds nothing left.
        assert client.get(poll_url).status_code == 404

    def test_unknown_token_is_a_clean_404(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        resp = client.get('/try/result/not-a-real-token')
        assert resp.status_code == 404
        assert 'Paste it again' in resp.get_json()['message']


class TestOffThread:
    """render.yaml runs ONE gunicorn sync worker. A model call inside the
    request would hold the entire site for its duration, and this endpoint
    is publicly triggerable — the Twilio wedge class, but for strangers."""

    def test_post_returns_before_the_parse_finishes(self, client,
                                                    monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        release = __import__('threading').Event()

        def _slow(text, parser_factory=None):
            release.wait(5)
            return _parsed()
        monkeypatch.setattr(paste_demo, 'parse_pasted_text', _slow)

        started = time.time()
        resp = client.post('/try/parse', json={'text': REAL_EMAIL})
        elapsed = time.time() - started
        # The request came back while the parse is demonstrably still
        # running, which is the whole property being asserted.
        assert resp.status_code == 202
        assert elapsed < 1.0, f'request blocked for {elapsed:.2f}s'
        assert client.get(resp.get_json()['poll_url']).get_json()[
            'status'] == 'pending'
        release.set()
        _drain()

    def test_a_stalled_parse_does_not_block_other_routes(self, client,
                                                         monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        release = __import__('threading').Event()
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: (release.wait(5), _parsed())[1])
        client.post('/try/parse', json={'text': REAL_EMAIL})
        started = time.time()
        # Any other route, served promptly, while the parse is demonstrably
        # still running. The status code is not the point — being answered
        # at all, quickly, is.
        other = client.get('/')
        elapsed = time.time() - started
        assert other.status_code < 500, other.status_code
        # The parse stalls for 5s; a blocked worker would wait all of it.
        # 3s leaves room for a loaded CI box (xdist runs 4 workers) while
        # still proving the request was not serialised behind the parse.
        assert elapsed < 3.0, f'other route waited {elapsed:.2f}s on a paste'
        assert paste_demo.inflight_count() == 1
        release.set()
        _drain()

    def test_concurrency_is_bounded(self, client, monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        monkeypatch.setattr(paste_demo, 'IP_PARSES_PER_HOUR', 100)
        release = __import__('threading').Event()
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: (release.wait(5), _parsed())[1])
        codes = [client.post('/try/parse', json={'text': REAL_EMAIL}
                             ).status_code
                 for _ in range(paste_demo.MAX_INFLIGHT + 3)]
        assert codes.count(202) == paste_demo.MAX_INFLIGHT
        assert codes.count(429) == 3
        release.set()
        _drain()

    def test_a_busy_refusal_is_immediate_not_a_wait(self, client,
                                                    monkeypatch):
        monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
        monkeypatch.setattr(paste_demo, 'IP_PARSES_PER_HOUR', 100)
        release = __import__('threading').Event()
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: (release.wait(5), _parsed())[1])
        for _ in range(paste_demo.MAX_INFLIGHT):
            client.post('/try/parse', json={'text': REAL_EMAIL})
        started = time.time()
        resp = client.post('/try/parse', json={'text': REAL_EMAIL})
        assert resp.status_code == 429
        assert resp.get_json()['reason'] == 'busy'
        assert time.time() - started < 1.0
        release.set()
        _drain()


class TestEviction:
    """The first version only popped buckets whose deque was already
    empty, but a deque is pruned only when its own key is touched, so
    stale buckets never emptied and never left. Measured at 12,000
    retained, zero evicted (review, 2026-07-31)."""

    def test_stale_buckets_are_actually_evicted(self, monkeypatch):
        monkeypatch.setattr(paste_demo, '_IP_MAP_SOFT_MAX', 10)
        base = 1_000_000.0
        for i in range(60):
            paste_demo.reserve_parse(f'10.0.{i // 256}.{i % 256}', now=base)
        assert len(paste_demo._IP_HITS) == 60
        # One grant an hour later must sweep every bucket that aged out.
        later = base + paste_demo.RATE_WINDOW_SECONDS + 1
        paste_demo.reserve_parse('203.0.113.7', now=later)
        assert len(paste_demo._IP_HITS) == 1

    def test_live_buckets_survive_the_sweep(self, monkeypatch):
        monkeypatch.setattr(paste_demo, '_IP_MAP_SOFT_MAX', 2)
        base = 1_000_000.0
        paste_demo.reserve_parse('198.51.100.4', now=base)
        for i in range(5):
            paste_demo.reserve_parse(f'10.0.0.{i}', now=base + 1)
        assert '198.51.100.4' in paste_demo._IP_HITS
        # And it still counts: her earlier hit was not thrown away.
        for _ in range(paste_demo.IP_PARSES_PER_HOUR - 1):
            assert paste_demo.reserve_parse('198.51.100.4', now=base + 2)[0]
        assert not paste_demo.reserve_parse('198.51.100.4', now=base + 2)[0]

    def test_map_does_not_grow_without_bound(self, monkeypatch):
        monkeypatch.setattr(paste_demo, '_IP_MAP_SOFT_MAX', 50)
        base = 1_000_000.0
        for i in range(500):
            # Each caller an hour apart, so all but the newest are stale.
            paste_demo.reserve_parse(
                f'10.{i // 256}.{i % 256}.1',
                now=base + i * (paste_demo.RATE_WINDOW_SECONDS + 1))
        assert len(paste_demo._IP_HITS) <= 51


class TestUsageTagging:
    """Behavioral, not textual. The previous pair of tests grepped the
    source for the string '_usage_caller' and compared a constant to
    itself, so a seam wired BACKWARDS would have passed both (review,
    2026-07-31). These call the real code and read the tag it logs.
    """

    class _StubResponse:
        stop_reason = 'end_turn'
        usage = None

        class _Block:
            text = ('{"events": [], "action_items": [], '
                    '"schedule_changes": [], "items_to_bring": []}')
        content = [_Block()]

    class _StubClient:
        class messages:
            @staticmethod
            def create(**kw):
                return TestUsageTagging._StubResponse()

    def _logged_caller(self, monkeypatch, parser):
        import claude_usage
        seen = {}
        monkeypatch.setattr(
            claude_usage, 'log',
            lambda response, caller, **kw: seen.__setitem__('caller', caller))
        parser.client = self._StubClient()
        parser._parse_user_submitted_batch(
            [{'id': 'x', 'body': REAL_EMAIL, 'subject': 'Pasted email'}])
        return seen.get('caller')

    def test_demo_parser_logs_the_demo_tag(self, monkeypatch):
        # Uses the REAL _build_parser, captured before the autouse fixture
        # replaced it — the review's point was that nothing exercised it.
        parser = _REAL_BUILD_PARSER()
        assert parser._usage_caller == paste_demo.USAGE_CALLER
        assert self._logged_caller(monkeypatch, parser) == 'paste_demo'

    def test_sms_path_parser_keeps_its_own_tag(self, monkeypatch):
        # The same prompt, built WITHOUT the override, must be unchanged.
        from claude_parser import ClaudeParser
        parser = ClaudeParser(known_children=[], user_id=None, db=None,
                              timezone='America/New_York',
                              user_submitted=True)
        assert not hasattr(parser, '_usage_caller')
        assert self._logged_caller(
            monkeypatch, parser) == 'parser_user_submitted'

    def test_the_two_tags_are_actually_different(self, monkeypatch):
        # Guards the case where both paths collapse onto one tag and the
        # spend stops being sliceable at all.
        from claude_parser import ClaudeParser
        demo = self._logged_caller(monkeypatch, _REAL_BUILD_PARSER())
        sms = self._logged_caller(monkeypatch, ClaudeParser(
            known_children=[], user_id=None, db=None,
            timezone='America/New_York', user_submitted=True))
        assert demo != sms
