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
    build_fall_check_no_kids_email, FALL_CHECK_NO_KIDS_SUBJECT,
    FALL_CHECK_NO_KIDS_CALLOUT, FALL_CHECK_SMS_CARD_TITLE,
    FALL_CHECK_SMS_CARD_BODY, FALL_CHECK_UPLOAD_CARD_TITLE,
    FALL_CHECK_UPLOAD_CARD_BODY, FALL_CHECK_UPLOAD_URL,
    FALL_CHECK_EDIT_URL, FALL_CHECK_SMS_URL, FALL_CHECK_ADD_CHILD_URL,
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
        # Founder rewording 2026-08-03: the ask now lives in a second intro
        # paragraph naming grade + school explicitly, leading into "Here's
        # what we have:".
        stakes = ("We need to confirm your kid's new grade and make sure "
                  "they haven't switched schools.")
        closer = "Here's what we have:"
        _s, html, text = build_fall_check_email('Sarah', [_advancing()])
        assert stakes in text
        assert stakes in html
        assert closer in text
        assert closer in html

    def test_urgency_line_present_in_has_kids_intro(self):
        # Founder addition 2026-08-03: "to get accurate digests, we need to
        # know more about what is important to you," sits between the ask
        # and "Here's what we have:" in the second intro paragraph.
        urgency = "To send accurate digests, we need to know more about what's important to you."
        _s, html, text = build_fall_check_email('Sarah', [_advancing()])
        assert urgency in text
        assert urgency in html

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


class TestEditLinkAndSmsHighlight:
    """2026-08-01 founder additions: a direct edit-everything link, and the
    SMS card promoted first with a 'New' badge, linking to the dashboard's
    real opt-in surface rather than the public marketing page."""

    def test_edit_link_present_and_correct(self):
        kids = [_advancing()]
        _s, html, text = build_fall_check_email('Rae', kids)
        assert FALL_CHECK_EDIT_URL in html
        assert FALL_CHECK_EDIT_URL in text
        assert FALL_CHECK_EDIT_URL == 'https://dailynest.io/settings/children'

    def test_edit_link_appears_after_kid_lines_not_before(self):
        # The per-kid one-tap links stay the primary path; the edit-everything
        # link is a secondary text link underneath, not competing above it.
        kids = [_advancing(name='Jack')]
        _s, _h, text = build_fall_check_email('Rae', kids)
        kid_pos = text.index('Jack is starting')
        edit_pos = text.index(FALL_CHECK_EDIT_URL)
        assert kid_pos < edit_pos

    def test_sms_card_links_to_dashboard_not_public_texting_page(self):
        kids = [_advancing()]
        _s, html, text = build_fall_check_email('Rae', kids)
        assert FALL_CHECK_SMS_URL in html
        assert FALL_CHECK_SMS_URL in text
        assert FALL_CHECK_SMS_URL == 'https://dailynest.io/settings/account#sms-optin'

    def test_sms_card_appears_before_upload_card(self):
        kids = [_advancing()]
        _s, _h, text = build_fall_check_email('Rae', kids)
        sms_pos = text.index('Text us')
        upload_pos = text.index('Upload the calendar')
        assert sms_pos < upload_pos

    def test_sms_card_carries_new_badge_in_html(self):
        kids = [_advancing()]
        _s, html, _t = build_fall_check_email('Rae', kids)
        # The badge sits between the SMS card's opening and the upload card.
        sms_idx = html.index('>Text us <span')
        upload_idx = html.index('Upload the calendar')
        badge_idx = html.index('>New<')
        assert sms_idx < badge_idx < upload_idx

    def test_summer_work_line_present(self):
        # Founder call 2026-08-02: lead the extras block with what changed
        # this summer (digest quality/layout) before pitching capture.
        kids = [_advancing()]
        _s, html, text = build_fall_check_email('Rae', kids)
        summer_line = ("We spent the summer making the digest itself "
                       "sharper, and building a way to capture things that "
                       "never show up as an email at all.")
        assert summer_line in html
        assert summer_line in text

    def test_capture_pitch_names_flyer_and_whatsapp_screenshot(self):
        # Verified against real code before writing: ingest_synthetic_email
        # -> db.add_pending_event writes to the same table the digest reads,
        # and sms_media.ocr_image has no flyer-specific gating, so a WhatsApp
        # screenshot goes through the identical path as a flyer photo.
        kids = [_advancing()]
        _s, html, text = build_fall_check_email('Rae', kids)
        for blob in (html, text):
            assert 'flyer' in blob
            assert 'WhatsApp' in blob
            assert 'lands in your digest' in blob

    def test_night_before_nudge_still_mentioned(self):
        # The capture pitch is new emphasis, not a replacement for the
        # existing outbound night-before nudge.
        kids = [_advancing()]
        _s, html, text = build_fall_check_email('Rae', kids)
        for blob in (html, text):
            assert 'the evening before something needs you' in blob

    def test_no_emdashes_no_settings_word(self):
        kids = [_advancing()]
        _s, html, text = build_fall_check_email('Rae', kids)
        for blob in (html, text):
            assert '—' not in blob
            assert '&mdash;' not in blob
            assert 'in Settings' not in blob


