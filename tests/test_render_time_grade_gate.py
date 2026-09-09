"""Area 3 (2026-06-04): render-time grade gate in _v2_render_time_route.

A school-shared event whose title names a grade may only pill kids actually in
that grade. Fails OPEN on unknown grade; an explicitly-named kid outranks a
grade label; free-text schedule_changes are not division-gated; the event is
never dropped (worst case -> 'Family').
"""

from digest_sender import DigestSender


class FakeDB:
    def __init__(self, children):
        self._children = children

    def get_user_children(self, user_id):
        return self._children


def _sender(children):
    return DigestSender(None, 'https://dailynest.io', FakeDB(children), user_id='u1')


def _route(children, item):
    s = _sender(children)
    out = s._v2_render_time_route([item])
    assert len(out) == 1, 'event must never be dropped'
    return out[0].get('child') or out[0].get('child_name')


ECFS = 'ecfs.org'


def test_single_school_match_wrong_grade_demotes_to_family():
    kids = [{'name': 'Jack', 'school': 'ECFS', 'current_grade': '1st grade'}]
    item = {'title': '5th Grade Celebration', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Family'


def test_comma_join_drops_out_of_grade_sibling():
    kids = [{'name': 'Bodie', 'school': 'ECFS', 'current_grade': '5th grade'},
            {'name': 'Lyla', 'school': 'ECFS', 'current_grade': '2nd grade'}]
    item = {'title': '2nd Grade Concert', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Lyla'


def test_comma_join_keeps_both_when_grade_in_range():
    kids = [{'name': 'Bodie', 'school': 'ECFS', 'current_grade': '5th grade'},
            {'name': 'Lyla', 'school': 'ECFS', 'current_grade': '2nd grade'}]
    item = {'title': 'Grades K-5 Field Day', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Bodie,Lyla'


def test_explicit_name_in_body_outranks_grade_label():
    # Critic correction #1: a body-named kid (branch 2 full_name_match) must be
    # exempt from the gate, not demoted.
    kids = [{'name': 'Bodie', 'school': 'ECFS', 'current_grade': '5th grade'},
            {'name': 'Lyla', 'school': 'ECFS', 'current_grade': '2nd grade'}]
    item = {'title': '5th Grade Concert', 'child': 'Family', 'source_sender': ECFS,
            'description': "Lyla's class will join the concert"}
    assert _route(kids, item) == 'Lyla'


def test_unknown_grade_fails_open():
    kids = [{'name': 'Sam', 'school': 'ECFS'}]  # no grade on record
    item = {'title': '5th Grade Concert', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Sam'


def test_legacy_grade_integer_read():
    kids = [{'name': 'Kid', 'school': 'ECFS', 'current_grade': '', 'grade': 1}]
    item = {'title': '5th Grade Celebration', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Family'


def test_legacy_kindergarten_zero_not_failclosed():
    # Area 1 made '0' normalize to kindergarten; the gate must keep a K kid on a
    # kindergarten event (was fail-closed when '0' -> '0th grade').
    kids = [{'name': 'Kit', 'school': 'ECFS', 'current_grade': '', 'grade': 0}]
    keep = {'title': 'Kindergarten Celebration', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, keep) == 'Kit'
    drop = {'title': '5th Grade Concert', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, drop) == 'Family'


def test_all_school_closure_never_demoted():
    kids = [{'name': 'Jack', 'school': 'ECFS', 'current_grade': '1st grade'}]
    item = {'title': 'No classes - Clerical Day (K-12)', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Jack'


def test_rising_grade_kept_in_summer_window(monkeypatch):
    # Freeze June. Real today is not a test input — Sep 1 CI demoted Mae
    # to Family because the summer window ended.
    import grade_utils as gu
    real = gu._rising_grade_exception

    def _june(title, description, eff, named, now_month=None, now_day=None):
        return real(title, description, eff, named, now_month=6, now_day=15)

    monkeypatch.setattr(gu, '_rising_grade_exception', _june)
    kids = [{'name': 'Mae', 'school': 'ECFS', 'current_grade': '2nd grade'}]
    item = {'title': 'Rising 3rd Grade Welcome', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Mae'


def test_rising_grade_not_kept_in_september(monkeypatch):
    import grade_utils as gu
    real = gu._rising_grade_exception

    def _sept(title, description, eff, named, now_month=None, now_day=None):
        return real(title, description, eff, named, now_month=9, now_day=1)

    monkeypatch.setattr(gu, '_rising_grade_exception', _sept)
    kids = [{'name': 'Mae', 'school': 'ECFS', 'current_grade': '2nd grade'}]
    item = {'title': 'Rising 3rd Grade Welcome', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Family'


def test_schedule_change_not_division_gated():
    # Critic correction #2: an incidental 'MS lobby' in a free-text schedule
    # change must NOT demote a lower-school kid.
    kids = [{'name': 'Jack', 'school': 'ECFS', 'current_grade': '1st grade'}]
    item = {'change': 'Drop-off moved to 8:15 AM in the MS lobby',
            'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Jack'


def test_action_with_division_token_not_demoted():
    # An incidental 'MS gym' in a free-text action must NOT demote the kid.
    kids = [{'name': 'Jack', 'school': 'ECFS', 'current_grade': '1st grade'}]
    item = {'task': 'Bring a snack to the MS gym', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Jack'


def test_body_named_single_kid_exempt():
    # Single-kid household: the body names Jack, title says 5th grade -> a named
    # kid outranks the grade label even via the single-school-match branch.
    kids = [{'name': 'Jack', 'school': 'ECFS', 'current_grade': '1st grade'}]
    item = {'title': '5th Grade Celebration', 'child': 'Family', 'source_sender': ECFS,
            'description': "Jack's teacher invites you to the celebration"}
    assert _route(kids, item) == 'Jack'


def test_division_rising_orientation_kept():
    # A 4th grader (lower) on a Middle School Orientation for incoming families
    # is kept during the summer window (rising/transition exception).
    kids = [{'name': 'Ron', 'school': 'ECFS', 'current_grade': '4th grade'}]
    item = {'title': 'Middle School Orientation', 'child': 'Family', 'source_sender': ECFS,
            'description': 'for incoming 5th grade families'}
    assert _route(kids, item) == 'Ron'


# ---- guardrails: correctly-attributed items must not change ----

def test_correctly_graded_single_kid_unchanged():
    kids = [{'name': 'Jack', 'school': 'ECFS', 'current_grade': '1st grade'}]
    item = {'title': '1st Grade Picnic', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Jack'


def test_no_grade_in_title_unchanged():
    kids = [{'name': 'Jack', 'school': 'ECFS', 'current_grade': '1st grade'}]
    item = {'title': 'School Picnic', 'child': 'Family', 'source_sender': ECFS}
    assert _route(kids, item) == 'Jack'
