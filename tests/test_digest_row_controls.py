"""Digest actions consistently operate on the visible row and its real source."""
import html
import re
from urllib.parse import parse_qs, urlparse

import pytest

from digest_sender import DigestSender


@pytest.fixture
def sender(monkeypatch):
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED', '0')
    monkeypatch.setenv('SECRET_KEY', 'row-controls-test-secret')
    return DigestSender(None, 'https://dailynest.io', None, user_id='parent-1')


def _links(rendered):
    # +Calendar, the Did it button and the gray links carry their own
    # classes since the 2026-10-29 button redesign; "Did it ✓" reads as Did it.
    return [(html.unescape(label).replace(' \u2713', ''), html.unescape(url))
            for url, label in re.findall(
                r'<a href="([^"]+)" class="dn-(?:quiet-link|cal-link|did-it)">'
                r'([^<]+)</a>', rendered)]


def _row(**changes):
    row = {'title': 'School picnic', 'task': 'Return permission slip',
           'date': '2026-09-10', 'deadline': '2026-09-10',
           'source_email_id': 'picnic-message', 'gmail_id': 'picnic-message',
           'source_subject': 'School picnic information',
           '_ledger_id': 'ledger-1', '_done_url': 'https://dailynest.io/done/action-1'}
    row.update(changes)
    return row


@pytest.mark.parametrize('kind,todo,expected', [
    ('event', False, ['+Calendar', 'See email', 'Hide']),
    ('action', False, ['+Calendar', 'See email', 'Hide']),
    # Did it sits beside +Calendar as its own button (founder 2026-10-29).
    ('action', True, ['+Calendar', 'Did it', 'See email', 'Hide']),
])
def test_row_controls_match_section_and_order(sender, kind, todo, expected):
    links = _links(sender._v2_one_brain_row(_row(), kind, todo=todo))
    assert [label for label, _ in links] == expected
    targets = dict(links)
    assert urlparse(targets['See email']).path == '/email/picnic-message'
    assert urlparse(targets['Hide']).path == '/letter-ledger/ledger-1/dismiss'


def test_undated_todo_opens_calendar_without_inventing_a_date(sender):
    links = dict(_links(sender._v2_one_brain_row(
        _row(deadline=''), 'action', todo=True)))
    assert '+Calendar' in links
    calendar = urlparse(links['+Calendar'])
    assert calendar.netloc == 'calendar.google.com'
    params = parse_qs(calendar.query)
    assert params['action'] == ['TEMPLATE']
    assert params['text'] == ['Return permission slip']
    assert 'dates' not in params


def test_calendar_source_ignores_stale_email_aliases(sender):
    row = _row(source='school_calendar',
               source_subject='published school calendar',
               source_url='https://school.example/calendar')
    links = dict(_links(sender._v2_one_brain_row(row, 'event')))
    assert 'See email' not in links
    assert 'https://school.example/calendar' not in str(links)


def test_preview_does_not_offer_dashboard_as_working_hide(sender):
    sender._oneshot_read_only = True
    links = dict(_links(sender._v2_one_brain_row(_row(_ledger_id=''), 'event')))
    assert 'Hide' not in links


def test_missing_source_falls_back_to_our_email_finder(sender):
    rendered = sender._v2_one_brain_row(
        _row(gmail_id='', source_email_id='', source_subject=''), 'event')
    assert 'Original email unavailable' not in rendered
    source = urlparse(dict(_links(rendered))['See email'])
    assert source.netloc == 'dailynest.io'
    assert source.path == '/find-email'
    assert 'mail.google.com' not in rendered


def test_email_row_without_exact_source_uses_subject_search(sender):
    rendered = sender._v2_one_brain_row(
        _row(gmail_id='', source_email_id='',
             source_subject='School picnic information'), 'event')
    links = dict(_links(rendered))
    source = urlparse(links['See email'])
    assert source.scheme == 'https'
    assert source.netloc == 'dailynest.io'
    assert source.path == '/find-email'
    params = parse_qs(source.query)
    assert params['q'] == ['subject:(School picnic information)']
    assert params['u'] == ['parent-1']
    assert 'aria-disabled="true"[^>]*>See email' not in rendered