class TestNoKidsVariant:
    """Founder call 2026-08-01: a family with zero kids registered gets a
    different email entirely, not the confirm-your-kids copy with an empty
    kid block. Previously these families were silently skipped (never
    emailed at all)."""

    def test_subject_and_headline_differ_from_has_kids(self):
        subject, html, _t = build_fall_check_no_kids_email('Priya')
        assert subject == FALL_CHECK_NO_KIDS_SUBJECT
        assert subject != FALL_CHECK_SUBJECT
        assert 'Add your kids' in html

    def test_urgency_line_present(self):
        # Same urgency addition as the has-kids intro, 2026-08-03.
        urgency = "To send accurate digests, we need to know more about what's important to you."
        _s, html, text = build_fall_check_no_kids_email('Priya')
        assert urgency in text
        assert urgency in html

    def test_no_confirm_grade_language(self):
        _s, html, text = build_fall_check_no_kids_email('Priya')
        for blob in (html, text):
            assert 'is starting' not in blob
            assert "confirm we have your kids right" not in blob

    def test_primary_cta_points_at_add_a_child(self):
        _s, html, text = build_fall_check_no_kids_email('Priya')
        assert FALL_CHECK_ADD_CHILD_URL in html
        assert FALL_CHECK_ADD_CHILD_URL in text

    def test_primary_button_says_go_to_dashboard(self):
        # Founder rewording 2026-08-03: button label changed from "Add your
        # kids" to "Go to Dashboard"; same destination.
        _s, html, text = build_fall_check_no_kids_email('Priya')
        assert 'Go to Dashboard' in html
        assert 'Go to Dashboard' in text

    def test_add_your_kids_sentence_is_its_own_boxed_callout(self):
        # Founder direction 2026-08-03: pulled out of the intro paragraph
        # into its own bordered box, matching the capability-card style.
        _s, html, text = build_fall_check_no_kids_email('Priya')
        assert FALL_CHECK_NO_KIDS_CALLOUT in html
        assert FALL_CHECK_NO_KIDS_CALLOUT in text
        # The intro paragraph itself no longer carries this sentence.
        intro_only = html.split('Hi Priya,')[1].split(
            'border-left')[0]
        assert 'Add your kids' not in intro_only

    def test_button_appears_before_the_text_us_callout(self):
        _s, html, text = build_fall_check_no_kids_email('Priya')
        for blob in (html, text):
            button_pos = blob.index('Go to Dashboard')
            sms_pos = blob.index('Text us')
            assert button_pos < sms_pos

    def test_callout_appears_before_the_button(self):
        # Founder correction 2026-08-03 (same day as the first pass): the
        # bolded "Add your kids" callout comes BEFORE the button, not after.
        _s, html, text = build_fall_check_no_kids_email('Priya')
        for blob in (html, text):
            callout_pos = blob.index(FALL_CHECK_NO_KIDS_CALLOUT)
            button_pos = blob.index('Go to Dashboard')
            assert callout_pos < button_pos

    def test_reply_to_email_footnote_directly_under_button(self):
        _s, html, text = build_fall_check_no_kids_email('Priya')
        assert 'or reply to this email' in html
        assert 'font-style:italic' in html
        # Directly under the button, before the next section starts.
        button_pos = html.index('Go to Dashboard')
        footnote_pos = html.index('or reply to this email')
        sms_pos = html.index('Text us')
        assert button_pos < footnote_pos < sms_pos
        # Text version: the line right after the button's URL line.
        button_line = [l for l in text.split('\n') if 'Go to Dashboard' in l][0]
        idx = text.split('\n').index(button_line)
        assert text.split('\n')[idx + 1] == 'or reply to this email'

    def test_sms_card_text_matches_the_has_kids_version(self):
        # "The text copy should be the same as the original version"
        # (2026-08-03): the no-kids SMS card must use the identical
        # title/body as build_fall_check_email's card, not its own wording.
        _s, html, text = build_fall_check_no_kids_email('Priya')
        assert FALL_CHECK_SMS_CARD_TITLE in html
        assert FALL_CHECK_SMS_CARD_BODY in html
        assert FALL_CHECK_SMS_CARD_BODY in text

    def test_upload_card_present_and_matches_has_kids_version(self):
        # Founder correction 2026-08-03: the first version of this variant
        # left Upload out deliberately (no kid to attribute a file to);
        # founder asked for it back, same wording as the has-kids email.
        _s, html, text = build_fall_check_no_kids_email('Priya')
        assert FALL_CHECK_SMS_URL in html
        assert FALL_CHECK_UPLOAD_CARD_TITLE in html
        assert FALL_CHECK_UPLOAD_CARD_BODY in html
        assert FALL_CHECK_UPLOAD_CARD_TITLE in text
        assert FALL_CHECK_UPLOAD_URL in html
        assert FALL_CHECK_UPLOAD_URL in text

    def test_greets_by_first_name(self):
        _s, _h, text = build_fall_check_no_kids_email('Priya Patel')
        assert text.startswith('Hi Priya,')

    def test_blank_name_falls_back_to_there(self):
        _s, _h, text = build_fall_check_no_kids_email('')
        assert text.startswith('Hi there,')

    def test_no_emdashes(self):
        _s, html, text = build_fall_check_no_kids_email('Priya')
        for blob in (html, text):
            assert '—' not in blob
            assert '&mdash;' not in blob


