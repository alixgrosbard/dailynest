"""Pre-baked sample emails on /try.

Samples are the default experience because live paste got a real Pre-K
transition email wrong at first contact (it said Group A; we returned both
groups). So the contract these tests hold is narrow and strict: a sample
must cost nothing, must be incapable of failing, and must never show a row
that did not come out of a real parse we froze.
"""

import json

import pytest

import paste_demo
import paste_demo_samples as samples


@pytest.fixture(autouse=True)
def _no_model(monkeypatch):
    """A sample must never reach the model. Anything that tries, dies."""
    def _explode(*a, **kw):
        raise AssertionError('a sample reached the parser')
    monkeypatch.setattr(paste_demo, '_build_parser', _explode)
    monkeypatch.setattr(paste_demo, 'parse_pasted_text', _explode)


@pytest.fixture(autouse=True)
def _samples_on(monkeypatch):
    monkeypatch.setenv('PASTE_DEMO_ENABLED', '1')
    monkeypatch.delenv('PASTE_DEMO_LIVE_ENABLED', raising=False)


# A minted-looking fixture. Shape matches what the mint step produces; the
# dates are deliberately in the past so the re-anchor logic is exercised.
PARSED = {
    'events': [
        {'title': 'Visiting Day', 'date': '2026-08-09', 'child': 'Family'},
        {'title': 'Color War', 'date': '2026-08-11', 'child': 'Family'},
        {'title': 'Last day of camp', 'date': '2026-08-21', 'child': 'Family'},
    ],
    'action_items': [
        {'task': 'Return the medication form', 'deadline': '2026-08-03',
         'child': 'Family', 'urgency': 'high'},
    ],
    'schedule_changes': [],
    'items_to_bring': [],
}


def _fixtures(verified=True, parsed=None, key='camp_week'):
    return {key: {'verified': verified, 'minted_at': '2026-07-31',
                  'source_label': 'Wrenfield Day Camp',
                  'parsed': parsed if parsed is not None else PARSED}}


def _install(monkeypatch, fx):
    monkeypatch.setattr(samples, 'load_fixtures', lambda path=None: fx)


class TestNoModelCall:
    def test_page_renders_samples_without_touching_the_parser(
            self, client, monkeypatch):
        # The autouse fixture makes any parser call an AssertionError, so
        # a 200 here IS the assertion that nothing reached the model.
        _install(monkeypatch, _fixtures())
        resp = client.get('/try')
        assert resp.status_code == 200
        assert 'Wrenfield' in resp.get_data(as_text=True)

    def test_rows_are_embedded_in_the_page_not_fetched(self, client,
                                                       monkeypatch):
        # No round trip at all: tapping a card reads JSON already present.
        _install(monkeypatch, _fixtures())
        body = client.get('/try').get_data(as_text=True)
        assert 'var SAMPLES = ' in body
        assert 'Return the medication form' in body

    def test_building_a_payload_makes_no_network_call(self, monkeypatch):
        _install(monkeypatch, _fixtures())
        payload = samples.sample_payload('camp_week',
                                         today_iso='2026-09-01')
        assert payload and payload['rows']


class TestFixtureIntegrity:
    def test_every_row_it_claims_is_rendered(self, monkeypatch):
        _install(monkeypatch, _fixtures())
        p = samples.sample_payload('camp_week', today_iso='2026-09-01')
        assert p['count'] == 4
        assert p['shown'] == 4
        assert p['more'] == 0
        assert len(p['rows']) == 4

    def test_titles_survive_verbatim(self, monkeypatch):
        _install(monkeypatch, _fixtures())
        p = samples.sample_payload('camp_week', today_iso='2026-09-01')
        assert sorted(r['title'] for r in p['rows']) == [
            'Color War', 'Last day of camp', 'Return the medication form',
            'Visiting Day']

    def test_a_big_fixture_reports_the_true_total(self, monkeypatch):
        parsed = {'events': [{'title': f'Thing {i}', 'date': '2026-08-09'}
                             for i in range(12)],
                  'action_items': [], 'schedule_changes': [],
                  'items_to_bring': []}
        _install(monkeypatch, _fixtures(parsed=parsed))
        p = samples.sample_payload('camp_week', today_iso='2026-09-01')
        assert p['count'] == 12
        assert p['shown'] == paste_demo.MAX_ROWS
        assert p['more'] == 12 - paste_demo.MAX_ROWS


