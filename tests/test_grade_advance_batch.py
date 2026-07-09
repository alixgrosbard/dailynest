"""September grade AUTO-ADVANCE batch + announce email.

Covers the pure planner (advance math incl. 3K/preschool -> pre-K edge, cap 12,
sentinel + null skips), idempotence (grade_advanced_at + parent-confirmed skip),
the executor's dual-field write, the announce-email per-family render (advanced +
blank-school + sentinel variants, no em-dashes), and the admin endpoint
(key-gated, dry-run mutates nothing, execute advances, send_email gating).
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import pytest

from email_service import build_grade_advance_email


# --------------------------- pure planner: math ----------------------------

def _child(name='Jack', grade=1, cid='c1', school='ECFS',
           advanced_at=None, confirmed_at=None):
    return {'id': cid, 'name': name, 'grade': grade, 'school': school,
            'grade_advanced_at': advanced_at, 'grade_confirmed_at': confirmed_at}


class TestPlannerMath:
    def test_first_grade_advances_to_second(self, temp_db):
        p = temp_db.plan_grade_advance_for_child(_child(grade=1))
        assert p['skipped'] is False
        assert p['new_grade'] == 2
        assert p['new_label'] == '2nd grade'
        assert p['new_grade_text'] == '2nd grade'

    def test_preschool_advances_to_prek(self, temp_db):
        # 3K / daycare / preschool is grade -2 -> -1 (Pre-K).
        p = temp_db.plan_grade_advance_for_child(_child(grade=-2))
        assert p['new_grade'] == -1
        assert p['new_grade_text'] == 'pre-k'
        assert p['new_label'] == 'Pre-K'

    def test_prek_advances_to_kindergarten(self, temp_db):
        p = temp_db.plan_grade_advance_for_child(_child(grade=-1))
        assert p['new_grade'] == 0
        assert p['new_grade_text'] == 'kindergarten'
        assert p['new_label'] == 'Kindergarten'

    def test_kindergarten_advances_to_first(self, temp_db):
        p = temp_db.plan_grade_advance_for_child(_child(grade=0))
        assert p['new_grade'] == 1
        assert p['new_grade_text'] == '1st grade'

    def test_eleventh_advances_to_twelfth(self, temp_db):
        p = temp_db.plan_grade_advance_for_child(_child(grade=11))
        assert p['new_grade'] == 12
        assert p['new_label'] == '12th grade'

    def test_twelfth_grade_capped_skipped(self, temp_db):
        p = temp_db.plan_grade_advance_for_child(_child(grade=12))
        assert p['skipped'] is True
        assert p['skip_reason'] == 'at_top_grade'
        assert p['new_grade'] == 12  # unchanged

    def test_not_in_school_yet_skipped(self, temp_db):
        p = temp_db.plan_grade_advance_for_child(_child(grade=-3))
        assert p['skipped'] is True
        assert p['skip_reason'] == 'not_in_school_yet'

    def test_null_grade_skipped(self, temp_db):
        p = temp_db.plan_grade_advance_for_child(_child(grade=None))
        assert p['skipped'] is True
        assert p['skip_reason'] == 'grade_unknown'

    def test_nameless_child_returns_none(self, temp_db):
        assert temp_db.plan_grade_advance_for_child(_child(name='  ')) is None


# --------------------------- idempotence -----------------------------------

class TestIdempotence:
    def test_recently_advanced_is_skipped(self, temp_db):
        recent = (datetime.now() - timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S')
        p = temp_db.plan_grade_advance_for_child(_child(grade=1, advanced_at=recent))
        assert p['skipped'] is True
        assert p['skip_reason'] == 'already_advanced_this_season'

    def test_advanced_last_year_advances_again(self, temp_db):
        old = (datetime.now() - timedelta(days=340)).strftime('%Y-%m-%d %H:%M:%S')
        p = temp_db.plan_grade_advance_for_child(_child(grade=1, advanced_at=old))
        assert p['skipped'] is False
        assert p['new_grade'] == 2

    def test_parent_confirmed_this_season_is_skipped(self, temp_db):
        recent = (datetime.now() - timedelta(days=3)).strftime('%Y-%m-%d %H:%M:%S')
        p = temp_db.plan_grade_advance_for_child(_child(grade=1, confirmed_at=recent))
        assert p['skipped'] is True
        assert p['skip_reason'] == 'parent_confirmed_this_season'


# --------------------------- executor --------------------------------------

class TestExecutor:
    def test_execute_writes_both_grade_fields_and_stamp(self, temp_db):
        uid = temp_db.create_user('a@x.com', 'g1', 'A')
        cid = temp_db.add_child(uid, 'Jack', grade=1)
        child = temp_db.get_user_children(uid)[0]
        plan = temp_db.plan_grade_advance_for_child(child)
        assert temp_db.execute_grade_advance_for_child(plan) is True
        after = temp_db.get_user_children(uid)[0]
        assert after['grade'] == 2
        assert after['current_grade'] == '2nd grade'
        assert after['grade_advanced_at']

    def test_execute_second_run_is_noop(self, temp_db):
        uid = temp_db.create_user('b@x.com', 'g2', 'B')
        cid = temp_db.add_child(uid, 'Mia', grade=1)
        c1 = temp_db.get_user_children(uid)[0]
        temp_db.execute_grade_advance_for_child(
            temp_db.plan_grade_advance_for_child(c1))
        c2 = temp_db.get_user_children(uid)[0]
        # Re-plan on the freshly-stamped row -> skipped -> executor no-op.
        p2 = temp_db.plan_grade_advance_for_child(c2)
        assert p2['skipped'] is True
        assert temp_db.execute_grade_advance_for_child(p2) is False
        assert temp_db.get_user_children(uid)[0]['grade'] == 2  # still 2

    def test_execute_skipped_plan_is_noop(self, temp_db):
        uid = temp_db.create_user('c@x.com', 'g3', 'C')
        cid = temp_db.add_child(uid, 'Top', grade=12)
        plan = temp_db.plan_grade_advance_for_child(temp_db.get_user_children(uid)[0])
        assert temp_db.execute_grade_advance_for_child(plan) is False
        assert temp_db.get_user_children(uid)[0]['grade'] == 12


# --------------------------- migration -------------------------------------

def test_grade_advanced_at_column_exists(temp_db):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(children)")
        cols = {r[1] for r in cur.fetchall()}
    assert 'grade_advanced_at' in cols


def test_migration_idempotent(temp_dir):
    from database import Database
    path = os.path.join(temp_dir, 'idem.db')
    Database(db_path=path)
    db2 = Database(db_path=path)  # second init must not raise
    with db2._connection() as conn:
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(children)")
        cols = {r[1] for r in cur.fetchall()}
    assert 'grade_advanced_at' in cols


# --------------------------- email render ----------------------------------

class TestEmailRender:
    def test_advanced_with_school_line(self):
        kids = [{'first_name': 'Jack', 'name': 'Jack', 'new_label': '2nd grade',
                 'school': 'ECFS', 'skipped': False}]
        subject, html, text = build_grade_advance_email('Sarah', kids)
        assert 'Jack is starting 2nd grade at ECFS.' in text
        assert 'Jack is starting 2nd grade at ECFS.' in html

    def test_advanced_blank_school_line(self):
        kids = [{'first_name': 'Lucie', 'name': 'Lucie', 'new_label': 'Kindergarten',
                 'school': '', 'skipped': False}]
        _s, _h, text = build_grade_advance_email('Sarah', kids)
        assert 'Lucie is starting kindergarten.' in text
        assert 'Add their school in Settings' in text

    def test_sentinel_kid_nudge_line(self):
        kids = [{'first_name': 'Spencer', 'name': 'Spencer',
                 'skipped': True, 'skip_reason': 'not_in_school_yet'}]
        _s, _h, text = build_grade_advance_email('Sarah', kids)
        assert 'Spencer: update their school info in Settings when they start.' in text

    def test_greeting_first_name_only(self):
        _s, _h, text = build_grade_advance_email('Sarah Chen', [
            {'first_name': 'Jack', 'name': 'Jack', 'new_label': '1st grade',
             'school': 'X', 'skipped': False}])
        assert text.startswith('Hi Sarah,')

    def test_no_em_dashes_anywhere(self):
        kids = [
            {'first_name': 'Jack', 'name': 'Jack', 'new_label': '2nd grade',
             'school': 'ECFS', 'skipped': False},
            {'first_name': 'Spencer', 'name': 'Spencer', 'skipped': True,
             'skip_reason': 'not_in_school_yet'},
        ]
        subject, html, text = build_grade_advance_email('Sarah', kids)
        for blob in (subject, html, text):
            assert '—' not in blob      # em-dash
            assert '&mdash;' not in blob

    def test_reply_and_settings_close(self):
        _s, _h, text = build_grade_advance_email('Sarah', [
            {'first_name': 'Jack', 'name': 'Jack', 'new_label': '1st grade',
             'school': 'X', 'skipped': False}])
        assert "just reply to this email or fix it in Settings" in text


# --------------------------- admin endpoint --------------------------------

class TestEndpoint:
    def _seed(self, temp_db):
        uid = temp_db.create_user('fam@x.com', 'gfam', 'Sarah Chen')
        # Use a plain school string that the add_child canonicalizer leaves
        # unchanged, so the exact-line assertion is stable.
        temp_db.add_child(uid, 'Jack', school='Maple Street School', grade=1)
        temp_db.add_child(uid, 'Lucie', school='', grade=-1)
        return uid

    def test_endpoint_requires_key(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?dry=1')  # no key
        assert r.status_code == 404

    def test_endpoint_requires_dry_or_execute(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?key=secret')
        assert r.status_code == 400

    def test_dry_run_mutates_nothing(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = self._seed(temp_db)
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?key=secret&dry=1')
        assert r.status_code == 200
        data = r.get_json()
        assert data['kids_advanced'] == 2
        assert data['emails_sent'] == 0
        # DB unchanged.
        kids = {c['name']: c for c in temp_db.get_user_children(uid)}
        assert kids['Jack']['grade'] == 1
        assert kids['Lucie']['grade'] == -1
        assert not (kids['Jack'].get('grade_advanced_at') or '')
        # Preview carries the rendered email text per family.
        fam = data['families'][0]
        assert 'Hi Sarah,' in fam['email_text']
        assert 'Jack is starting 2nd grade at Maple Street School.' in fam['email_text']

    def test_execute_advances_but_holds_email(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = self._seed(temp_db)
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?key=secret&execute=1')
        data = r.get_json()
        assert data['kids_advanced'] == 2
        assert data['emails_sent'] == 0  # email held without send_email=1
        kids = {c['name']: c for c in temp_db.get_user_children(uid)}
        assert kids['Jack']['grade'] == 2
        assert kids['Lucie']['grade'] == 0
        assert kids['Jack']['grade_advanced_at']

    def test_execute_with_send_email_calls_sender(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        self._seed(temp_db)
        sent = []
        # The endpoint does `from email_service import send_grade_advance_email`
        # at call time, so patching the module attribute intercepts the send.
        import email_service
        monkeypatch.setattr(
            email_service, 'send_grade_advance_email',
            lambda to, name, lines, **kw: sent.append((to, name)))
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?key=secret&execute=1&send_email=1')
        data = r.get_json()
        assert data['emails_sent'] == 1
        assert sent and sent[0][0] == 'fam@x.com'

    def test_idempotent_second_execute_noop(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = self._seed(temp_db)
        client = app.test_client()
        client.get('/admin/grade-advance-batch?key=secret&execute=1')
        r2 = client.get('/admin/grade-advance-batch?key=secret&execute=1')
        data = r2.get_json()
        assert data['kids_advanced'] == 0  # all already advanced this season
        assert data['families_changed'] == 0
