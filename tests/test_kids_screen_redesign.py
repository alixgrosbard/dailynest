"""Kids screen redesign (2026-07-31), inside the ONBOARD_REQUIRED_FIELDS gate.

The old screen rendered ~20 tap targets for 4 required answers, and its commit
model was incoherent: two forms, three commit affordances, the button that did
the required work was the lowest-emphasis control on the page, and the
highest-emphasis one was disabled until a checkbox was ticked.

What these tests pin:
  - the four required fields are still enforced SERVER-SIDE;
  - a validation failure re-renders with what the parent typed, instead of
    redirecting to an empty form;
  - "That's everyone" stamps roster_confirmed_at, the skip path does not, so
    roster_confirmed_at IS NULL still means "skipped or unfinished";
  - the four optional fields that left the screen are no longer READ from the
    form when the flag is on (and are still read when it's off);
  - a camp typed into the one collapsed line still populates children.camp;
  - flag-off renders the old screen, unchanged.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


def _post(app, uid, data):
    from flask import session
    with app.test_request_context('/onboard/children', method='POST', data=data):
        session['user_id'] = uid
        return ws.onboard_children()


def _get(app, uid):
    from flask import session
    with app.test_request_context('/onboard/children', method='GET'):
        session['user_id'] = uid
        return ws.onboard_children()


def _on(monkeypatch):
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')


def _off(monkeypatch):
    monkeypatch.delenv('ONBOARD_REQUIRED_FIELDS', raising=False)


# ---------------- required fields still enforced ----------------

class TestRequiredFieldsStillEnforced:
    def test_missing_school_does_not_add(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k1@x.com', 'k1', 'P')
        _post(app, uid, {'name': 'Emma', 'grade': '2', 'action': 'add'})
        assert temp_db.get_user_children(uid) == []

    def test_missing_grade_does_not_add(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k2@x.com', 'k2', 'P')
        _post(app, uid, {'name': 'Emma', 'school': 'PS 234', 'action': 'add'})
        assert temp_db.get_user_children(uid) == []

    def test_both_present_adds(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k3@x.com', 'k3', 'P')
        _post(app, uid, {'name': 'Emma', 'school': 'PS 234', 'grade': '2',
                         'action': 'add'})
        kids = temp_db.get_user_children(uid)
        assert len(kids) == 1 and kids[0]['grade'] == 2

    def test_the_primary_button_is_also_validated(self, app, temp_db, monkeypatch):
        """"That's everyone" must not be a way around the required fields."""
        _on(monkeypatch)
        uid = temp_db.create_user('k4@x.com', 'k4', 'P')
        html = _post(app, uid, {'name': 'Emma', 'action': 'done'})
        assert isinstance(html, str)  # re-rendered, not redirected forward
        assert temp_db.get_user_children(uid) == []
        assert not temp_db.get_user(uid).get('roster_confirmed_at')


# ---------------- validation preserves what she typed ----------------

class TestValidationDoesNotWipeTheForm:
    def test_submitted_values_come_back(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        monkeypatch.setattr(ws, '_in_summer_months', lambda now=None: True)
        uid = temp_db.create_user('k5@x.com', 'k5', 'P')
        html = _post(app, uid, {
            'name': 'Emma', 'nicknames': 'Em, Emmy', 'school': 'PS 234',
            'program_name_0': 'Camp Vega', 'action': 'add',
        })  # grade missing
        assert 'value="Emma"' in html
        assert 'Em, Emmy' in html
        assert 'PS 234' in html
        assert 'Camp Vega' in html

    def test_selected_grade_stays_selected(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k6@x.com', 'k6', 'P')
        html = _post(app, uid, {'name': 'Emma', 'grade': '5', 'action': 'add'})
        assert 'value="5" selected' in html

    def test_flash_names_only_what_is_missing(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k7@x.com', 'k7', 'P')
        html = _post(app, uid, {'name': 'Emma', 'school': 'PS 234',
                                'action': 'add'})
        assert 'Add grade for Emma' in html
        assert 'Add school and grade' not in html


# ---------------- the button stamps, the skip link does not ----------------

class TestRosterConfirmSurvivesWithoutTheCheckbox:
    def test_thats_everyone_stamps(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k8@x.com', 'k8', 'P')
        resp = _post(app, uid, {'name': 'Emma', 'school': 'PS 234',
                                'grade': '2', 'action': 'done'})
        assert resp.status_code == 302
        assert '/onboard/schedule' in resp.headers['Location']
        assert temp_db.get_user(uid).get('roster_confirmed_at')

    def test_thats_everyone_stamps_with_an_empty_form(self, app, temp_db, monkeypatch):
        """A parent who already added her kids and typed nothing new still
        affirms the roster. Zero-kid + confirmed stays a valid signal."""
        _on(monkeypatch)
        uid = temp_db.create_user('k9@x.com', 'k9', 'P')
        resp = _post(app, uid, {'action': 'done'})
        assert resp.status_code == 302
        assert temp_db.get_user(uid).get('roster_confirmed_at')

    def test_add_another_kid_does_not_stamp(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k10@x.com', 'k10', 'P')
        resp = _post(app, uid, {'name': 'Emma', 'school': 'PS 234',
                                'grade': '2', 'action': 'add'})
        assert resp.status_code == 302
        assert '/onboard/children' in resp.headers['Location']
        assert not temp_db.get_user(uid).get('roster_confirmed_at')

    def test_skip_link_is_a_plain_get_that_stamps_nothing(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k11@x.com', 'k11', 'P')
        html = _get(app, uid)
        assert "I'll add my kids later" in html
        # No confirm() dialog: a native "dailynest.io says" modal on a phone
        # reads as a browser error, not as our product.
        assert 'confirm(' not in html
        assert not temp_db.get_user(uid).get('roster_confirmed_at')

    def test_continue_route_still_stamps(self, app, temp_db, monkeypatch):
        """roster_confirmed_at is read in four other places, so the flag-off
        Continue button must keep stamping it."""
        from flask import session
        _off(monkeypatch)
        uid = temp_db.create_user('k12@x.com', 'k12', 'P')
        with app.test_request_context('/onboard/children/continue',
                                      method='POST',
                                      data={'roster_confirmed': '1'}):
            session['user_id'] = uid
            resp = ws.onboard_children_continue()
        assert resp.status_code == 302
        assert temp_db.get_user(uid).get('roster_confirmed_at')


# ---------------- the optional fields left the screen ----------------

_OPTIONAL = {'class_identifier': 'Mrs. Lee', 'activities': 'ballet',
             'allergies': 'peanuts', 'keywords': 'Oak Room'}


class TestOptionalFieldsNoLongerRead:
    def test_flag_on_ignores_them(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k13@x.com', 'k13', 'P')
        data = {'name': 'Emma', 'school': 'PS 234', 'grade': '2',
                'action': 'add'}
        data.update(_OPTIONAL)
        _post(app, uid, data)
        kid = temp_db.get_user_children(uid)[0]
        assert not kid.get('class_identifier')
        assert not kid.get('activities')
        assert not kid.get('allergies')
        assert not kid.get('keywords')

    def test_flag_off_still_reads_them(self, app, temp_db, monkeypatch):
        _off(monkeypatch)
        uid = temp_db.create_user('k14@x.com', 'k14', 'P')
        data = {'name': 'Emma'}
        data.update(_OPTIONAL)
        _post(app, uid, data)
        kid = temp_db.get_user_children(uid)[0]
        assert kid.get('class_identifier') == 'Mrs. Lee'
        assert kid.get('activities') == ['ballet']
        assert kid.get('allergies') == ['peanuts']
        assert kid.get('keywords') == ['Oak Room']

    def test_they_are_not_on_the_rendered_form(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k15@x.com', 'k15', 'P')
        html = _get(app, uid)
        for field in _OPTIONAL:
            assert f'name="{field}"' not in html


# ---------------- camps: one line, summer only, still feeds children.camp ----

class TestCampCollapsesToOneLine:
    def test_camp_populates_children_camp(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        monkeypatch.setattr(ws, '_in_summer_months', lambda now=None: True)
        uid = temp_db.create_user('k16@x.com', 'k16', 'P')
        _post(app, uid, {'name': 'Emma', 'school': 'PS 234', 'grade': '2',
                         'program_name_0': 'Camp Vega',
                         'program_type_0': 'day_camp', 'action': 'add'})
        kid = temp_db.get_user_children(uid)[0]
        assert kid['camp'] == 'Camp Vega'

    def test_blank_camp_leaves_it_null(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        monkeypatch.setattr(ws, '_in_summer_months', lambda now=None: True)
        uid = temp_db.create_user('k17@x.com', 'k17', 'P')
        _post(app, uid, {'name': 'Emma', 'school': 'PS 234', 'grade': '2',
                         'program_name_0': '', 'program_type_0': 'day_camp',
                         'action': 'add'})
        assert not temp_db.get_user_children(uid)[0]['camp']

    def test_camp_line_is_summer_only(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k18@x.com', 'k18', 'P')
        monkeypatch.setattr(ws, '_in_summer_months', lambda now=None: False)
        assert 'Camp or program this summer' not in _get(app, uid)
        monkeypatch.setattr(ws, '_in_summer_months', lambda now=None: True)
        assert 'Camp or program this summer' in _get(app, uid)

    def test_the_five_type_pills_are_gone(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        monkeypatch.setattr(ws, '_in_summer_months', lambda now=None: True)
        uid = temp_db.create_user('k19@x.com', 'k19', 'P')
        html = _get(app, uid)
        assert 'Sleepaway' not in html
        assert 'Sports League/Team' not in html
        assert 'program_name_1' not in html


# ---------------- second kid: chip + school prefill ----------------

class TestSecondKidGetsTheSchoolPrefilled:
    def test_saved_kid_renders_as_a_chip_and_prefills(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k20@x.com', 'k20', 'P')
        _post(app, uid, {'name': 'Emma', 'school': 'PS 234', 'grade': '2',
                         'action': 'add'})
        html = _get(app, uid)
        assert 'Emma' in html
        assert '2nd grade' in html          # chip reads name, grade, school
        assert 'Same school as Emma. Change it if it&#39;s different.' in html \
            or "Same school as Emma. Change it if it's different." in html
        assert 'value="PS 234"' in html     # school input prefilled

    def test_prefill_follows_the_most_recent_kid_not_alphabetical(
            self, app, temp_db, monkeypatch):
        """get_user_children sorts by NAME, so a second kid whose name sorts
        first must not hand its school to the prefill."""
        _on(monkeypatch)
        uid = temp_db.create_user('k21@x.com', 'k21', 'P')
        temp_db.add_child(uid, 'Zoe', school='Old School', grade=4)
        import time
        time.sleep(1.05)  # created_at has 1-second resolution
        temp_db.add_child(uid, 'Aaron', school='New School', grade=1)
        html = _get(app, uid)
        assert 'value="New School"' in html
        assert 'Same school as Aaron' in html

    def test_the_removed_back_button_is_gone(self, app, temp_db, monkeypatch):
        """It pointed at onboard/start.html, whose only control points back
        here. A loop, and a new user has never seen that screen."""
        _on(monkeypatch)
        uid = temp_db.create_user('k22@x.com', 'k22', 'P')
        html = _get(app, uid)
        assert '>Back</a>' not in html


# ---------------- the coral-at-no-mistake elements are gone ----------------

class TestNothingIsErrorColoredAtAParentWhoHasDoneNothingWrong:
    def test_no_checkbox_no_disabled_button_no_blocker_hint(
            self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k23@x.com', 'k23', 'P')
        html = _get(app, uid)
        assert 'roster_confirmed' not in html
        assert 'roster-confirm' not in html
        assert 'blocker-hint' not in html
        assert 'disabled' not in html

    def test_the_primary_button_is_the_affirmation(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k24@x.com', 'k24', 'P')
        html = _get(app, uid)
        assert "That's everyone" in html
        assert '+ Add another kid' in html


# ---------------- progress bar ----------------

class TestProgressBar:
    def test_renders_two_segments_one_filled(self, app, temp_db, monkeypatch):
        _on(monkeypatch)
        uid = temp_db.create_user('k25@x.com', 'k25', 'P')
        html = _get(app, uid)
        assert html.count('onboard-progress-seg') >= 2
        assert 'is-filled' in html
        assert 'aria-label="Step 1 of 2"' in html


# ---------------- flag off is the old screen ----------------

class TestFlagOffIsUnchanged:
    def test_old_screen_renders(self, app, temp_db, monkeypatch):
        _off(monkeypatch)
        uid = temp_db.create_user('k26@x.com', 'k26', 'P')
        html = _get(app, uid)
        assert 'Add a child' in html
        assert 'Camps &amp; programs' in html
        assert 'roster_confirmed' in html
        assert 'Helps DailyNest filter out events meant for other grades.' in html

    def test_old_screen_has_no_redesign_markers(self, app, temp_db, monkeypatch):
        _off(monkeypatch)
        uid = temp_db.create_user('k27@x.com', 'k27', 'P')
        html = _get(app, uid)
        assert "That's everyone" not in html
        assert 'onboard-progress-seg' not in html

    def test_missing_school_still_adds_when_off(self, app, temp_db, monkeypatch):
        _off(monkeypatch)
        uid = temp_db.create_user('k28@x.com', 'k28', 'P')
        resp = _post(app, uid, {'name': 'Emma'})
        assert resp.status_code == 302
        assert len(temp_db.get_user_children(uid)) == 1


# ---------------- start.html is a resume screen ----------------

class TestStartScreenIsAResumeScreen:
    def _src(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'templates',
                            'onboard', 'start.html')
        with open(path, encoding='utf-8') as f:
            return f.read()

    def test_does_not_greet_a_returning_user_as_brand_new(self):
        assert 'Welcome to DailyNest</h1>' not in self._src()

    def test_no_our_ai(self):
        assert 'our ai' not in self._src().lower()

    def test_resume_copy(self):
        src = self._src()
        assert 'Pick up' in src
        assert 'Your Gmail is connected.' in src
        assert 'Two quick questions' in src


# ---------------- founder ruling: point at the Dashboard, not Settings ----

def test_roster_copy_points_at_the_dashboard():
    path = os.path.join(os.path.dirname(__file__), '..', 'templates',
                        'onboard', 'children.html')
    with open(path, encoding='utf-8') as f:
        src = f.read()
    assert 'add more anytime in your Dashboard' in src
    assert 'add more anytime in Settings' not in src