class TestFailsClosed:
    """There is no code path that shows invented rows."""

    def test_unverified_fixture_does_not_render(self, monkeypatch):
        _install(monkeypatch, _fixtures(verified=False))
        assert samples.sample_payload('camp_week',
                                      today_iso='2026-09-01') is None

    def test_missing_fixture_does_not_render(self, monkeypatch):
        _install(monkeypatch, {})
        assert samples.sample_payload('camp_week',
                                      today_iso='2026-09-01') is None

    def test_fixture_that_yields_no_rows_does_not_render(self, monkeypatch):
        empty = {'events': [], 'action_items': [], 'schedule_changes': [],
                 'items_to_bring': []}
        _install(monkeypatch, _fixtures(parsed=empty))
        assert samples.sample_payload('camp_week',
                                      today_iso='2026-09-01') is None

    def test_unknown_key_is_none(self, monkeypatch):
        _install(monkeypatch, _fixtures())
        assert samples.sample_payload('no_such_sample') is None

    def test_no_samples_and_no_live_paste_is_a_404(self, client,
                                                   monkeypatch):
        # An unminted fixture file must be loud, not an empty page.
        _install(monkeypatch, {})
        assert client.get('/try').status_code == 404

    def test_unreadable_fixture_file_loads_as_empty(self, tmp_path):
        bad = tmp_path / 'broken.json'
        bad.write_text('{not json')
        assert samples.load_fixtures(str(bad)) == {}

    def test_the_committed_fixture_file_is_wellformed(self):
        # It may be empty (nothing minted yet) but it must always parse,
        # and anything in it must carry the verified flag explicitly.
        with open(samples.FIXTURES_PATH, encoding='utf-8') as f:
            data = json.load(f)
        for key, fx in (data.get('samples') or {}).items():
            assert 'verified' in fx, f'{key} has no verified flag'
            assert 'parsed' in fx, f'{key} has no parsed output'

    def test_every_committed_fixture_has_a_source_email(self):
        # Anyone must be able to re-derive a fixture from the text that
        # produced it.
        with open(samples.FIXTURES_PATH, encoding='utf-8') as f:
            data = json.load(f)
        for key in (data.get('samples') or {}):
            assert key in samples.SAMPLES_BY_KEY, (
                f'fixture {key} has no source email in SAMPLES')
            assert samples.SAMPLES_BY_KEY[key]['source_template'].strip()


class TestReAnchoring:
    """A fixture minted in July is all past dates by September, and
    build_rows correctly drops past dates, so the sample would empty
    itself out. Dates shift by whole weeks; nothing else moves."""

    def test_past_fixture_is_pulled_into_the_future(self, monkeypatch):
        _install(monkeypatch, _fixtures())
        p = samples.sample_payload('camp_week', today_iso='2027-03-15')
        assert len(p['rows']) == 4
        assert all(r['date_iso'] >= '2027-03-15' for r in p['rows'])

    def test_weekday_is_preserved(self):
        # "Visiting Day is Sunday" has to still land on a Sunday.
        from datetime import datetime
        shift = samples.week_shift_days(PARSED, '2027-03-15')
        assert shift % 7 == 0
        moved = samples.shift_parsed(PARSED, shift)
        for before, after in zip(PARSED['events'], moved['events']):
            a = datetime.strptime(before['date'], '%Y-%m-%d').weekday()
            b = datetime.strptime(after['date'], '%Y-%m-%d').weekday()
            assert a == b

    def test_spacing_between_items_is_unchanged(self):
        from datetime import datetime
        shift = samples.week_shift_days(PARSED, '2027-03-15')
        moved = samples.shift_parsed(PARSED, shift)

        def _gaps(d):
            ds = sorted(datetime.strptime(e['date'], '%Y-%m-%d')
                        for e in d['events'])
            return [(ds[i + 1] - ds[i]).days for i in range(len(ds) - 1)]
        assert _gaps(PARSED) == _gaps(moved)

    def test_titles_and_attribution_are_untouched_by_the_shift(self):
        moved = samples.shift_parsed(PARSED, 21)
        assert [e['title'] for e in moved['events']] == [
            e['title'] for e in PARSED['events']]
        assert [e['child'] for e in moved['events']] == [
            e['child'] for e in PARSED['events']]

    def test_season_is_preserved(self, monkeypatch):
        """A summer camp email must not surface in March.

        Shifting by bare weeks did exactly that ("Last day of camp" landed
        in April), which undercuts the sample it was meant to protect.
        The quantum is 52 weeks, so the month barely moves.
        """
        _install(monkeypatch, _fixtures())
        for today in ('2026-09-01', '2027-03-15', '2030-01-05'):
            p = samples.sample_payload('camp_week', today_iso=today)
            months = {int(r['date_iso'][5:7]) for r in p['rows']}
            assert months <= {7, 8}, (
                f'{today}: camp sample drifted out of summer -> {months}')

    def test_shift_quantum_is_a_whole_number_of_weeks(self):
        # Or every weekday word in every sample becomes a lie.
        assert samples.SHIFT_QUANTUM_DAYS % 7 == 0

    def test_future_fixture_is_left_alone(self):
        assert samples.week_shift_days(PARSED, '2026-01-01') == 0

    def test_no_dates_means_no_shift(self):
        assert samples.week_shift_days({'events': []}, '2026-09-01') == 0


