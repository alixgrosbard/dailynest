"""Newsletter paragraphs must not become to-dos, and one real-world thing
is one row (anchor: OWSC July Newsletter showing twice, Aug 15 review).

Three layers, all offline:
  1. Prompt rules 4 and 6 in build_oneshot_prompt say it explicitly.
  2. The check rubric (CHECK_RUBRIC_ENABLED) has a `newsletter_prose`
     class whose action is HIDE — recoverable via the Hidden footer,
     never an undate-and-keep of a fake task.
  3. Hides and folds resolve by ROW INDEX, so duplicate twins that share
     a title never both vanish, and a fold that would remove the last
     copy is refused.
"""

import json
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


CHILDREN = [
    {'name': 'Jack', 'nicknames': [], 'school': 'PS 87', 'grade': '1st'},
    {'name': 'Lucie', 'nicknames': [], 'school': 'PS 87', 'grade': 'Pre-K'},
]


def _mock_client(reply_text):
    client = MagicMock()
    block = MagicMock()
    block.text = reply_text
    resp = MagicMock()
    resp.content = [block]
    resp.usage.input_tokens = 500
    resp.usage.output_tokens = 100
    client.messages.create.return_value = resp
    return client


# --------------------------------------------------------------------------
# 1. Prompt rules
# --------------------------------------------------------------------------

def test_prompt_rule4_newsletter_prose_is_not_a_todo():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-16')
    flat = ' '.join(prompt.split())
    assert 'Newsletter recap prose' in flat
    assert 'never becomes a to-do' in flat
    # The ask vocabulary stays: a real RSVP/pay/sign line IS a to-do.
    assert 'RSVP, sign, pay, bring' in flat
    # Lauren 2026-08-25: a family/season balance figure is a statement.
    assert 'balance statement with no pay-by or add-funds ask' in flat


def test_prompt_rule6_one_row_even_within_one_email():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-16')
    flat = ' '.join(prompt.split())
    assert 'one newsletter naming the same picnic twice is still ONE picnic' \
        in flat


def test_prompt_rule_block_stays_under_cap():
    """The additions fold into rules 4 and 6 — the brief stays a brief.
    Calendar strip is data, same as MEMORY. Instruction-block ceiling
    is 110 (four miss-class sentences folded into rules 1/2/8)."""
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-16',
        remember_block='MEMORY:\n(none)\n\n')
    rules = prompt.split('MEMORY:')[0]
    if 'CALENDAR (weekday=date)' in rules:
        before, after = rules.split('CALENDAR (weekday=date)', 1)
        cut = after.find('Read every email')
        after = after[cut:] if cut >= 0 else ''
        rules = before + after
    # Count RULE lines, not the trailing blanks that separate the block
    # from MEMORY. The block ends '\n\n', so the raw split has always
    # carried two empty strings that are not instructions; with the block
    # at 108 real lines that artefact alone tripped the guard. Stripping
    # them measures the thing this cap is named for, and keeps the ceiling
    # where it is rather than raising it -- 110 real rule lines still fail.
    rule_lines = rules.rstrip('\n').split('\n')
    assert len(rule_lines) < 110, (
        f'instruction block is {len(rule_lines)} lines. This cap exists to '
        f'stop rulebook bloat -- trim a rule, do not raise the number.')
    assert '13.' not in prompt.split('EMAILS')[0]


# --------------------------------------------------------------------------
# 2. Rubric class → action mapping
# --------------------------------------------------------------------------

def test_newsletter_prose_action_is_hide_not_undate():
    assert oneshot_digest.CHECK_ACTIONS['newsletter_prose'] == 'hide'
    # And a hide is 'fixable' — never a send-hold on its own.
    assert oneshot_digest.CHECK_SEVERITY['hide'] == 'fixable'


def test_rubric_prompt_teaches_the_class(monkeypatch):
    monkeypatch.setenv('CHECK_RUBRIC_ENABLED', '1')
    client = _mock_client(json.dumps({'flag': []}))
    parsed = {'summary': '', 'events': [], 'action_items': []}
    oneshot_digest.run_check(parsed, CHILDREN, '2026-08-16', client,
                             'claude-sonnet-4-6', user_id='u1')
    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'newsletter_prose' in prompt
    assert 'not date_suspect' in prompt
    # date_suspect is fenced to real items so prose cannot be undated-kept.
    assert 'REAL event or task' in prompt
    assert 'account-balance or remaining-' in prompt
    assert 'Pay by DATE still is a to-do' in prompt


