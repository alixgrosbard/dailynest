"""Quiet-start awareness in the nightly QA report (founder, 2026-08-08).

The incident: amycherie738 received the quiet-start briefing at 8:54 AM,
and that night's spot check still told the founder she "has never gotten a
digest." Root cause: a quiet-start send deliberately writes no
digest_history row, and the report judged "ever received" off
digest_history alone.

Pinned here:
  1. A stale user WITH a quiet_start label never produces the
     "has never gotten a digest" founder action item.
  2. A stale user WITHOUT one still does (the real dark-account signal
     must survive this fix).
  3. The Details staleness line names the quiet-start send for what it is
     instead of "never received one".
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_qa import _founder_action_items, build_qa_report  # noqa: E402


def _report_body(stale_users):
    _subject, body = build_qa_report(
        date_str='2026-08-08', reviewed=[], coverage_findings=[],
        kids_without_camp_count=0,
        token_usage={'input_tokens': 0, 'output_tokens': 0},
        stale_users=stale_users)
    return body


def _action_kinds(stale_users):
    items = _founder_action_items(
        reg_failing=0, novel=[], known=[], cov=[],
        stale_users=stale_users, repair_stats=None)
    return [i['kind'] for i in items]


def test_quiet_start_user_is_not_a_never_gotten_action_item():
    kinds = _action_kinds([
        {'user': 'amycherie738@gmail.com', 'last_sent': None,
         'quiet_start': 'Aug 8'},
    ])
    assert 'never_onboarded' not in kinds


def test_truly_dark_user_still_raises_the_action_item():
    kinds = _action_kinds([
        {'user': 'dark@example.com', 'last_sent': None},
    ])
    assert 'never_onboarded' in kinds


def test_mixed_list_only_flags_the_dark_one():
    items = _founder_action_items(
        reg_failing=0, novel=[], known=[], cov=[],
        stale_users=[
            {'user': 'amycherie738@gmail.com', 'last_sent': None,
             'quiet_start': 'Aug 8'},
            {'user': 'dark@example.com', 'last_sent': None},
        ],
        repair_stats=None)
    never = [i for i in items if i['kind'] == 'never_onboarded']
    assert len(never) == 1
    assert 'dark' in never[0]['text']


def test_details_line_names_the_quiet_start():
    body = _report_body([
        {'user': 'amycherie738@gmail.com', 'last_sent': None,
         'quiet_start': 'Aug 8'},
    ])
    assert 'quiet-start briefing sent Aug 8' in body
    assert 'no full digest yet' in body
    assert 'never received one' not in body


def test_details_line_unchanged_for_truly_dark_user():
    body = _report_body([{'user': 'dark@example.com', 'last_sent': None}])
    assert 'never received one' in body


def test_details_line_unchanged_for_normal_stale_user():
    body = _report_body([{'user': 'stale@example.com', 'last_sent': 'May 29'}])
    assert 'last digest May 29' in body