def test_email_row_without_source_metadata_searches_visible_title(sender):
    rendered = sender._v2_one_brain_row(
        _row(gmail_id='', source_email_id='', source_subject=''), 'event')
    source = urlparse(dict(_links(rendered))['See email'])
    assert source.path == '/find-email'
    assert parse_qs(source.query)['q'] == ['School picnic']


def test_text_row_never_invents_an_email_search(sender):
    rendered = sender._v2_one_brain_row(
        _row(gmail_id='', source_email_id='', source_subject='',
             source_kind='text'), 'event')
    assert 'See email' not in rendered
    assert 'mail.google.com' not in rendered


def test_canonical_source_id_wins_over_stale_gmail_alias(sender):
    row = _row(gmail_id='unrelated-message', source_email_id='actual-message')
    links = dict(_links(sender._v2_one_brain_row(row, 'event')))
    assert urlparse(links['See email']).path == '/email/actual-message'


def test_shared_source_helper_uses_canonical_id_for_legacy_callers(sender):
    row = _row(gmail_id='unrelated-message', source_email_id='actual-message')
    url = sender._v2_source_url(row['gmail_id'], row['source_subject'], item=row)
    assert urlparse(url).path == '/email/actual-message'


def test_missing_source_preserves_a_working_email_control(sender):
    rendered = sender._v2_one_brain_row(
        _row(gmail_id='', source_email_id='', source_subject=''), 'event')
    assert not re.search(r'<span[^>]*aria-disabled="true"[^>]*>See email</span>', rendered)
    assert dict(_links(rendered))['See email'].startswith(
        'https://dailynest.io/find-email?')


def test_missing_storage_preserves_disabled_hide_control(sender):
    rendered = sender._v2_one_brain_row(_row(_ledger_id=''), 'event')
    assert re.search(r'<span[^>]*aria-disabled="true"[^>]*>Hide</span>', rendered)
    assert 'Hide unavailable' in rendered


def test_calendar_source_without_url_preserves_honest_disabled_slot(sender):
    rendered = sender._v2_one_brain_row(
        _row(source='school_calendar', source_subject='published school calendar',
             source_url=''), 'event')
    assert re.search(r'<span[^>]*aria-disabled="true"[^>]*>See source</span>', rendered)
    assert 'Published source unavailable' in rendered
    assert 'See calendar' not in rendered


def test_unavailable_controls_do_not_count_as_working_actions(sender):
    rendered = sender._v2_one_brain_row(
        _row(_ledger_id='', gmail_id='', source_email_id='', source_subject=''),
        'event')
    assert len(_links(rendered)) == 2
    assert '<!--dn-acts:2-->' in rendered


def test_disabled_controls_remain_muted_without_embedded_styles(sender):
    from bs4 import BeautifulSoup
    rendered = sender._v2_one_brain_row(
        _row(_ledger_id='', gmail_id='', source_email_id='', source_subject=''), 'event')
    controls = BeautifulSoup(rendered, 'html.parser').select('[aria-disabled="true"]')
    assert [control.get_text() for control in controls] == ['Hide']
    for control in controls:
        assert 'color:' in control.get('style', '')
        assert control.get('title')
        assert not control.has_attr('href')


def test_calendar_failure_still_keeps_the_email_search_working(sender, monkeypatch):
    import digest_sender
    def unavailable_calendar(*args, **kwargs):
        raise ValueError('Calendar creation failed')
    monkeypatch.setattr(digest_sender, '_gcal_url', unavailable_calendar)
    rendered = sender._v2_one_brain_row(
        _row(_ledger_id='', gmail_id='', source_email_id='', source_subject=''), 'event')
    assert [label for label, _ in _links(rendered)] == ['See email']
    assert '<!--dn-acts:1-->' in rendered
    assert 'Open Dashboard' not in rendered
    assert '+Calendar</span>' in rendered
    assert 'See email</span>' not in rendered
    assert 'Hide</span>' in rendered


