"""COMMUNITY_NEWS_DEADLINE_GUARD — a general-audience town/community news
bulletin must not mint a personal deadlined action item (Roadmap: "General
news/community bulletins mint personal deadlined action items (news headline
became a 'Due tomorrow' text)").

THE CLASS (real production specimens, sender news@piedmontexedra.com, a town
community newsletter, subject "Headlines from the Piedmont Exedra", account
lcfreeman@gmail.com, extracted into action_items on 2026-08-08):
  - task: "Review Civic Center/Havens travel routes and plan for new traffic
    patterns before school starts Aug 10", deadline: 2026-08-10 — an FYI news
    item minted as a task with an invented deadline.
  - task: "Submit online audition materials for PMS (Frozen JR) and/or PHS
    (The Music Man) if child is interested — due in September", deadline:
    2026-08-12 — general-audience opportunity, soft "if interested" framing,
    deadline invented (doesn't even match the stated "due in September").
  - task: "Contact Cub Scout Program Coordinator Eris Turner ... if you have
    questions about any Pack Join Night or want to enroll your child (grades
    K-5)", deadline: 2026-08-12 — same soft-invitation shape.

One flag, two layers: prompt rule 2o (awareness vs obligation + same-topic
deadline requirement) + the deterministic post-extraction backstop
(apply_community_news_deadline_guard, content-only — no sender/domain list,
so a hardcoded newsletter name never becomes the fix). Pinned here: the two
soft-language specimens (guard nulls their invented deadlines), the FYI-only
specimen (deterministic guard has no signal to act on — prompt-only, real
model verification required), a real per-topic due date is left alone, and
OFF = byte-identical at parse_emails.
"""
import json
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
from claude_parser import (
    ClaudeParser,
    _COMMUNITY_NEWS_RULE_2O,
    _SOFT_OPTIONAL_LANGUAGE_RE,
    apply_community_news_deadline_guard,
)

FLAG = 'COMMUNITY_NEWS_DEADLINE_GUARD'

PIEDMONT_EXEDRA_EMAIL = {
    'id': 'g-exedra-1',
    'threadId': 't-exedra',
    'sender': 'Piedmont Exedra <news@piedmontexedra.com>',
    'subject': 'Headlines from the Piedmont Exedra',
    'body': (
        'Civic Center and Havens travel routes will see new traffic patterns '
        'before school starts Aug 10.\n\n'
        'Auditions: Piedmont Middle School will stage Frozen JR and Piedmont '
        'High School will stage The Music Man this fall. Submit online '
        'audition materials if your child is interested -- materials are due '
        'in September.\n\n'
        'Cub Scout Pack 1 Join Night is coming up. Contact Program '
        'Coordinator Eris Turner if you have questions about the Pack Join '
        'Night or want to enroll your child (grades K-5).'
    ),
    'date': 'Sat, 08 Aug 2026 07:00:00 -0700',
}

AUDITION_TASK = (
    'Submit online audition materials for PMS (Frozen JR) and/or PHS '
    '(The Music Man) if child is interested -- due in September'
)
SCOUT_TASK = (
    'Contact Cub Scout Program Coordinator Eris Turner if you have '
    'questions about any Pack Join Night or want to enroll your child '
    '(grades K-5)'
)
TRAFFIC_TASK = (
    'Review Civic Center/Havens travel routes and plan for new traffic '
    'patterns before school starts Aug 10'
)


def _results(actions):
    return {'events': [], 'action_items': list(actions),
            'schedule_changes': [], 'items_to_bring': []}


def _action(task, deadline, gid='g-exedra-1', description=''):
    return {'task': task, 'deadline': deadline, 'urgency': 'high',
            'child': 'Family', 'gmail_id': gid, 'description': description}


# --------------------------- the comparator pieces --------------------------

def test_soft_language_regex_matches_both_real_specimens():
    assert _SOFT_OPTIONAL_LANGUAGE_RE.search(AUDITION_TASK)
    assert _SOFT_OPTIONAL_LANGUAGE_RE.search(SCOUT_TASK)


def test_soft_language_regex_does_not_match_the_fyi_specimen():
    # No soft-invitation marker here — this is the class the deterministic
    # backstop cannot reach; only the prompt-level fix (rule 2o part a) can.
    assert not _SOFT_OPTIONAL_LANGUAGE_RE.search(TRAFFIC_TASK)


