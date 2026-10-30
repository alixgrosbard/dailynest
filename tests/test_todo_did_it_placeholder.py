"""A to-do row in a preview or shadow letter keeps the real letter's control
order. With no persisted row there is no /done link, so "Did it" renders as
the same grey, inert span Hide uses; it is never an invented link."""
import html
import re

import pytest

from digest_sender import DigestSender


@pytest.fixture
def sender(monkeypatch):
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED', '0')
    monkeypatch.setenv('SECRET_KEY', 'did-it-placeholder-test-secret')
    return DigestSender(None, 'https://dailynest.io', None, user_id='parent-1')


def _row(**changes):
    row = {'task': 'Return permission slip', 'deadline': '2026-09-10',
           'source_email_id': 'slip-message', 'gmail_id': 'slip-message',
           'source_subject': 'Permission slip', '_ledger_id': 'ledger-1'}
    row.update(changes)
    return row


def _controls(rendered):
    """Labels of every control in order, link or inert span."""
    return [html.unescape(label) for label in re.findall(
        r'(?:class="dn-(?:quiet-link|cal-link|did-it)">|aria-disabled="true"[^>]*>)'
        r'([^<]+)</', rendered)]


def test_todo_without_done_url_shows_grey_did_it_beside_calendar(sender):
    # Did it sits next to +Calendar since the 2026-10-29 button redesign.
    rendered = sender._v2_one_brain_row(_row(), 'action', todo=True)
    assert _controls(rendered) == ['+Calendar', 'Did it', 'See email', 'Hide']
    assert re.search(
        r'<span aria-disabled="true"[^>]*title="Did it unavailable">Did it</span>',
        rendered)
    assert '/done' not in rendered


def test_inert_did_it_does_not_count_as_a_working_action(sender):
    rendered = sender._v2_one_brain_row(_row(), 'action', todo=True)
    # +Calendar, See email, Hide work; the grey Did it does not.
    assert '<!--dn-acts:3-->' in rendered


def test_todo_with_done_url_keeps_the_real_link_once(sender):
    url = 'https://dailynest.io/done/action-1'
    rendered = sender._v2_one_brain_row(
        _row(_done_url=url), 'action', todo=True)
    assert _controls(rendered) == ['+Calendar', 'Did it \u2713', 'See email', 'Hide']
    assert rendered.count(url) == 1
    assert rendered.count('Did it') == 1
    assert 'Did it unavailable' not in rendered
    assert '<!--dn-acts:4-->' in rendered


def test_hash_done_url_is_treated_as_missing(sender):
    rendered = sender._v2_one_brain_row(_row(_done_url='#'), 'action', todo=True)
    assert 'Did it unavailable' in rendered
    assert 'href="#"' not in rendered


@pytest.mark.parametrize('kind,todo', [('event', False), ('action', False)])
def test_non_todo_rows_get_no_did_it(sender, kind, todo):
    rendered = sender._v2_one_brain_row(
        _row(title='School picnic', date='2026-09-10'), kind, todo=todo)
    assert 'Did it' not in rendered


@pytest.mark.parametrize('state', ['completed', 'canceled'])
def test_terminal_todo_gets_no_did_it(sender, monkeypatch, state):
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: True)
    rendered = sender._v2_one_brain_row(
        _row(_state_status=state), 'action', todo=True)
    assert 'Did it' not in rendered