def test_general_ask_is_a_recoverable_hide_the_school_guard_allows(monkeypatch):
    # Alix 2026-10-05: "If it's a general ask or soft reminder, it's not a
    # to do task." Judged by the AI from the email, not a word list; a
    # school's own reminder may leave To do (one tap back).
    assert oneshot_digest.CHECK_ACTIONS['general_ask'] == 'hide'
    assert 'general_ask' in oneshot_digest.SCHOOL_HIDE_OK_CLASSES
    monkeypatch.setenv('CHECK_RUBRIC_ENABLED', '1')
    client = _mock_client(json.dumps({'flag': []}))
    parsed = {'summary': '', 'events': [], 'action_items': []}
    oneshot_digest.run_check(parsed, CHILDREN, '2026-08-16', client,
                             'claude-sonnet-4-6', user_id='u1')
    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'general_ask' in prompt
    assert 'not a word' in prompt
    assert 'A real ask stays' in prompt


def test_prompt_rule4_states_the_principle_not_a_word_list():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-16')
    flat = ' '.join(prompt.split())
    assert 'one specific thing THIS family must do, with a finish line' in flat
    assert 'general ask to all families' in flat


def test_legacy_prompt_unchanged_when_rubric_off(monkeypatch):
    monkeypatch.delenv('CHECK_RUBRIC_ENABLED', raising=False)
    client = _mock_client(json.dumps({'flag': []}))
    parsed = {'summary': '', 'events': [], 'action_items': []}
    oneshot_digest.run_check(parsed, CHILDREN, '2026-08-16', client,
                             'claude-sonnet-4-6', user_id='u1')
    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'newsletter_prose' not in prompt


# --------------------------------------------------------------------------
# 3. End-to-end: flag parse → apply → persist
# --------------------------------------------------------------------------

def _run_check_with(monkeypatch, parsed, flag_items):
    monkeypatch.setenv('CHECK_RUBRIC_ENABLED', '1')
    client = _mock_client(json.dumps({'flag': flag_items}))
    return oneshot_digest.run_check(parsed, CHILDREN, '2026-08-16', client,
                                    'claude-sonnet-4-6', user_id='u1')


def test_newsletter_prose_hides_exact_row_and_keeps_date(monkeypatch):
    """The junk row is HIDDEN (recoverable), with its date intact — we do
    not strip the date and keep a fake task."""
    parsed = {
        'summary': '',
        'events': [],
        'action_items': [
            {'task': 'Pay the OWSC session 2 balance', 'deadline': '2026-08-20',
             'child': 'Jack', 'urgency': 'high'},
            {'task': 'Enjoy the color war recap and photos',
             'deadline': '2026-08-20', 'child': 'Jack', 'urgency': 'low'},
        ],
    }
    flags = _run_check_with(monkeypatch, parsed, [
        {'kind': 'action', 'idx': 1,
         'title': 'Enjoy the color war recap and photos',
         'cls': 'newsletter_prose', 'reason': 'newsletter recap paragraph'},
    ])
    assert flags and flags[0]['action'] == 'hide'
    applied = oneshot_digest.apply_check_actions(parsed, flags)
    assert applied == {'hide': 1}
    real, junk = parsed['action_items']
    assert not real.get('_check_hidden')
    assert junk.get('_check_hidden')
    # Hidden, not undated: the row keeps its date on the way to the footer.
    assert junk['deadline'] == '2026-08-20'
    assert oneshot_digest._row_is_hidden(junk, 'action', flags)
    assert not oneshot_digest._row_is_hidden(real, 'action', flags)


def test_owsc_twin_folds_to_one_row(monkeypatch):
    """The anchor: one newsletter names the same picnic twice → two event
    rows. The duplicate fold hides exactly one; a survivor always renders."""
    parsed = {
        'summary': '',
        'events': [
            {'title': 'OWSC Family Picnic', 'date': '2026-08-22',
             'child': 'Jack'},
            {'title': 'OWSC Family Picnic', 'date': '2026-08-22',
             'child': 'Jack'},
        ],
        'action_items': [],
    }
    flags = _run_check_with(monkeypatch, parsed, [
        {'kind': 'event', 'idx': 1, 'title': 'OWSC Family Picnic',
         'cls': 'duplicate', 'reason': 'same picnic named twice',
         'keep': 'OWSC Family Picnic'},
    ])
    applied = oneshot_digest.apply_check_actions(parsed, flags)
    assert applied == {'fold': 1}
    hidden = [e for e in parsed['events'] if e.get('_check_hidden')]
    visible = [e for e in parsed['events']
               if not oneshot_digest._row_is_hidden(e, 'event', flags)]
    assert len(hidden) == 1
    assert len(visible) == 1  # twins never both vanish


