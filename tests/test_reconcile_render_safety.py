"""Render + safety-net hooks for Tier B (2026-06-06).

1. _v2_attach_linked_actions_to_events must match related_event_id -> event_id
   FIRST (the stable Tier B link), falling back to the existing title match.
2. _v2_today_safety_net must not re-add a today-deadline durable to-do that is
   already nested under an event (in _attached_actions) — else it double-renders.
"""
from datetime import datetime

from digest_sender import DigestSender


def _s():
    s = DigestSender.__new__(DigestSender)
    return s


def test_attach_matches_related_event_id_before_title():
    s = _s()
    events = [{'title': 'Park Party', 'event_id': 'E1'}]
    # title deliberately does NOT match; only the id link does
    actions = [{'task': 'order cake', 'related_event_id': 'E1'}]
    remaining, evs = s._v2_attach_linked_actions_to_events(actions, events)
    assert remaining == []
    assert (evs[0].get('_attached_actions') or [])[0]['task'] == 'order cake'


def test_attach_still_falls_back_to_title():
    s = _s()
    events = [{'title': 'Spring Concert', 'event_id': 'E9'}]
    actions = [{'task': 'sign form', 'related_event_title': 'Spring Concert'}]
    remaining, evs = s._v2_attach_linked_actions_to_events(actions, events)
    assert remaining == []
    assert (evs[0].get('_attached_actions') or [])[0]['task'] == 'sign form'


class _FakeDB:
    def __init__(self, open_actions):
        self._oa = open_actions
    def get_week_ahead_events(self, uid):
        return []
    def get_open_action_items(self, uid):
        return list(self._oa)
    def get_blocked_senders(self, uid):
        return []
    def get_blocked_domains(self, uid):
        return []
    def get_user_children(self, uid):
        return []


def test_safety_net_skips_already_nested_today_todo():
    today = datetime.now().strftime('%Y-%m-%d')
    s = _s()
    s.user_id = 'u'
    todo = {'task': 'Pay deposit', 'deadline': today, 'child_name': 'Benny', 'item_id': 'A1'}
    s.db = _FakeDB([dict(todo)])
    # event carrying that same to-do nested under it, present in rendered_lists.
    # _apply_nest stamps `child` on the nested dict (mirrored here) so the safety
    # net's _key (which reads `child`) matches the standalone candidate.
    nested = dict(todo)
    nested['child'] = 'Benny'
    ev = {'title': 'Benny Party', 'date': today, 'child': 'Benny',
          '_attached_actions': [nested]}
    today_events = [ev]
    today_actions = []
    rendered_lists = (today_events, today_actions, [], [], [], [], [])
    te, ta, added = s._v2_today_safety_net(today, today_events, today_actions, rendered_lists)
    assert added == 0          # the nested to-do is NOT re-added standalone
    assert ta == []


def test_safety_net_still_adds_a_genuinely_missing_today_todo():
    today = datetime.now().strftime('%Y-%m-%d')
    s = _s()
    s.user_id = 'u'
    s.db = _FakeDB([{'task': 'Bring permission slip', 'deadline': today,
                     'child_name': 'Benny', 'item_id': 'A2'}])
    today_events = []
    today_actions = []
    rendered_lists = (today_events, today_actions, [], [], [], [], [])
    te, ta, added = s._v2_today_safety_net(today, today_events, today_actions, rendered_lists)
    assert added == 1          # not nested anywhere -> safety net still catches it
