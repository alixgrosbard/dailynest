"""BUILD 1 — parent-initiated grade edits stamp grade_confirmed_at.

The double-advance guard: a parent who sets a kid's FALL grade before the
September auto-advance batch runs must be treated as having confirmed it for
the season, so plan_grade_advance_for_child skips them. update_child now takes
stamp_grade_confirmed and stamps ONLY on a real grade change; admin/batch
paths never pass the flag.

Covers: settings full-edit stamps on grade change; inline picker stamps;
unchanged-grade edit does NOT stamp; name-only edit does NOT stamp; admin
update_child (no flag) never stamps; and the integration that the planner
then SKIPS a July-confirmed kid.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')


def _grade_confirmed_at(db, child_id):
    return next((c.get('grade_confirmed_at')
                 for c in _all_children(db, child_id)
                 if c['id'] == child_id), None)


def _all_children(db, child_id):
    # get_child_by_id-agnostic: pull the row via a direct query so this works
    # regardless of which user owns the kid.
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM children WHERE id = ?", (child_id,)
        ).fetchall()
        return [dict(r) for r in rows]


class TestUpdateChildStamp:
    def test_grade_change_with_flag_stamps(self, temp_db):
        uid = temp_db.create_user('a@x.com', 'ga', 'Ann')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        assert _grade_confirmed_at(temp_db, cid) is None
        temp_db.update_child(cid, grade=2, stamp_grade_confirmed=True)
        assert _grade_confirmed_at(temp_db, cid) is not None

    def test_current_grade_change_with_flag_stamps(self, temp_db):
        uid = temp_db.create_user('a2@x.com', 'ga2', 'Ann')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        temp_db.update_child(cid, current_grade='2nd grade',
                             stamp_grade_confirmed=True)
        assert _grade_confirmed_at(temp_db, cid) is not None

    def test_unchanged_grade_with_flag_does_not_stamp(self, temp_db):
        uid = temp_db.create_user('b@x.com', 'gb', 'Bea')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        # Same grade value passed back with the flag -> no real change -> no stamp.
        temp_db.update_child(cid, grade=1, stamp_grade_confirmed=True)
        assert _grade_confirmed_at(temp_db, cid) is None

    def test_name_only_edit_with_flag_does_not_stamp(self, temp_db):
        uid = temp_db.create_user('c@x.com', 'gc', 'Cal')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        temp_db.update_child(cid, name='Jackson', stamp_grade_confirmed=True)
        assert _grade_confirmed_at(temp_db, cid) is None

    def test_grade_change_without_flag_does_not_stamp(self, temp_db):
        # Admin/batch path: no flag -> never stamps grade_confirmed_at even
        # when the grade changes (the batch stamps grade_advanced_at instead).
        uid = temp_db.create_user('d@x.com', 'gd', 'Dee')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        temp_db.update_child(cid, grade=2)  # default flag = False
        assert _grade_confirmed_at(temp_db, cid) is None


class TestPlannerSkipsConfirmedKid:
    def test_july_confirmed_kid_is_skipped_by_planner(self, temp_db):
        # End-to-end: a parent sets the fall grade in July (stamped via the
        # flag), then the September planner must SKIP that kid so the batch
        # can't double-bump them.
        uid = temp_db.create_user('e@x.com', 'ge', 'Eve')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        temp_db.update_child(cid, grade=2, stamp_grade_confirmed=True)
        child = _all_children(temp_db, cid)[0]
        plan = temp_db.plan_grade_advance_for_child(child)
        assert plan['skipped'] is True
        assert plan['skip_reason'] == 'parent_confirmed_this_season'

    def test_unconfirmed_kid_still_advances(self, temp_db):
        # Control: a kid whose grade was set WITHOUT the flag (admin path)
        # carries no grade_confirmed_at, so the planner advances them normally.
        uid = temp_db.create_user('f@x.com', 'gf', 'Fay')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        temp_db.update_child(cid, grade=1)  # no flag, no stamp
        child = _all_children(temp_db, cid)[0]
        plan = temp_db.plan_grade_advance_for_child(child)
        assert plan['skipped'] is False
        assert plan['new_grade'] == 2


class TestSettingsRoutesStamp:
    """The two parent-facing Settings grade routes. Driven via
    app.test_request_context + direct view call because
    SESSION_COOKIE_SECURE + SESSION_COOKIE_DOMAIN='.dailynest.io' stop the
    test client's session cookie reaching the server over http://localhost
    (documented in tests/test_web.py::TestOnboardChildrenContinue)."""

    def _ready_user(self, temp_db, email, gid, name):
        uid = temp_db.create_user(email, gid, name)
        # grandfathered + onboarding_complete clears the @onboarding_required
        # gate (login + billing) so the view body runs.
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        return uid

    def test_settings_edit_form_stamps_on_grade_change(self, app, temp_db):
        import web_server as ws
        from flask import session
        uid = self._ready_user(temp_db, 'g@x.com', 'gg', 'Gwen')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        with app.test_request_context(
                f'/settings/children/{cid}/update', method='POST',
                data={'name': 'Jack', 'school': 'ECFS', 'grade': '2'}):
            session['user_id'] = uid
            ws.update_child(cid)
        assert _grade_confirmed_at(temp_db, cid) is not None

    def test_settings_edit_form_no_stamp_on_unchanged_grade(self, app, temp_db):
        import web_server as ws
        from flask import session
        uid = self._ready_user(temp_db, 'h@x.com', 'gh', 'Hana')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        # Resubmit the SAME grade -> the form carries a grade field but nothing
        # changed, so update_child must not over-stamp.
        with app.test_request_context(
                f'/settings/children/{cid}/update', method='POST',
                data={'name': 'Jack', 'school': 'ECFS', 'grade': '1'}):
            session['user_id'] = uid
            ws.update_child(cid)
        assert _grade_confirmed_at(temp_db, cid) is None

    def test_inline_picker_stamps_on_grade_change(self, app, temp_db):
        import web_server as ws
        from flask import session
        uid = self._ready_user(temp_db, 'i@x.com', 'gi', 'Ivy')
        cid = temp_db.add_child(uid, 'Jack', school='ECFS', grade=1)
        with app.test_request_context(
                f'/settings/children/{cid}/set-grade', method='POST',
                data={'grade': '2'}):
            session['user_id'] = uid
            ws.settings_set_child_grade(cid)
        assert _grade_confirmed_at(temp_db, cid) is not None
