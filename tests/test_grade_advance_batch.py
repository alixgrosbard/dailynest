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
        assert 'Lucie is starting kindergarten' in text
        assert "we don't have their school yet, add it on your dashboard" in text

    def test_not_in_school_yet_goes_to_nudge_paragraph(self):
        kids = [{'first_name': 'Spencer', 'name': 'Spencer',
                 'skipped': True, 'skip_reason': 'not_in_school_yet'}]
        _s, _h, text = build_grade_advance_email('Sarah', kids)
        # not_in_school_yet now folds into the unknown-grade nudge paragraph,
        # not a per-kid bullet.
        assert "We don't have a grade for Spencer." in text
        assert "not in school yet" in text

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

    def test_advancing_kid_no_school_suffix(self):
        # (a) advancing kid with blank school gets the add-it suffix, no em-dash.
        kids = [{'first_name': 'Peter', 'name': 'Peter', 'new_label': '7th grade',
                 'school': '', 'skipped': False}]
        _s, html, text = build_grade_advance_email('Hassib', kids)
        expected = ("Peter is starting 7th grade (we don't have their school "
                    "yet, add it on your dashboard so nothing gets missed).")
        assert expected in text
        assert expected in html

    def test_confirmed_skip_listed_with_school(self):
        # (b) parent_confirmed_this_season renders as a plain confirmation line
        # exactly like an advancing kid, showing the school.
        kids = [{'first_name': 'Lucie', 'name': 'Lucie', 'new_label': 'Pre-K',
                 'school': 'Ethical Culture Fieldston School',
                 'skipped': True, 'skip_reason': 'parent_confirmed_this_season'}]
        _s, html, text = build_grade_advance_email('Sarah', kids)
        expected = ('Lucie is starting Pre-K at Ethical Culture Fieldston '
                    'School.')
        assert expected in text
        assert expected in html

    def test_confirmed_skip_blank_school_gets_add_it_suffix(self):
        # (b) confirmed kid with blank school uses the same add-it suffix as (a).
        kids = [{'first_name': 'Lucie', 'name': 'Lucie', 'new_label': 'Pre-K',
                 'school': '', 'skipped': True,
                 'skip_reason': 'parent_confirmed_this_season'}]
        _s, _h, text = build_grade_advance_email('Sarah', kids)
        assert ("Lucie is starting Pre-K (we don't have their school yet, add "
                "it on your dashboard so nothing gets missed).") in text

    def test_unknown_grade_paragraph_single_kid(self):
        # (c) one unknown-grade kid gets the separate nudge paragraph.
        kids = [{'first_name': 'Caroline', 'name': 'Caroline',
                 'skipped': True, 'skip_reason': 'grade_unknown'}]
        _s, html, text = build_grade_advance_email('Sarah', kids)
        assert "We don't have a grade for Caroline." in text
        assert "Caroline is starting this year" in text
        assert "not in school yet" in text
        assert "We don't have a grade for Caroline." in html

    def test_unknown_grade_paragraph_multiple_kids_joined(self):
        # (c) multiple unknown-grade kids' names joined naturally in ONE sentence.
        kids = [
            {'first_name': 'Caroline', 'name': 'Caroline',
             'skipped': True, 'skip_reason': 'grade_unknown'},
            {'first_name': 'Ben', 'name': 'Ben',
             'skipped': True, 'skip_reason': 'not_in_school_yet'},
            {'first_name': 'Zoe', 'name': 'Zoe',
             'skipped': True, 'skip_reason': 'grade_unknown'},
        ]
        _s, _h, text = build_grade_advance_email('Sarah', kids)
        assert "We don't have grades for Caroline, Ben, and Zoe." in text
        # Exactly one nudge sentence, not one paragraph per kid.
        assert text.count("We don't have grades") == 1

    def test_mixed_family_all_three_surfaces(self):
        # advance + confirmed skip + unknown grade in one email.
        kids = [
            {'first_name': 'Jack', 'name': 'Jack', 'new_label': '3rd grade',
             'school': 'Maple Street School', 'skipped': False},
            {'first_name': 'Lucie', 'name': 'Lucie', 'new_label': 'Pre-K',
             'school': 'Fieldston', 'skipped': True,
             'skip_reason': 'parent_confirmed_this_season'},
            {'first_name': 'Caroline', 'name': 'Caroline',
             'skipped': True, 'skip_reason': 'grade_unknown'},
        ]
        _s, _h, text = build_grade_advance_email('Sarah', kids)
        assert 'Jack is starting 3rd grade at Maple Street School.' in text
        assert 'Lucie is starting Pre-K at Fieldston.' in text
        assert "We don't have a grade for Caroline." in text

    def test_nudge_only_family_still_renders(self):
        # Zero advancing/confirmed kids, one unknown-grade kid: still a valid,
        # non-empty email whose body is the nudge paragraph.
        kids = [{'first_name': 'Caroline', 'name': 'Caroline',
                 'skipped': True, 'skip_reason': 'grade_unknown'}]
        _s, _h, text = build_grade_advance_email('Sarah', kids)
        assert 'Hi Sarah,' in text
        assert "We don't have a grade for Caroline." in text
        # Softer intro (no "we moved everyone up") when nothing advanced.
        assert 'moved everyone up' not in text

    def test_no_em_dashes_with_all_surfaces(self):
        kids = [
            {'first_name': 'Peter', 'name': 'Peter', 'new_label': '7th grade',
             'school': '', 'skipped': False},
            {'first_name': 'Lucie', 'name': 'Lucie', 'new_label': 'Pre-K',
             'school': 'Fieldston', 'skipped': True,
             'skip_reason': 'parent_confirmed_this_season'},
            {'first_name': 'Caroline', 'name': 'Caroline',
             'skipped': True, 'skip_reason': 'grade_unknown'},
            {'first_name': 'Ben', 'name': 'Ben',
             'skipped': True, 'skip_reason': 'not_in_school_yet'},
        ]
        subject, html, text = build_grade_advance_email('Sarah', kids)
        for blob in (subject, html, text):
            assert '—' not in blob      # em-dash
            assert '&mdash;' not in blob
            assert '!' not in text           # no exclamation points in copy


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

    def test_dry_run_skipped_records_include_school(self, app, temp_db, monkeypatch):
        # Spec item 1: skipped-kid dry-run records carry the kid's school.
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('sf@x.com', 'gsf', 'Sarah')
        temp_db.add_child(uid, 'Jack', school='Maple Street School', grade=1)
        # Grade None -> skipped grade_unknown, but school is on the row.
        temp_db.add_child(uid, 'Caroline', school='Maple Street School', grade=None)
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?key=secret&dry=1')
        fam = r.get_json()['families'][0]
        skipped = {s['name']: s for s in fam['skipped']}
        assert skipped['Caroline']['reason'] == 'grade_unknown'
        assert skipped['Caroline']['school'] == 'Maple Street School'

    def test_nudge_only_family_still_emails(self, app, temp_db, monkeypatch):
        # Spec item 3: zero advancing kids, one unknown-grade kid -> email sends.
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('nudge@x.com', 'gnudge', 'Dana')
        temp_db.add_child(uid, 'Caroline', school='', grade=None)
        sent = []
        import email_service
        monkeypatch.setattr(
            email_service, 'send_grade_advance_email',
            lambda to, name, lines, **kw: sent.append((to, name)))
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?key=secret&execute=1&send_email=1')
        data = r.get_json()
        assert data['kids_advanced'] == 0
        assert data['emails_sent'] == 1
        assert sent and sent[0][0] == 'nudge@x.com'
        fam = data['families'][0]
        assert "We don't have a grade for Caroline." in fam['email_text']

    def test_nothing_to_say_family_gets_no_email(self, app, temp_db, monkeypatch):
        # A family whose only kid is at the top grade (nothing to advance, no
        # nudge) is skipped entirely: no family row, no email.
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('quiet@x.com', 'gquiet', 'Pat')
        temp_db.add_child(uid, 'Max', school='Some School', grade=12)
        client = app.test_client()
        r = client.get('/admin/grade-advance-batch?key=secret&dry=1')
        data = r.get_json()
        emails = [f['email'] for f in data['families']]
        assert 'quiet@x.com' not in emails


def test_blank_label_never_renders_starting_blank():
    """Defensive guard (hub review): a kid dict with no new_label must never
    render 'starting  at' — falls back to a school-only line, or drops."""
    from email_service import build_grade_advance_email
    kids = [
        {'first_name': 'Lucie', 'school': 'ECFS', 'skipped': True,
         'skip_reason': 'parent_confirmed_this_season', 'new_label': None},
        {'first_name': 'Ghost', 'skipped': True,
         'skip_reason': 'parent_confirmed_this_season', 'new_label': None},
    ]
    s, h, t = build_grade_advance_email('A', kids, 'https://x/settings')
    assert 'starting  at' not in t and 'starting  at' not in h
    assert 'Lucie is set for the new year at ECFS.' in t
    assert 'Ghost' not in t
