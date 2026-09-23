"""CHECK_ROW_EVIDENCE — the second reader sees the row's own evidence.

The rubric check judged every row from {title, child, date} alone, so an
adult ask with a kid-adjacent cleaned title ("Volunteer at Field Day")
was unanswerable — the Ashley class. ON, each payload row also carries
its description and the sender's verbatim source_subject, and the prompt
says to trust the sender's words over the cleaned title. OFF must be
byte-identical: same payload keys, same prompt.
"""
import json
import os
import re
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


KIDS = [{'name': 'Cody', 'grade': '3', 'school': 'PS 87'}]

PARSED = {
    'summary': 'One thing today.',
    'events': [{
        'title': 'Volunteer at Field Day',
        'date': '2026-08-27', 'time': '', 'child': 'Cody',
        'description': 'Shifts run 9-12; bring work gloves.',
        'source_subject': 'Adult volunteers needed — Parks stewardship',
    }],
    'action_items': [{
        'task': 'Sign permission slip',
        'deadline': '2026-08-28', 'child': 'Cody', 'urgency': 'high',
        'description': '',
        'source_subject': 'PS 87: field trip forms due Friday',
    }],
}


class _Capture:
    """Anthropic-shaped client that records the prompt and returns a
    clean verdict."""

    def __init__(self):
        self.prompts = []
        self.messages = self

    def create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        block = MagicMock()
        block.type = 'text'
        block.text = '{"flag": []}'
        resp = MagicMock()
        resp.content = [block]
        return resp


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    monkeypatch.delenv('CHECK_ROW_EVIDENCE', raising=False)
    monkeypatch.delenv('CHECK_RUBRIC_ENABLED', raising=False)


def _run(force_rubric=True):
    client = _Capture()
    flags = oneshot_digest.run_check(
        PARSED, KIDS, '2026-08-26', client, 'claude-sonnet-4-6',
        user_id='u1', force_rubric=force_rubric)
    assert flags == []
    assert len(client.prompts) == 1
    return client.prompts[0]


def _payload(prompt):
    return json.loads(prompt[prompt.index('{"summary"'):])


def test_flag_default_off():
    assert oneshot_digest.check_row_evidence_enabled() is False


def test_checker_source_excerpt_uses_matching_writer_window(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    source = {
        'gmail_id': 'mail-tail', 'subject': 'Tail notice',
        'body': 'preface ' * 600 + 'UNIQUE_CHECK_TAIL_7q',
    }
    parsed = {
        'summary': '', 'events': [],
        'action_items': [{'task': 'UNIQUE_CHECK_TAIL_7q',
                          'deadline': '2026-09-30',
                          'source_subject': 'Tail notice'}],
    }
    legacy = _Capture()
    assert oneshot_digest.run_check(
        parsed, KIDS, '2026-09-22', legacy, 'model',
        force_rubric=True, emails=[source], one_brain=False) == []
    assert 'UNIQUE_CHECK_TAIL_7q' not in _payload(legacy.prompts[0])[
        'action_items'][0]['source_excerpt']

    expanded = _Capture()
    assert oneshot_digest.run_check(
        parsed, KIDS, '2026-09-22', expanded, 'model',
        force_rubric=True, emails=[source], one_brain=True) == []
    assert 'UNIQUE_CHECK_TAIL_7q' in _payload(expanded.prompts[0])[
        'action_items'][0]['source_excerpt']


def test_off_payload_and_prompt_unchanged(monkeypatch):
    prompt = _run()
    payload = _payload(prompt)
    assert set(payload['events'][0]) == {'idx', 'title', 'child', 'date'}
    assert set(payload['action_items'][0]) == {
        'idx', 'task', 'child', 'deadline'}
    assert 'source_subject' not in prompt
    assert "sender's own" not in prompt


def test_on_rows_carry_description_and_source_subject(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    prompt = _run()
    payload = _payload(prompt)
    ev = payload['events'][0]
    assert ev['description'] == 'Shifts run 9-12; bring work gloves.'
    assert ev['source_subject'] == (
        'Adult volunteers needed — Parks stewardship')
    # Empty description is omitted, not sent as ''.
    act = payload['action_items'][0]
    assert 'description' not in act
    assert act['source_subject'] == 'PS 87: field trip forms due Friday'
    # And the prompt tells the checker whose words these are.
    assert "sender's own" in prompt
    assert 'trust them' in prompt


def test_on_off_prompts_identical_except_evidence(monkeypatch):
    off = _run()
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    on = _run()
    # Strip the one added rule sentence and the added payload fields;
    # what remains must be the OFF prompt exactly.
    on = on.replace(
        "Each row's `source_subject` is the sender's own subject line, "
        "verbatim, and `description` is the detail text the parent will "
        "read. When they contradict the title, trust them — a cleaned "
        "title can read kid-related while the sender's own words show "
        "an adult ask, a promotion, or a different kid.\n", '')
    on_head = on[:on.index('{"summary"')]
    off_head = off[:off.index('{"summary"')]
    assert on_head == off_head


def test_on_truncates_long_fields(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    fat = {
        'summary': '',
        'events': [{'title': 'T', 'date': None, 'child': 'Cody',
                    'description': 'd' * 500,
                    'source_subject': 's' * 500}],
        'action_items': [],
    }
    client = _Capture()
    oneshot_digest.run_check(fat, KIDS, '2026-08-26', client,
                             'claude-sonnet-4-6', force_rubric=True)
    payload = _payload(client.prompts[0])
    assert len(payload['events'][0]['description']) == 200
    assert len(payload['events'][0]['source_subject']) == 140


def test_legacy_non_rubric_path_untouched(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    prompt = _run(force_rubric=False)
    payload = _payload(prompt)
    assert set(payload['events'][0]) == {'title', 'child', 'date'}
    assert "sender's own" not in prompt