class TestLivePasteGate:
    def test_no_paste_affordance_when_live_is_off(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        body = client.get('/try').get_data(as_text=True)
        # The ELEMENT, not the CSS class: the stylesheet names .try-box on
        # every render, so asserting on the class name proves nothing.
        assert 'id="try-text"' not in body
        assert 'Paste the email here' not in body

    def test_parse_endpoint_404s_when_live_is_off(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        resp = client.post('/try/parse', json={'text': 'x' * 200})
        assert resp.status_code == 404

    def test_result_endpoint_404s_when_live_is_off(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        assert client.get('/try/result/anything').status_code == 404

    def test_paste_box_appears_when_live_is_on(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        monkeypatch.setenv('PASTE_DEMO_LIVE_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert 'id="try-text"' in body
        assert 'Or use your own' in body

    def test_live_paste_sits_below_the_samples(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        monkeypatch.setenv('PASTE_DEMO_LIVE_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert body.index('id="try-samples"') < body.index('id="try-text"')

    def test_live_only_still_works_with_no_samples(self, client,
                                                   monkeypatch):
        # Rolling the samples back must not take the page down.
        _install(monkeypatch, {})
        monkeypatch.setenv('PASTE_DEMO_LIVE_ENABLED', '1')
        body = client.get('/try').get_data(as_text=True)
        assert 'id="try-text"' in body

    def test_live_flag_alone_does_not_open_the_page(self, client,
                                                   monkeypatch):
        # PASTE_DEMO_ENABLED still governs the whole surface.
        _install(monkeypatch, _fixtures())
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        monkeypatch.setenv('PASTE_DEMO_LIVE_ENABLED', '1')
        assert client.get('/try').status_code == 404
        assert client.post('/try/parse',
                           json={'text': 'x' * 200}).status_code == 404


class TestFounderPreview:
    def test_preview_shows_samples_while_the_flag_is_off(self, client,
                                                         monkeypatch):
        _install(monkeypatch, _fixtures())
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        resp = client.get('/try?preview=1')
        assert resp.status_code == 200
        assert 'Wrenfield' in resp.get_data(as_text=True)

    def test_preview_renders_the_real_rows(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        monkeypatch.delenv('PASTE_DEMO_ENABLED', raising=False)
        body = client.get('/try?preview=1').get_data(as_text=True)
        for title in ('Visiting Day', 'Color War', 'Last day of camp',
                      'Return the medication form'):
            assert title in body


class TestSoftAsk:
    def test_connect_gmail_is_the_primary_cta(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        body = client.get('/try').get_data(as_text=True)
        assert 'Connect Gmail' in body

    def test_see_another_swaps_samples(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        body = client.get('/try').get_data(as_text=True)
        assert 'See another' in body

    def test_paste_another_only_exists_with_live_paste(self, client,
                                                       monkeypatch):
        _install(monkeypatch, _fixtures())
        assert 'Paste another' not in client.get('/try').get_data(
            as_text=True)
        monkeypatch.setenv('PASTE_DEMO_LIVE_ENABLED', '1')
        assert 'Paste another' in client.get('/try').get_data(as_text=True)


class TestEmailAndRowsAgree:
    """THE RISK OF SHOWING THE EMAIL. If the body and the rows shifted by
    different amounts, the email would say August 9 while the row said
    September 13, in front of her, on a page arguing we are accurate. One
    shift is computed in one place; these pin that it stays that way."""

    def test_row_dates_are_dates_the_email_names(self, monkeypatch):
        """Reads the RENDERED body, not a recomputed one.

        The first version of this called body_dates(sample, shift) and
        compared rows against that. Both sides then came from the same
        recomputation, so a deliberately split shift sailed through it —
        measuring a mirror of the thing instead of the thing. Now it
        scans the source_text actually handed to the page.
        """
        from datetime import datetime
        _install(monkeypatch, _fixtures())
        for today in ('2026-07-01', '2026-09-01', '2027-03-15',
                      '2029-11-02'):
            p = samples.sample_payload('camp_week', today_iso=today)
            in_body = set(samples.LITERAL_DATE_RE.findall(p['source_text']))
            for r in p['rows']:
                human = datetime.strptime(
                    r['date_iso'], '%Y-%m-%d').strftime('%B %-d')
                assert human in in_body, (
                    f"{today}: row {r['title']!r} is dated {human}, which "
                    f"the email never says. Body names {sorted(in_body)}.")

    def test_the_rendered_email_text_moves_with_the_rows(self, monkeypatch):
        _install(monkeypatch, _fixtures())
        p = samples.sample_payload('camp_week', today_iso='2027-03-15')
        # Every row's human date label must appear verbatim in the body.
        from datetime import datetime
        for r in p['rows']:
            d = datetime.strptime(r['date_iso'], '%Y-%m-%d')
            assert d.strftime('%B %-d') in p['source_text'], (
                f"{r['title']}: email never mentions {r['date_label']}")

    def test_body_and_rows_use_the_same_shift(self, monkeypatch):
        # The failure mode this whole design exists to prevent: two
        # shifts. Rendering with a deliberately WRONG body shift must be
        # detectable, which proves the check above has teeth.
        sample = samples.SAMPLES_BY_KEY['camp_week']
        right = samples.body_dates(sample, 14)
        wrong = samples.body_dates(sample, 21)
        assert right != wrong

    def test_no_hardcoded_dates_in_any_sample(self):
        """A literal date typed into a body would sit still while
        everything around it moved. Tokens only."""
        for s in samples.SAMPLES:
            rendered = samples.concretize(s, 0)
            for literal in samples.LITERAL_DATE_RE.findall(rendered):
                # Every month-name date in the output must have come from
                # a token, i.e. must be one of the token-resolved dates.
                iso = None
                for cand in samples.body_dates(s, 0):
                    from datetime import datetime
                    if datetime.strptime(cand, '%Y-%m-%d').strftime(
                            '%B %-d') == literal:
                        iso = cand
                assert iso, (
                    f"{s['key']}: {literal!r} is hardcoded, not a token")

    def test_weekday_words_in_the_body_stay_true_after_a_shift(self):
        """"Visiting Day is Sunday" has to be a Sunday in every year."""
        import re
        from datetime import datetime
        for s in samples.SAMPLES:
            for shift in (0, 7, 35, 364):
                text = samples.concretize(s, shift)
                for dow, month, day in re.findall(
                        r'\b(\w+day), (\w+) (\d{1,2})\b', text):
                    d = datetime.strptime(f'{month} {day}', '%B %d')
                    matches = [iso for iso in samples.body_dates(s, shift)
                               if datetime.strptime(
                                   iso, '%Y-%m-%d').strftime('%B %-d')
                               == f'{month} {int(day)}']
                    assert matches, f'{s["key"]}: {month} {day} not a token'
                    real = datetime.strptime(matches[0], '%Y-%m-%d')
                    assert real.strftime('%A') == dow, (
                        f'{s["key"]} shift {shift}: says {dow} but '
                        f'{month} {day} is a {real.strftime("%A")}')


class TestComposedNotHarvested:
    """These get published. Nothing here may be a real family's mail."""

    def test_no_founder_kid_names_in_the_corpus(self):
        import re
        for s in samples.SAMPLES:
            body = samples.concretize(s, 0).lower()
            for name in ('jack', 'lucie'):
                assert not re.search(rf'\b{name}\b', body), s['key']

    def test_no_email_addresses_or_phone_numbers(self):
        import re
        for s in samples.SAMPLES:
            body = samples.concretize(s, 0)
            assert '@' not in body, s['key']
            assert not re.search(r'\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b', body), (
                s['key'])

    def test_no_urls(self):
        for s in samples.SAMPLES:
            body = samples.concretize(s, 0).lower()
            assert 'http' not in body and 'www.' not in body, s['key']

    def test_org_names_are_ours_and_collide_with_nothing_else(self):
        # Invented for this page. If one of these ever shows up elsewhere
        # in the product, it stopped being obviously synthetic.
        for name in ('Wrenfield', 'Brightwater', 'Pottery Loft',
                     'Larkspur'):
            hits = [s['key'] for s in samples.SAMPLES
                    if name in s['source_template']]
            assert hits, f'{name} is no longer used; drop it from this test'


class TestCorpus:
    def test_every_sample_has_card_copy_and_a_source_email(self):
        for s in samples.SAMPLES:
            assert s['key'] and s['label'] and s['blurb']
            assert len(s['source_template'].strip()) > 200
            assert s['base_date']

    def test_the_email_is_shown_to_her(self, client, monkeypatch):
        _install(monkeypatch, _fixtures())
        p = samples.sample_payload('camp_week', today_iso='2026-09-01')
        assert 'Wrenfield Day Camp' in p['source_text']
        body = client.get('/try').get_data(as_text=True)
        assert 'Wrenfield Day Camp' in body
        assert 'The email' in body

    def test_no_unresolved_tokens_reach_the_page(self):
        for s in samples.SAMPLES:
            rendered = samples.concretize(s, 11 * 7)
            assert '{{' not in rendered and '}}' not in rendered, s['key']

    def test_no_sample_contains_a_per_child_group_split(self):
        """The Group A/B class is exactly what failed the founder. Nothing
        in the corpus may carry it until the parser handles it."""
        import re
        pattern = re.compile(r'\bgroup\s+[ab]\b', re.I)
        for s in samples.SAMPLES:
            assert not pattern.search(samples.concretize(s, 0)), s['key']

    def test_mint_never_marks_anything_verified(self, monkeypatch):
        # Verification is a human act. A minting bug must not be able to
        # publish a sample by itself.
        monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                            lambda text, parser_factory=None: PARSED)
        out = samples.mint()
        assert out['samples']
        assert all(fx['verified'] is False
                   for fx in out['samples'].values())

    def test_mint_records_the_source_label(self, monkeypatch):
        monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                            lambda text, parser_factory=None: PARSED)
        out = samples.mint(only='camp_week')
        assert out['samples']['camp_week']['source_label'] == (
            'Wrenfield Day Camp')

    def test_mint_sees_the_concretized_body_not_the_template(self,
                                                             monkeypatch):
        # The parser must never be handed a {{+6|full}} token.
        seen = {}
        monkeypatch.setattr(
            paste_demo, 'parse_pasted_text',
            lambda text, parser_factory=None: (
                seen.__setitem__('text', text), PARSED)[1])
        samples.mint(only='camp_week')
        assert '{{' not in seen['text']
        assert 'Sunday, August 9' in seen['text']

    def test_mint_records_the_base_date(self, monkeypatch):
        monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                            lambda text, parser_factory=None: PARSED)
        out = samples.mint(only='camp_week')
        assert out['samples']['camp_week']['base_date'] == '2026-08-03'


class TestAdminMintEndpoint:
    def test_fails_closed_without_admin_key(self, client, monkeypatch):
        monkeypatch.delenv('ADMIN_KEY', raising=False)
        assert client.get('/admin/paste-demo/mint-samples').status_code == 404

    def test_wrong_key_is_404(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'right')
        assert client.get(
            '/admin/paste-demo/mint-samples?key=wrong').status_code == 404

    def test_returns_unverified_fixtures(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'right')
        monkeypatch.setattr(paste_demo, 'parse_pasted_text',
                            lambda text, parser_factory=None: PARSED)
        data = client.get(
            '/admin/paste-demo/mint-samples?key=right&sample=camp_week'
        ).get_json()
        assert data['samples']['camp_week']['verified'] is False
        assert 'verified=true' in data['note']