@pytest.mark.parametrize('state', ['completed', 'canceled'])
def test_terminal_row_keeps_only_its_source_search_working(sender, monkeypatch, state):
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: True)
    rendered = sender._v2_one_brain_row(
        _row(_state_status=state, gmail_id='', source_email_id='', source_subject=''), 'event')
    assert [label for label, _ in _links(rendered)] == ['See email']
    assert '<!--dn-acts:1-->' in rendered
    assert 'See email</span>' not in rendered
    assert 'Hide</span>' in rendered
    assert '+Calendar</span>' in rendered
    assert 'Open Dashboard' not in rendered


@pytest.mark.parametrize('upgrades', [False, True])
@pytest.mark.parametrize('schedule_changes', [False, True])
@pytest.mark.parametrize('source', ['email', 'school_calendar'])
@pytest.mark.parametrize('state', ['', 'completed', 'canceled'])
def test_event_control_contract_ignores_flags_source_and_state(
        sender, monkeypatch, upgrades, schedule_changes, source, state):
    from bs4 import BeautifulSoup
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: upgrades)
    monkeypatch.setattr(sender, '_briefing_schedule_changes_enabled', lambda: schedule_changes)
    monkeypatch.setattr(sender, '_one_brain_stored_correction_id', lambda *args: 'stored-1')
    rendered = sender._v2_one_brain_row(_row(
        source=source, source_label='View school calendar',
        source_url='https://school.example/calendar', _state_status=state), 'event')
    controls = BeautifulSoup(rendered, 'html.parser').select(
        'a.dn-quiet-link, a.dn-cal-link, a.dn-did-it, [aria-disabled="true"]')
    expected_source = 'See source' if source == 'school_calendar' else 'See email'
    assert [control.get_text() for control in controls] == [
        '+Calendar', expected_source, 'Hide']
    assert 'Correct this' not in rendered
    assert 'https://school.example/calendar' not in rendered
    if source == 'school_calendar':
        assert controls[1].get('aria-disabled') == 'true'
    if upgrades and state:
        assert controls[0].get('aria-disabled') == 'true'
        assert controls[2].get('aria-disabled') == 'true'


@pytest.mark.parametrize('source', ['email', 'missing', 'school_calendar'])
@pytest.mark.parametrize('compressed,hard_fit', [(False, False), (True, False), (True, True)])
def test_new_layout_fallback_keeps_three_event_controls(sender, source, compressed, hard_fit):
    from bs4 import BeautifulSoup
    sender._render_variant = 'new'
    sender._v2_row_compressed = compressed
    sender._v2_hard_fit_mode = hard_fit
    row = _row()
    if source != 'email':
        row.update(gmail_id='', source_email_id='', source_subject='')
    if source == 'school_calendar':
        row.update(source='school_calendar', source_url='https://school.example/calendar')
    rendered = sender._v2_render_event_row(row)
    soup = BeautifulSoup(rendered, 'html.parser')
    controls = [tag for tag in soup.select('a, [aria-disabled="true"]')
                if tag.get_text() in ('+Calendar', 'See email', 'See source', 'Hide')]
    expected_source = 'See source' if source == 'school_calendar' else 'See email'
    assert [tag.get_text() for tag in controls] == [
        '+Calendar', expected_source, 'Hide']
    assert '+ Calendar' not in rendered
    assert 'See calendar' not in rendered
    assert 'Correct this' not in rendered
    assert 'school.example/calendar' not in rendered
    assert controls[2].get('aria-disabled') == 'true'
    if source == 'email':
        assert urlparse(html.unescape(controls[1]['href'])).path == '/email/picnic-message'
    else:
        assert controls[1].get('aria-disabled') == 'true'
        assert not controls[1].has_attr('href')