class TestEndpointNoKidsBranch:
    def test_zero_kid_family_now_gets_an_email_not_skipped(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('nokids@x.com', 'gnokids', 'Priya')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        # No add_child call: this account has zero registered children.
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&dry=1')
        assert r.status_code == 200
        body = r.get_json()
        emails = {f['email']: f for f in body['families_detail']}
        assert 'nokids@x.com' in emails
        fam = emails['nokids@x.com']
        assert fam['variant'] == 'no_kids'
        assert fam['email_subject'] == FALL_CHECK_NO_KIDS_SUBJECT
        assert body['no_kids_families'] == 1

    def test_zero_kid_family_counted_separately_from_families(
            self, app, temp_db, monkeypatch):
        # no_kids_families must not double-count into `families`, so the
        # existing has-kids accuracy metrics stay meaningful.
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid1 = temp_db.create_user('nokids2@x.com', 'gnokids2', 'Priya')
        temp_db.update_user(uid1, onboarding_complete=1, grandfathered=1)
        uid2 = temp_db.create_user('haskids2@x.com', 'ghaskids2', 'Sarah')
        temp_db.update_user(uid2, onboarding_complete=1, grandfathered=1)
        temp_db.add_child(uid2, 'Jack', school='Maple Street School', grade=1)
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&dry=1')
        assert r.status_code == 200
        body = r.get_json()
        assert body['no_kids_families'] == 1
        assert body['families'] == 1

    def test_zero_kid_family_execute_mutates_nothing(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('nokids3@x.com', 'gnokids3', 'Priya')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        before = dict(temp_db.get_user(uid))
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&execute=1')
        assert r.status_code == 200
        after = dict(temp_db.get_user(uid))
        assert before == after

    def test_zero_kid_family_send_calls_the_no_kids_sender(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        temp_db.create_user('nokids4@x.com', 'gnokids4', 'Priya')
        temp_db.update_user(
            temp_db.get_user_by_email('nokids4@x.com')['id'],
            onboarding_complete=1, grandfathered=1)
        import email_service
        calls = []
        monkeypatch.setattr(
            email_service, 'send_fall_check_no_kids_email',
            lambda *a, **k: calls.append((a, k)))
        # Also assert the HAS-kids sender is never called for this family.
        haskids_calls = []
        monkeypatch.setattr(
            email_service, 'send_fall_check_email',
            lambda *a, **k: haskids_calls.append((a, k)))
        client = app.test_client()
        r = client.get(
            '/admin/fall-check-email?key=secret&execute=1&send_email=1'
            '&user=nokids4@x.com')
        assert r.status_code == 200
        body = r.get_json()
        assert body['emails_sent'] == 1
        assert len(calls) == 1
        assert calls[0][0][0] == 'nokids4@x.com'
        assert len(haskids_calls) == 0

    def test_user_scope_still_works_for_no_kids_family(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        temp_db.create_user('nokids5@x.com', 'gnokids5', 'Priya')
        temp_db.update_user(
            temp_db.get_user_by_email('nokids5@x.com')['id'],
            onboarding_complete=1, grandfathered=1)
        uid2 = temp_db.create_user('haskids5@x.com', 'ghaskids5', 'Sarah')
        temp_db.update_user(uid2, onboarding_complete=1, grandfathered=1)
        temp_db.add_child(uid2, 'Jack', school='Maple Street School', grade=1)
        client = app.test_client()
        r = client.get(
            '/admin/fall-check-email?key=secret&dry=1&user=nokids5@x.com')
        assert r.status_code == 200
        body = r.get_json()
        assert len(body['families_detail']) == 1
        assert body['families_detail'][0]['email'] == 'nokids5@x.com'


class TestShowRecentAdvancesFlag:
    """2026-08-03: 40 kids got a real, early, out-of-band
    /admin/grade-advance-batch?execute=1 write (grade_advanced_at stamped
    today, weeks before the documented Aug-18 date). The fall-check preview
    correctly stops asking about an already-advanced kid, but that means
    families where EVERY kid was caught in that run got emails that
    silently omitted some or all of their kids. ?show_recent_advances=1
    reclassifies those kids as current-state confirm lines instead of
    dropping them, default OFF so the normal flow is untouched."""

    def _seed_advanced_child(self, temp_db, uid, name, grade, school):
        cid = temp_db.add_child(uid, name, school=school, grade=grade - 1)
        child = [c for c in temp_db.get_user_children(uid) if c['id'] == cid][0]
        plan = temp_db.plan_grade_advance_for_child(child)
        assert temp_db.execute_grade_advance_for_child(plan) is True
        return cid

    def test_default_off_still_drops_the_recently_advanced_kid(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('recent1@x.com', 'grecent1', 'Becky')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        self._seed_advanced_child(temp_db, uid, 'Millie', -1, 'Temple Sholom')
        client = app.test_client()
        r = client.get('/admin/fall-check-email?key=secret&dry=1')
        assert r.status_code == 200
        emails = {f['email'] for f in r.get_json()['families_detail']}
        # Nothing to say for this family with the flag off -> no email.
        assert 'recent1@x.com' not in emails

    def test_flag_on_shows_the_current_grade(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('recent2@x.com', 'grecent2', 'Becky')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        self._seed_advanced_child(temp_db, uid, 'Millie', -1, 'Temple Sholom')
        client = app.test_client()
        r = client.get(
            '/admin/fall-check-email?key=secret&dry=1'
            '&show_recent_advances=1&user=recent2@x.com')
        assert r.status_code == 200
        body = r.get_json()
        fam = body['families_detail'][0]
        assert 'Millie is starting Pre-K at Temple Sholom.' in fam['email_text']

    def test_flag_on_mixed_family_shows_advanced_plus_nudge(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('recent3@x.com', 'grecent3', 'Becky')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        self._seed_advanced_child(temp_db, uid, 'Oliver', 1, 'North Mianus School')
        temp_db.add_child(uid, 'Vivienne', school='', grade=-3)
        client = app.test_client()
        r = client.get(
            '/admin/fall-check-email?key=secret&dry=1'
            '&show_recent_advances=1&user=recent3@x.com')
        assert r.status_code == 200
        fam = r.get_json()['families_detail'][0]
        assert 'Oliver is starting 1st grade at North Mianus School.' in fam['email_text']
        assert 'Vivienne' in fam['email_text']

    def test_flag_off_does_not_affect_normal_advancing_kids(
            self, app, temp_db, monkeypatch):
        # A kid mid-preview (never advanced) must render identically with
        # the flag on or off.
        monkeypatch.setenv('ADMIN_KEY', 'secret')
        uid = temp_db.create_user('recent4@x.com', 'grecent4', 'Jordan')
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
        temp_db.add_child(uid, 'Jack', school='Maple Street School', grade=1)
        client = app.test_client()
        r_off = client.get(
            '/admin/fall-check-email?key=secret&dry=1&user=recent4@x.com')
        r_on = client.get(
            '/admin/fall-check-email?key=secret&dry=1'
            '&show_recent_advances=1&user=recent4@x.com')
        assert r_off.get_json()['families_detail'][0]['email_text'] == \
            r_on.get_json()['families_detail'][0]['email_text']
