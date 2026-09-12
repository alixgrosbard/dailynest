"""Digest actions consistently operate on the visible row and its real source."""
import html
import re
from urllib.parse import parse_qs, urlparse

import pytest

from digest_sender import DigestSender


@pytest.fixture
def sender(monkeypatch):
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED', '0')
    return DigestSender(None, 'https://dailynest.io', None, user_id='parent-1')


def _links(rendered):
    return [(html.unescape(label), html.unescape(url)) for url, label in
            re.findall(r'<a href="([^"]+)" class="dn-quiet-link">([^<]+)</a>', rendered)]


def _row(**changes):
    row = {'title': 'School picnic', 'task': 'Return permission slip',
           'date': '2026-09-10', 'deadline': '2026-09-10',
           'source_email_id': 'picnic-message', 'gmail_id': 'picnic-message',
           'source_subject': 'School picnic information',
           '_ledger_id': 'ledger-1', '_done_url': 'https://dailynest.io/done/action-1'}
    row.update(changes)
    return row


@pytest.mark.parametrize('kind,todo,expected', [
    ('event', False, ['+ Calendar', 'See email', 'Hide']),
    ('action', False, ['+ Calendar', 'See email', 'Hide']),
    ('action', True, ['+ Calendar', 'See email', 'Hide', 'Did it']),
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
    assert '+ Calendar' in links
    calendar = urlparse(links['+ Calendar'])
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
    assert links['See calendar'] == 'https://school.example/calendar'
    assert 'See email' not in links
    assert '/email/' not in links['See calendar']


def test_preview_does_not_offer_dashboard_as_working_hide(sender):
    sender._oneshot_read_only = True
    links = dict(_links(sender._v2_one_brain_row(_row(_ledger_id=''), 'event')))
    assert 'Hide' not in links


def test_missing_source_is_visible_without_a_fake_email_link(sender):
    rendered = sender._v2_one_brain_row(
        _row(gmail_id='', source_email_id='', source_subject=''), 'event')
    assert 'Original email unavailable' in rendered
    assert 'See email' not in dict(_links(rendered))


def test_canonical_source_id_wins_over_stale_gmail_alias(sender):
    row = _row(gmail_id='unrelated-message', source_email_id='actual-message')
    links = dict(_links(sender._v2_one_brain_row(row, 'event')))
    assert urlparse(links['See email']).path == '/email/actual-message'


def test_shared_source_helper_uses_canonical_id_for_legacy_callers(sender):
    row = _row(gmail_id='unrelated-message', source_email_id='actual-message')
    url = sender._v2_source_url(row['gmail_id'], row['source_subject'], item=row)
    assert urlparse(url).path == '/email/actual-message'


def test_missing_source_preserves_disabled_control_with_explanation(sender):
    rendered = sender._v2_one_brain_row(
        _row(gmail_id='', source_email_id='', source_subject=''), 'event')
    assert re.search(r'<span[^>]*aria-disabled="true"[^>]*>See email</span>', rendered)
    assert 'Original email unavailable' in rendered


def test_missing_storage_preserves_disabled_hide_control(sender):
    rendered = sender._v2_one_brain_row(_row(_ledger_id=''), 'event')
    assert re.search(r'<span[^>]*aria-disabled="true"[^>]*>Hide</span>', rendered)
    assert 'Hide unavailable' in rendered


def test_calendar_source_without_url_preserves_honest_disabled_slot(sender):
    rendered = sender._v2_one_brain_row(
        _row(source='school_calendar', source_subject='published school calendar',
             source_url=''), 'event')
    assert re.search(r'<span[^>]*aria-disabled="true"[^>]*>See calendar</span>', rendered)
    assert 'Published calendar unavailable' in rendered
    assert 'See email' not in rendered


def test_unavailable_controls_do_not_count_as_working_actions(sender):
    rendered = sender._v2_one_brain_row(
        _row(_ledger_id='', gmail_id='', source_email_id='', source_subject=''),
        'event')
    assert len(_links(rendered)) == 1
    assert '<!--dn-acts:1-->' in rendered


def test_disabled_controls_remain_muted_without_embedded_styles(sender):
    from bs4 import BeautifulSoup
    rendered = sender._v2_one_brain_row(
        _row(_ledger_id='', gmail_id='', source_email_id='', source_subject=''), 'event')
    controls = BeautifulSoup(rendered, 'html.parser').select('[aria-disabled="true"]')
    assert [control.get_text() for control in controls] == ['See email', 'Hide']
    for control in controls:
        assert 'color:' in control.get('style', '')
        assert control.get('title')
        assert not control.has_attr('href')


def test_all_unavailable_active_row_has_honest_dashboard_escape(sender, monkeypatch):
    import digest_sender
    def unavailable_calendar(*args, **kwargs):
        raise ValueError('Calendar creation failed')
    monkeypatch.setattr(digest_sender, '_gcal_url', unavailable_calendar)
    rendered = sender._v2_one_brain_row(
        _row(_ledger_id='', gmail_id='', source_email_id='', source_subject=''), 'event')
    assert _links(rendered) == [('Open Dashboard', 'https://dailynest.io/dashboard')]
    assert '<!--dn-acts:1-->' in rendered
    assert '+ Calendar</span>' in rendered
    assert 'See email</span>' in rendered
    assert 'Hide</span>' in rendered


@pytest.mark.parametrize('state', ['completed', 'canceled'])
def test_terminal_row_does_not_invent_actions_when_source_is_unavailable(sender, monkeypatch, state):
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: True)
    rendered = sender._v2_one_brain_row(
        _row(_state_status=state, gmail_id='', source_email_id='', source_subject=''), 'event')
    assert _links(rendered) == []
    assert '<!--dn-acts:0-->' in rendered
    assert 'See email</span>' in rendered
    assert 'Hide</span>' not in rendered
    assert 'Open Dashboard' not in rendered