def test_soft_language_regex_does_not_false_positive_on_real_obligations():
    for real_task in (
            "Sign Jack's field trip permission slip",
            "Submit Lyla's Pre-K registration deposit",
            "Pay the swim team registration fee",
            "RSVP yes/no to Areef's birthday party",
    ):
        assert not _SOFT_OPTIONAL_LANGUAGE_RE.search(real_task), real_task


# --------------------------- the backstop pass -------------------------------

def test_guard_nulls_the_audition_deadline():
    res = _results([_action(AUDITION_TASK, '2026-08-12')])
    assert apply_community_news_deadline_guard(res) == 1
    it = res['action_items'][0]
    assert it['deadline'] is None
    assert it['_community_news_demoted_from'] == '2026-08-12'
    # THE DEADLINE-STRIP INVARIANT: an undated action only renders if
    # parent_actionable is forced to 1 alongside the null.
    assert it['parent_actionable'] == 1


def test_guard_nulls_the_scout_deadline():
    res = _results([_action(SCOUT_TASK, '2026-08-12', gid='g-exedra-2')])
    assert apply_community_news_deadline_guard(res) == 1
    assert res['action_items'][0]['deadline'] is None


def test_guard_handles_both_specimens_in_one_pass():
    res = _results([
        _action(AUDITION_TASK, '2026-08-12', gid='g-1'),
        _action(SCOUT_TASK, '2026-08-12', gid='g-2'),
    ])
    assert apply_community_news_deadline_guard(res) == 2
    assert all(a['deadline'] is None for a in res['action_items'])


def test_guard_cannot_reach_the_fyi_specimen():
    # Pinned honestly: the deterministic backstop has no signal on a flat
    # FYI item with an invented deadline and no soft-invitation language.
    # This class needs the prompt fix (rule 2o part a) + real-model bench.
    res = _results([_action(TRAFFIC_TASK, '2026-08-10')])
    assert apply_community_news_deadline_guard(res) == 0
    assert res['action_items'][0]['deadline'] == '2026-08-10'


def test_guard_leaves_real_obligation_deadlines_alone():
    res = _results([_action("Sign Jack's field trip permission slip",
                             '2026-08-15')])
    assert apply_community_news_deadline_guard(res) == 0
    assert res['action_items'][0]['deadline'] == '2026-08-15'


def test_guard_checks_description_too():
    res = _results([_action('Submit audition materials for the fall musical',
                             '2026-08-12',
                             description='If your child is interested, '
                                         'materials are due in September.')])
    assert apply_community_news_deadline_guard(res) == 1
    assert res['action_items'][0]['deadline'] is None


def test_guard_noop_when_no_deadline():
    res = _results([_action(AUDITION_TASK, None)])
    assert apply_community_news_deadline_guard(res) == 0


def test_guard_fail_open_on_malformed_rows():
    res = _results([None, 'junk', _action(AUDITION_TASK, '2026-08-12')])
    assert apply_community_news_deadline_guard(res) == 1


def test_guard_skips_items_to_bring():
    res = _results([])
    res['items_to_bring'] = [{'item': 'Audition headshot',
                              'date_needed': '2026-08-12',
                              'gmail_id': 'g-exedra-1'}]
    assert apply_community_news_deadline_guard(res) == 0
    assert res['items_to_bring'][0]['date_needed'] == '2026-08-12'


# ------------------------------ the prompt -----------------------------------

