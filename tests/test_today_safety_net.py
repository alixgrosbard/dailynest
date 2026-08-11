"""Today safety-net (2026-06-04): a stored, ACTIVE, today-dated event or
action must never be missing from Today. Pulls from the durable store, respects
the grade guard, dedups against already-rendered items. Fixes the P.E. Water
Activities regression + wires durable action items into the day-of view.
"""
from digest_sender import DigestSender


class FakeDB:
    def __init__(self, events=None, actions=None, children=None):
        self._e = events or []
        self._a = actions or []
        self._c = children or []

    def get_week_ahead_events(self, uid):
        return self._e

    def get_open_action_items(self, uid):
        return self._a

    def get_user_children(self, uid):
        return self._c


def _ds(events=None, actions=None, children=None):
    s = DigestSender.__new__(DigestSender)
    s.db = FakeDB(events, actions, children)
    s.user_id = 'u1'
    return s


EMPTY = ([], [], [], [], [], [], [])


def test_pe_event_force_added():
    s = _ds(events=[{'event_id': 'x', 'title': 'P.E. Water Activities (1st Grade)',
                     'child_name': 'Jack', 'start_time': '2026-06-04'}],
            children=[{'name': 'Jack', 'grade': 1}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 1
    assert te[0]['child'] == 'Jack'
    assert 'Water Activities' in te[0]['title']


def test_action_force_added_with_action_id():
    s = _ds(actions=[{'item_id': 'a1', 'task': "Pack extra clothes for Jack's water activities",
                      'child_name': 'Jack', 'deadline': '2026-06-04', 'done': 0}],
            children=[{'name': 'Jack', 'grade': 1}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 1
    assert ta[0]['task'].startswith('Pack')
    assert ta[0]['_action_id'] == 'a1'
    assert ta[0]['child'] == 'Jack'


def test_no_duplicate_when_already_rendered():
    ev = {'event_id': 'x', 'title': 'P.E. Water Activities (1st Grade)',
          'child_name': 'Jack', 'start_time': '2026-06-04'}
    s = _ds(events=[ev], children=[{'name': 'Jack', 'grade': 1}])
    existing = [{'title': 'P.E. Water Activities (1st Grade)', 'child': 'Jack',
                 'date': '2026-06-04'}]
    te, ta, n = s._v2_today_safety_net(
        '2026-06-04', existing, [], (existing, [], [], [], [], [], []))
    assert n == 0  # already rendered -> not duplicated


def test_non_today_item_not_added():
    s = _ds(events=[{'event_id': 'x', 'title': 'Future Thing', 'child_name': 'Jack',
                     'start_time': '2026-06-10'}],
            children=[{'name': 'Jack', 'grade': 1}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 0


def test_wrong_grade_event_not_added():
    # The grade guard must still apply: a 5th-grade event for a 1st grader is
    # not force-added.
    s = _ds(events=[{'event_id': 'x', 'title': '5th Grade Celebration',
                     'child_name': 'Jack', 'start_time': '2026-06-04'}],
            children=[{'name': 'Jack', 'grade': 1}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 0


def test_no_db_is_noop():
    s = DigestSender.__new__(DigestSender)
    s.db = None
    s.user_id = None
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 0 and te == [] and ta == []


def test_family_today_event_added():
    s = _ds(events=[{'event_id': 'x', 'title': 'All School Picnic', 'child_name': 'Family',
                     'start_time': '2026-06-04'}],
            children=[{'name': 'Jack', 'grade': 1}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 1 and te[0]['child'] == 'Family'


def test_gradeless_kid_event_not_hidden(monkeypatch):
    # 2026-08-11 incident: francesmfontaine's Carlin has no grade on file.
    # Florie (a sibling) does, so the household grade union is non-empty and
    # the guard runs. Carlin's own "Grades 7-12" tournament was judged
    # against Florie's 4th grade and wrongly hidden, because this call site
    # built kg with `if g:` and never called include_gradeless_kid_names —
    # the fix every OTHER guard call site already got 2026-08-04. With the
    # flag on (as it is in prod), Carlin must fail-open, not hide.
    monkeypatch.setenv('GRADE_GUARD_NAMELIST_FULL', '1')
    s = _ds(events=[{'event_id': 'x', 'title': 'Magnus League Tournament (Grades 7-12)',
                     'child_name': 'Carlin', 'start_time': '2026-06-04'}],
            children=[{'name': 'Florie', 'grade': 4}, {'name': 'Carlin'}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 1
    assert te[0]['child'] == 'Carlin'


def test_gradeless_kid_event_hidden_when_namelist_full_off(monkeypatch):
    # Same setup, flag off: the household-union fallback is the pre-fix,
    # documented behavior, not a bug this call site is responsible for.
    monkeypatch.delenv('GRADE_GUARD_NAMELIST_FULL', raising=False)
    s = _ds(events=[{'event_id': 'x', 'title': 'Magnus League Tournament (Grades 7-12)',
                     'child_name': 'Carlin', 'start_time': '2026-06-04'}],
            children=[{'name': 'Florie', 'grade': 4}, {'name': 'Carlin'}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 0


def test_gradeless_kid_action_not_hidden(monkeypatch):
    # Same incident, action-item side (bettyojones's Mary lost a soccer
    # placement-practice todo the same morning). kg is one shared dict
    # feeding both the event and action guard calls, so this is a coverage
    # check, not a distinct code path.
    monkeypatch.setenv('GRADE_GUARD_NAMELIST_FULL', '1')
    s = _ds(actions=[{'item_id': 'a1', 'task': 'Breck MS Girls Soccer Placement Practice',
                      'child_name': 'Mary', 'deadline': '2026-06-04', 'done': 0}],
            children=[{'name': 'John', 'grade': 0}, {'name': 'Mary'}])
    te, ta, n = s._v2_today_safety_net('2026-06-04', [], [], EMPTY)
    assert n == 1
    assert ta[0]['child'] == 'Mary'
