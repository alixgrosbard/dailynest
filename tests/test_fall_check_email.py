"""BUILD 2 — early fall-check email + /admin/fall-check-email endpoint.

The fall-check email previews each kid's fall state (read-only, via
plan_grade_advance_for_child) BEFORE the Aug-18 grade-advance batch, and asks
the parent to confirm. It MUTATES NOTHING. Shares the three-surface router +
branded shell with the September announce, but has its own calmer intro +
subject.

Covers: the builder's three surfaces (advancing / parent-confirmed / unknown
nudge), the fall-check subject + intro, no em-dashes / no exclamation points,
and the admin endpoint (key-gated, dry-run + execute both mutate nothing,
nudge-only family included, nothing-to-say family excluded, send gating).
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

from email_service import (
    build_fall_check_email, FALL_CHECK_SUBJECT, FALL_CHECK_INTRO,
)


def _advancing(name='Jack', new_label='2nd grade', school='ECFS'):
    return {'name': name, 'first_name': name, 'new_label': new_label,
            'new_grade_text': new_label, 'school': school, 'skipped': False,
            'skip_reason': None}


def _confirmed(name='Mia', old_label='3rd grade', school='ECFS'):
    # A parent-confirmed skip renders its CURRENT grade (new_label == old_label
    # in the planner for this reason).
    return {'name': name, 'first_name': name, 'new_label': old_label,
            'old_label': old_label, 'school': school, 'skipped': True,
            'skip_reason': 'parent_confirmed_this_season'}


def _unknown(name='Baby', reason='grade_unknown'):
    return {'name': name, 'first_name': name, 'new_label': '', 'school': '',
            'skipped': True, 'skip_reason': reason}


class TestBuilder:
    def test_one_kid_subject_is_personalized_possessive(self):
        # Single kid -> the subject carries their possessive first name.
        subject, _h, _t = build_fall_check_email('Sarah', [_advancing('Jack')])
        assert subject == "The school email avalanche is coming. Quick check on Jack's info."

    def test_two_kid_subject_joins_and_possessive_on_last(self):
        kids = [_advancing('Jack'), _confirmed('Lucie')]
        subject, _h, _t = build_fall_check_email('Sarah', kids)
        assert subject == "The school email avalanche is coming. Quick check on Jack and Lucie's info."

    def test_three_kid_subject_oxford_comma_and_possessive(self):
        kids = [_advancing('Jack'), _confirmed('Lucie'), _unknown('Silas')]
        subject, _h, _t = build_fall_check_email('Sarah', kids)
        assert subject == "The school email avalanche is coming. Quick check on Jack, Lucie, and Silas's info."

    def test_name_ending_in_s_gets_apostrophe_s(self):
        # House copy style: 'Silas' -> 'Silas's' (not 'Silas'').
        subject, _h, _t = build_fall_check_email('Sarah', [_advancing('Silas')])
        assert subject == "The school email avalanche is coming. Quick check on Silas's info."

    def test_four_names_falls_back_to_generic_subject(self):
        # 4+ names reads like a mail merge -> generic subject.
        kids = [_advancing('Jack'), _confirmed('Lucie'), _unknown('Silas'),
                _unknown('Nora')]
        subject, _h, _t = build_fall_check_email('Sarah', kids)
        assert subject == FALL_CHECK_SUBJECT

    def test_all_unknown_family_still_personalized(self):
        # Every kid unknown-grade -> they're still named in the ask sentence, so
        # the subject still personalizes off their names.
        kids = [_unknown('Jack'), _unknown('Lucie')]
        subject, _h, _t = build_fall_check_email('Sarah', kids)
        assert subject == "The school email avalanche is coming. Quick check on Jack and Lucie's info."

    def test_empty_names_falls_back_to_generic_subject(self):
        # A kid_line with no name -> nothing to personalize -> generic.
        subject, _h, _t = build_fall_check_email(
            'Sarah', [{'first_name': '', 'name': '', 'new_label': '2nd grade',
                       'school': 'ECFS', 'skipped': False}])
        assert subject == FALL_CHECK_SUBJECT

    def test_dedup_names_case_insensitive_preserve_order(self):
        # Two kid_lines resolving to the same name (e.g. advancing + a follow-up
        # confirm surface) collapse to one name in the subject.
        kids = [_advancing('Jack'), _confirmed('jack')]
        subject, _h, _t = build_fall_check_email('Sarah', kids)
        assert subject == "The school email avalanche is coming. Quick check on Jack's info."

    def test_intro_present_in_text(self):
        _s, _h, text = build_fall_check_email('Sarah', [_advancing()])
        assert FALL_CHECK_INTRO in text
        assert "summer is almost over" in text

    def test_stakes_sentence_present_in_text_and_html(self):
        # Hub rewording 2026-07-19: stakes merged into the intro so the colon
        # still leads into the kid list.
        stakes = ("We will read every one of them for you. First, "
                  "confirm we have your kids right so nothing lands under "
                  "the wrong name:")
        _s, html, text = build_fall_check_email('Sarah', [_advancing()])
        assert stakes in text
        assert stakes in html

    def test_advancing_kid_renders_fall_grade_and_school(self):
        _s, html, text = build_fall_check_email('Sarah', [_advancing()])
        assert 'Jack is starting 2nd grade at ECFS.' in text
        assert 'Jack is starting 2nd grade at ECFS.' in html

    def test_confirmed_kid_renders_current_grade(self):
        _s, _h, text = build_fall_check_email('Sarah', [_confirmed()])
        assert 'Mia is starting 3rd grade at ECFS.' in text

    def test_unknown_kid_renders_nudge(self):
        _s, _h, text = build_fall_check_email('Sarah', [_unknown()])
        assert "We don't have a grade for Baby" in text

    def test_kid_without_school_gets_add_it_hook(self):
        kid = _advancing(school='')
        _s, _h, text = build_fall_check_email('Sarah', [kid])
        assert "add it on your dashboard" in text

    def test_mixed_family_renders_all_surfaces(self):
        kids = [_advancing('Jack', '2nd grade', 'ECFS'),
                _confirmed('Mia', '3rd grade', 'ECFS'),
                _unknown('Baby')]
        _s, _h, text = build_fall_check_email('Sarah', kids)
        assert 'Jack is starting 2nd grade at ECFS.' in text
        assert 'Mia is starting 3rd grade at ECFS.' in text
        assert "We don't have a grade for Baby" in text

    def test_no_em_dashes_all_surfaces(self):
        kids = [_advancing('Jack', '2nd grade', 'ECFS'),
                _confirmed('Mia', '3rd grade', 'ECFS'),
                _unknown('Baby')]
        subject, html, text = build_fall_check_email('Sarah', kids)
        for blob in (subject, html, text):
            assert '—' not in blob          # em-dash
            assert '&mdash;' not in blob

    def test_no_exclamation_in_copy(self):
        # Exclamation check is on the human-readable copy only — the HTML
        # shell legitimately carries CSS '!important'.
        kids = [_advancing('Jack', '2nd grade', 'ECFS'),
                _confirmed('Mia', '3rd grade', 'ECFS'),
                _unknown('Baby')]
        subject, _html, text = build_fall_check_email('Sarah', kids)
        assert '!' not in subject
        assert '!' not in text


class TestEndpoint:
    def _seed_mixed(self, temp_db):
        uid = temp_db.create_user('fam@x.com', 'gfam', 'Sarah Chen')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        # Jack advances (1 -> 2), Baby is unknown grade -> nudge.
        temp_db.add_child(uid, 'Jack', school='Maple Street School', grade=1)
        temp_db.add_child(uid, 'Baby', school='', grade=None)
        return uid

    def test_endpoint_requires_key(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        client = app.test_client()
        r = client.get('/admin/fall-check-email?dry=1')  # no key
        assert r.status_code == 404

    def test_endpoint_requires_dry_or_execute(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret')
        assert r.status_code == 400

    def test_dry_renders_mixed_family(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        self._seed_mixed(temp_db)
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&dry=1')
        assert r.status_code == 200
        body = r.get_json()
        assert body['families'] == 1
        fam = body['families_detail'][0]
        # Personalized subject flows through the endpoint's preview JSON.
        assert fam['email_subject'] == "The school email avalanche is coming. Quick check on Jack and Baby's info."
        # Jack previews his fall grade; Baby is in the nudge list.
        assert 'Jack is starting 2nd grade at Maple Street School.' in fam['email_text']
        assert any(n['name'] == 'Baby' for n in fam['nudge'])
        assert fam['email_sent'] is False

    def test_dry_mutates_nothing(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = self._seed_mixed(temp_db)
        before = {c['name']: (c.get('grade'), c.get('grade_confirmed_at'),
                              c.get('grade_advanced_at'))
                  for c in temp_db.get_user_children(uid)}
        client = app.test_client()
        client.get('/admin/fall-check-email?key=secret&dry=1')
        after = {c['name']: (c.get('grade'), c.get('grade_confirmed_at'),
                             c.get('grade_advanced_at'))
                 for c in temp_db.get_user_children(uid)}
        assert before == after

    def test_execute_without_send_mutates_nothing(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = self._seed_mixed(temp_db)
        before = {c['name']: (c.get('grade'), c.get('grade_confirmed_at'),
                              c.get('grade_advanced_at'))
                  for c in temp_db.get_user_children(uid)}
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&execute=1')
        assert r.status_code == 200
        after = {c['name']: (c.get('grade'), c.get('grade_confirmed_at'),
                             c.get('grade_advanced_at'))
                 for c in temp_db.get_user_children(uid)}
        assert before == after

    def test_execute_with_send_calls_sender_and_mutates_nothing(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = self._seed_mixed(temp_db)
        before = {c['name']: (c.get('grade'), c.get('grade_confirmed_at'))
                  for c in temp_db.get_user_children(uid)}
        import email_service
        calls = []
        monkeypatch.setattr(
            email_service, 'send_fall_check_email',
            lambda *a, **k: calls.append((a, k)))
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&execute=1&send_email=1')
        assert r.status_code == 200
        assert r.get_json()['emails_sent'] == 1
        assert len(calls) == 1
        after = {c['name']: (c.get('grade'), c.get('grade_confirmed_at'))
                 for c in temp_db.get_user_children(uid)}
        assert before == after  # send path still writes nothing

    def test_nudge_only_family_included(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('nudge@x.com', 'gnudge', 'Dana')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        temp_db.add_child(uid, 'Caroline', school='', grade=None)
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&dry=1')
        assert r.status_code == 200
        body = r.get_json()
        emails = {f['email']: f for f in body['families_detail']}
        assert 'nudge@x.com' in emails
        assert any(n['name'] == 'Caroline'
                   for n in emails['nudge@x.com']['nudge'])

    def test_nothing_to_say_family_excluded(self, app, temp_db, monkeypatch):
        # A kid at the top grade (12) already advanced / capped -> nothing to
        # preview or ask -> family gets no email.
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('quiet@x.com', 'gquiet', 'Pat')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        temp_db.add_child(uid, 'Max', school='Some School', grade=12)
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&dry=1')
        assert r.status_code == 200
        emails = {f['email'] for f in r.get_json()['families_detail']}
        assert 'quiet@x.com' not in emails

    def test_july_confirmed_kid_previews_current_grade(self, app, temp_db, monkeypatch):
        # A kid parent-confirmed in July shows their CURRENT grade (not +1) in
        # the preview, and the endpoint still mutates nothing.
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('conf@x.com', 'gconf', 'Rae')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        # 'Maple Street School' isn't a normalize_school_name alias, so the
        # rendered line matches the input verbatim (ECFS would be rewritten).
        cid = temp_db.add_child(uid, 'Lily', school='Maple Street School', grade=3)
        # Stamp grade_confirmed_at via the parent-facing flag.
        temp_db.update_child(cid, grade=3, current_grade='3rd grade',
                             stamp_grade_confirmed=True)
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&dry=1&user=conf@x.com')
        assert r.status_code == 200
        fam = r.get_json()['families_detail'][0]
        assert 'Lily is starting 3rd grade at Maple Street School.' in fam['email_text']
        assert any(c['name'] == 'Lily' for c in fam['confirmed'])