class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self, payload=None):
        text = json.dumps(payload if payload is not None else {
            'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []})
        self.content = [types.SimpleNamespace(text=text)]


def _parser(monkeypatch, payload=None):
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            prompt = kwargs['messages'][0]['content']
            captured.setdefault('prompts', []).append(prompt)
            if payload is not None and 'EMAILS TO ANALYZE' in prompt:
                return _FakeResp(payload)
            return _FakeResp()

    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    p = ClaudeParser(user_name='Lauren', known_children=[{'name': 'Ella'}],
                     user_email='lauren@example.com',
                     timezone='America/Los_Angeles')
    p.client = types.SimpleNamespace(messages=_FakeMessages())
    return p, captured


def test_flag_off_prompt_has_no_rule_2o(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    p, cap = _parser(monkeypatch)
    p._parse_batch([dict(PIEDMONT_EXEDRA_EMAIL)])
    assert '2o. COMMUNITY / TOWN NEWS BULLETINS' not in cap['prompts'][0]


def test_flag_on_is_exactly_the_off_prompt_plus_rule_2o(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    p, cap = _parser(monkeypatch)
    p._parse_batch([dict(PIEDMONT_EXEDRA_EMAIL)])
    off = cap['prompts'][0]
    monkeypatch.setenv(FLAG, '1')
    p2, cap2 = _parser(monkeypatch)
    p2._parse_batch([dict(PIEDMONT_EXEDRA_EMAIL)])
    on = cap2['prompts'][0]
    assert _COMMUNITY_NEWS_RULE_2O in on
    assert off != on
    assert on.replace(_COMMUNITY_NEWS_RULE_2O, '', 1) == off


def test_rule_2o_names_the_vocab_both_ways(monkeypatch):
    low = ' '.join(_COMMUNITY_NEWS_RULE_2O.lower().split())
    for phrase in ('awareness', 'obligation', 'if your child is interested',
                   'if you have questions', 'deadline stays null',
                   'do not transfer between topics', 'nothing is owed'):
        assert phrase in low, f'rule 2o must name {phrase!r}'


def test_flag_reads_env_at_call_time(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    assert claude_parser._community_news_deadline_guard_enabled() is False
    monkeypatch.setenv(FLAG, 'garbage')
    assert claude_parser._community_news_deadline_guard_enabled() is False
    monkeypatch.setenv(FLAG, 'on')
    assert claude_parser._community_news_deadline_guard_enabled() is True


# --------------------- end to end at parse_emails ----------------------------

# Run-time future deadlines: the original pinned '2026-08-12' rotted when
# the calendar passed it (past-deadline rows are dropped upstream of the
# guard, so both entry-point tests went red on 2026-08-13+ — the M3
# time-bomb fixture class, not a guard regression).
from datetime import date as _date, timedelta as _td
INVENTED_DL = (_date.today() + _td(days=9)).isoformat()
REAL_DL = (_date.today() + _td(days=12)).isoformat()

MODEL_PAYLOAD = {
    'events': [], 'schedule_changes': [], 'items_to_bring': [],
    'entities': [], 'class_life': [], 'media_links': [],
    'notable_announcements': [], 'kid_profile_signals': [],
    'action_items': [
        {'task': AUDITION_TASK, 'deadline': INVENTED_DL, 'urgency': 'high',
         'child': 'Family', 'item_type': 'form', 'source_email_num': 1},
        {'task': SCOUT_TASK, 'deadline': INVENTED_DL, 'urgency': 'high',
         'child': 'Family', 'item_type': 'form', 'source_email_num': 1},
    ],
}


def _parse_exedra(monkeypatch):
    p, _ = _parser(monkeypatch, payload=MODEL_PAYLOAD)
    return p.parse_emails([dict(PIEDMONT_EXEDRA_EMAIL)])


def test_entry_point_off_is_byte_identical(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    out = _parse_exedra(monkeypatch)
    acts = out['action_items']
    assert len(acts) == 2
    deadlines = {a['task']: a['deadline'] for a in acts}
    assert deadlines[AUDITION_TASK] == INVENTED_DL   # today's defect, pinned
    assert deadlines[SCOUT_TASK] == INVENTED_DL


def test_entry_point_on_nulls_both_invented_deadlines(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    out = _parse_exedra(monkeypatch)
    acts = out['action_items']
    assert len(acts) == 2, 'both items must SURVIVE, undated'
    for a in acts:
        assert a['deadline'] is None
        assert a['parent_actionable'] == 1


def test_entry_point_on_keeps_a_real_per_topic_deadline(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    payload = dict(MODEL_PAYLOAD)
    payload['action_items'] = [{
        'task': "Sign Jack's field trip permission slip",
        'deadline': REAL_DL, 'urgency': 'high', 'child': 'Jack',
        'item_type': 'form', 'source_email_num': 1}]
    p, _ = _parser(monkeypatch, payload=payload)
    out = p.parse_emails([dict(PIEDMONT_EXEDRA_EMAIL)])
    assert out['action_items'][0]['deadline'] == REAL_DL