def test_fold_refuses_to_remove_last_copy(monkeypatch):
    """Both twins flagged as duplicates of each other: the second fold is
    refused so the event cannot disappear entirely."""
    parsed = {
        'summary': '',
        'events': [
            {'title': 'OWSC Family Picnic', 'date': '2026-08-22',
             'child': 'Jack'},
            {'title': 'OWSC Family Picnic', 'date': '2026-08-22',
             'child': 'Jack'},
        ],
        'action_items': [],
    }
    flags = _run_check_with(monkeypatch, parsed, [
        {'kind': 'event', 'idx': 0, 'title': 'OWSC Family Picnic',
         'cls': 'duplicate', 'reason': 'dup', 'keep': 'OWSC Family Picnic'},
        {'kind': 'event', 'idx': 1, 'title': 'OWSC Family Picnic',
         'cls': 'duplicate', 'reason': 'dup', 'keep': 'OWSC Family Picnic'},
    ])
    applied = oneshot_digest.apply_check_actions(parsed, flags)
    assert applied == {'fold': 1}
    visible = [e for e in parsed['events']
               if not oneshot_digest._row_is_hidden(e, 'event', flags)]
    assert len(visible) == 1


def test_persist_routes_newsletter_prose_to_hidden_footer(monkeypatch):
    """The hidden row is STORED and marked hidden (Hidden footer, one tap
    back) — never silently deleted."""
    parsed = {
        'summary': '',
        'events': [],
        'action_items': [
            {'task': 'Enjoy the color war recap and photos',
             'deadline': '2026-08-20', 'child': 'Jack', 'urgency': 'low',
             'source_subject': 'OWSC July Newsletter', 'gmail_id': 'g1',
             'description': '', 'parent_actionable': 1,
             '_check_hidden': 'newsletter recap paragraph'},
        ],
    }
    db = MagicMock()
    db.add_action_item.return_value = 'a-123'
    db.is_action_done.return_value = False
    db.is_action_dismissed.return_value = False
    out = oneshot_digest.persist_parsed(
        db, 'u1', parsed, 'https://dailynest.io', hide_flags=[])
    db.add_action_item.assert_called_once()          # stored, not dropped
    db.mark_action_hidden.assert_called_once_with('u1', 'a-123',
                                                  'oneshot_check')
    assert out['action_items'] == []                 # not rendered
    assert ('action', 'a-123', 'Enjoy the color war recap and photos') in (
        out.get('_hidden_by_check') or [])


def test_account_balance_statement_hides_and_pay_by_stays(monkeypatch):
    """Lauren 2026-08-25: 'Family/season account balance is ($371.00)'
    is a statement. Check hides it recoverably. 'Pay the session
    balance' in the same letter stays — that is a real ask."""
    parsed = {
        'summary': '',
        'events': [],
        'action_items': [
            {'task': 'Pay the OWSC session 2 balance', 'deadline': '2026-08-20',
             'child': 'Jack', 'urgency': 'high'},
            {'task': 'Family/season account balance is ($371.00)',
             'deadline': None, 'child': 'Family', 'urgency': 'low'},
        ],
    }
    flags = _run_check_with(monkeypatch, parsed, [
        {'kind': 'action', 'idx': 1,
         'title': 'Family/season account balance is ($371.00)',
         'cls': 'newsletter_prose',
         'reason': 'account balance statement, no pay ask'},
    ])
    assert flags and flags[0]['action'] == 'hide'
    applied = oneshot_digest.apply_check_actions(parsed, flags)
    assert applied == {'hide': 1}
    pay, statement = parsed['action_items']
    assert not pay.get('_check_hidden')
    assert statement.get('_check_hidden')
    assert oneshot_digest._row_is_hidden(statement, 'action', flags)
    assert not oneshot_digest._row_is_hidden(pay, 'action', flags)


def test_verdict_stays_fixable_for_newsletter_prose(monkeypatch):
    parsed = {'summary': '', 'events': [],
              'action_items': [{'task': 'Enjoy the recap', 'deadline': None,
                                'child': 'Jack', 'urgency': 'low'}]}
    flags = _run_check_with(monkeypatch, parsed, [
        {'kind': 'action', 'idx': 0, 'title': 'Enjoy the recap',
         'cls': 'newsletter_prose', 'reason': 'prose'},
    ])
    assert flags[0]['severity'] == 'fixable'


def test_general_ask_can_hide_a_todo_but_never_an_event():
    # PM review of PR 587, 2026-10-05: the class is a judgement about a
    # to-do. A hide finding is resolved by index into whichever list the
    # checker named, so without this fence a school's own picture day
    # could leave the letter as a "general ask".
    parsed = {
        'events': [{'title': 'Picture day', 'date': '2026-10-09',
                    'description': 'Smile! Wear something nice.'}],
        'action_items': [{'task': 'Remember hats on sunny days',
                          'description': 'A reminder to all families.'}],
    }
    flags = [
        {'class': 'general_ask', 'action': 'hide', 'kind': 'event', 'idx': 0,
         'reason': 'soft reminder'},
        {'class': 'general_ask', 'action': 'hide', 'kind': 'action', 'idx': 0,
         'reason': 'general ask to all families'},
    ]
    acted = oneshot_digest.apply_check_actions(parsed, flags)
    assert acted.get('hide') == 1
    assert not parsed['events'][0].get('_check_hidden')
    assert parsed['action_items'][0].get('_check_hidden')
