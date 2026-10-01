"""school_calendar_search.py — offline. No network, no real model call.

The nightly per-school web search: finds a school's public calendar when
mail never carried one, verifies it is the right school/campus/year
through school_calendar's own trust rules, and reports to the founder
once a night. Every test here stubs the Anthropic client and any HTTP the
underlying school_calendar helpers would otherwise make.
"""
import json
import os
import sys
from datetime import date, datetime

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import school_calendar as sc
import school_calendar_search as scs
from database import Database

TODAY = '2026-09-27'


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    # Run-now tokens and the day claim live in app_state, in DATABASE_PATH.
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    for k in ('SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_FLEET',
              'SCHOOL_CALENDAR_LOOKUP', 'SCHOOL_CALENDAR_ACCOUNTS',
              'SCHOOL_CALENDAR_WEB_SEARCH', 'SCHOOL_CALENDAR_WEB_SEARCH_EXECUTE',
              'SCHOOL_CALENDAR_WEB_SEARCH_RUN_NOW',
              'SCHOOL_CALENDAR_SEARCH_MAX_SCHOOLS',
              'SCHOOL_CALENDAR_SEARCH_MAX_SECONDS',
              'SCHOOL_CALENDAR_SEARCH_MODEL', 'ANTHROPIC_API_KEY',
              'SCHOOL_CALENDAR_SEARCH_VENDOR', 'OPENAI_API_KEY'):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture()
def tmp(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    return tmp_path


def _db(tmp_dir, name='search.db'):
    return Database(db_path=os.path.join(str(tmp_dir), name))


def _family(db, school, tz='America/New_York', email=None, grade=None):
    email = email or ('parent-%s@example.com' % abs(hash(school)))
    uid = db.create_user(email, 'g-' + email, 'Parent')
    with db._connection() as conn:
        conn.execute('UPDATE users SET timezone = ? WHERE id = ?', (tz, uid))
        conn.commit()
    db.add_child(uid, 'Kid', school=school, grade=grade)
    return uid


def _no_ics_anywhere(url, timeout=15):
    return '', 'text/html', 'http_404'


def _fake_claude(dates):
    def _call(_prompt):
        return json.dumps({'dates': dates})
    return _call


# ---------------------------------------------------------------------------
# thinness
# ---------------------------------------------------------------------------

class TestThinness:
    def test_no_calendar_is_thin(self):
        assert scs.school_needs_search(None, None, TODAY) is True

    def test_past_only_calendar_is_thin(self, tmp):
        db = _db(tmp)
        sc.apply_dates(db, 'oldschool', 'Old School', [
            {'date': '2026-01-05', 'title': 'Winter break - school closed',
             'kind': 'no_school'},
        ], source='web')
        cal = db.get_school_calendar_by_key('oldschool')
        assert scs.school_needs_search(db, cal, TODAY) is True

    def test_one_upcoming_closure_in_60_days_is_not_thin(self, tmp):
        db = _db(tmp)
        sc.apply_dates(db, 'nearby', 'Nearby School', [
            {'date': '2026-10-20', 'title': 'Conference day - no classes',
             'kind': 'conference'},
        ], source='web')
        cal = db.get_school_calendar_by_key('nearby')
        assert scs.school_needs_search(db, cal, TODAY) is False

    def test_three_later_this_year_is_not_thin(self, tmp):
        db = _db(tmp)
        sc.apply_dates(db, 'farout', 'Far Out School', [
            {'date': '2026-12-15', 'title': 'Winter recess - school closed',
             'kind': 'no_school'},
            {'date': '2027-01-18', 'title': 'MLK Day - school closed',
             'kind': 'no_school'},
            {'date': '2027-02-15', 'title': 'Presidents Day - school closed',
             'kind': 'no_school'},
        ], source='web')
        cal = db.get_school_calendar_by_key('farout')
        assert scs.school_needs_search(db, cal, TODAY) is False

    def test_two_later_this_year_and_nothing_near_is_still_thin(self, tmp):
        db = _db(tmp)
        sc.apply_dates(db, 'thin2', 'Thin Two School', [
            {'date': '2026-12-15', 'title': 'Winter recess - school closed',
             'kind': 'no_school'},
            {'date': '2027-01-18', 'title': 'MLK Day - school closed',
             'kind': 'no_school'},
        ], source='web')
        cal = db.get_school_calendar_by_key('thin2')
        assert scs.school_needs_search(db, cal, TODAY) is True


def test_in_season():
    assert scs.in_season('2026-06-01') is False
    assert scs.in_season('2026-07-15') is False
    assert scs.in_season('2026-08-14') is False
    assert scs.in_season('2026-08-15') is True
    assert scs.in_season('2026-09-27') is True
    assert scs.in_season('2027-05-01') is True


# ---------------------------------------------------------------------------
# search_targets: cooldown + vague names
# ---------------------------------------------------------------------------

class TestSearchTargets:
    def test_generic_name_is_skipped(self, tmp):
        db = _db(tmp)
        _family(db, 'Elementary School')
        targets = scs.search_targets(db, TODAY)
        assert targets == []
        skipped = scs.search_targets(db, TODAY, include_skipped=True)
        assert skipped[0]['skip_reason'] == 'name_too_vague'

    def test_ps_number_is_not_vague(self, tmp):
        db = _db(tmp)
        _family(db, 'PS 198')
        targets = scs.search_targets(db, TODAY)
        assert len(targets) == 1
        assert targets[0]['skip_reason'] == ''

    def test_fourteen_day_cooldown_excludes_recent_search(self, tmp):
        db = _db(tmp)
        _family(db, 'Riverside Elementary')
        memory = {'riverside': {
            'searched_at': '2026-09-20T02:00:00', 'outcome': 'not_found'}}
        scs._save_memory(memory)
        targets = scs.search_targets(db, TODAY)
        assert targets == []
        skipped = scs.search_targets(db, TODAY, include_skipped=True)
        assert skipped[0]['skip_reason'] == 'recently_searched'

    def test_cooldown_expires_after_14_days(self, tmp):
        db = _db(tmp)
        _family(db, 'Riverside Elementary')
        scs._save_memory({'riverside': {
            'searched_at': '2026-09-01T02:00:00', 'outcome': 'not_found'}})
        targets = scs.search_targets(db, TODAY)
        assert len(targets) == 1

    def test_not_thin_school_is_excluded(self, tmp):
        db = _db(tmp)
        _family(db, 'Covered School', tz='America/New_York')
        sc.apply_dates(db, 'covered-school', 'Covered School', [
            {'date': '2026-10-20', 'title': 'Conference day',
             'kind': 'conference'},
        ], source='web')
        targets = scs.search_targets(db, TODAY)
        assert targets == []

    def test_most_families_first(self, tmp):
        db = _db(tmp)
        _family(db, 'Riverside Elementary', email='a@example.com')
        _family(db, 'Riverside Elementary', email='b@example.com')
        _family(db, 'Maple Hollow Elementary', email='c@example.com')
        targets = scs.search_targets(db, TODAY)
        assert [t['school'] for t in targets] == [
            'Riverside Elementary', 'Maple Hollow Elementary']

    def test_sender_domains_collected_via_user_context(self, tmp):
        db = _db(tmp)
        uid = _family(db, 'Riverside Elementary')
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO processed_emails (user_id, email_id, subject, sender) "
                "VALUES (?, 'msg1', 'Riverside newsletter', 'office@riverside.org')",
                (uid,))
            conn.commit()
        targets = scs.search_targets(db, TODAY)
        assert 'riverside.org' in targets[0]['sender_domains']


# ---------------------------------------------------------------------------
# identity / verify
# ---------------------------------------------------------------------------

class TestVerify:
    def _hints(self, tz='America/New_York', domains=()):
        return {'timezones': [tz], 'grades': [], 'sender_domains': set(domains)}

    def test_identity_passes_via_sender_domain(self):
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://riverside.k12.ny.us',
            'state': 'NY'}]}
        hints = self._hints(domains={'mail.riverside.k12.ny.us'})
        out = scs.verify('Riverside Elementary', hints, parsed, [])
        assert out['outcome'] == 'verified'
        assert out['domain'] == 'riverside.k12.ny.us'

    def test_identity_passes_via_inbox_school_domain(self):
        parsed = {'candidates': [{
            'name': 'Maple Hollow Elementary',
            'official_website': 'https://maplehollowschool.org',
            'state': 'NY'}]}
        hints = self._hints()
        out = scs.verify('Maple Hollow Elementary', hints, parsed, [])
        assert out['outcome'] == 'verified'
        assert out['domain'] == 'maplehollowschool.org'

    def test_identity_fails_for_unrelated_domain(self):
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://somebrand.com',
            'state': 'NY'}]}
        hints = self._hints()
        out = scs.verify('Riverside Elementary', hints, parsed, [])
        assert out['outcome'] == 'no_official_site'

    def test_wrong_state(self):
        parsed = {'candidates': [{
            'name': 'Waverly Park',
            'official_website': 'https://waverlypark.org',
            'state': 'NY'}]}
        hints = self._hints(tz='America/Chicago',
                            domains={'mail.waverlypark.org'})
        out = scs.verify('Waverly Park', hints, parsed, [])
        assert out['outcome'] == 'wrong_state'

    def test_ambiguous_two_candidates_both_valid(self):
        parsed = {'candidates': [
            {'name': 'Riverside Elementary (A)',
             'official_website': 'https://riverside-a.k12.ny.us', 'state': 'NY'},
            {'name': 'Riverside Elementary (B)',
             'official_website': 'https://riverside-b.k12.ny.us', 'state': 'NY'},
        ]}
        hints = self._hints(domains={'riverside-a.k12.ny.us',
                                     'riverside-b.k12.ny.us'})
        out = scs.verify('Riverside Elementary', hints, parsed, [])
        assert out['outcome'] == 'ambiguous'

    def test_multi_campus_with_no_match_is_ambiguous(self):
        parsed = {'candidates': [{
            'name': 'Lakeside School',
            'official_website': 'https://lakeside.org',
            'state': 'NY', 'campuses': ['Eastside Lower Campus',
                                         'Westside Upper Campus']}]}
        hints = self._hints(domains={'lakeside.org'})
        out = scs.verify('Lakeside School', hints, parsed, [])
        assert out['outcome'] == 'ambiguous'

    def test_multi_campus_with_a_match_is_verified(self):
        parsed = {'candidates': [{
            'name': 'Lakeside School',
            'official_website': 'https://lakeside.org',
            'state': 'NY', 'campuses': ['Eastside Lower Campus',
                                         'Westside Upper Campus']}]}
        hints = self._hints(domains={'lakeside.org'})
        out = scs.verify('Lakeside Eastside', hints, parsed,
                         ['https://lakeside.org/'])
        assert out['outcome'] == 'verified'

    def test_sender_domain_alone_without_search_sighting_fails(self):
        # The family hears from lakeside.org, but the search never showed
        # a page there: a model-named site is a guess, not a proof.
        parsed = {'candidates': [{
            'name': 'Lakeside School',
            'official_website': 'https://lakeside.org',
            'state': 'NY'}]}
        hints = self._hints(domains={'lakeside.org'})
        out = scs.verify('Lakeside Eastside', hints, parsed, [])
        assert out['outcome'] == 'no_official_site'

    def test_messaging_platform_is_never_the_school(self):
        parsed = {'candidates': [{
            'name': 'Lakeside School',
            'official_website': 'https://www.parentsquare.com',
            'state': 'NY'}]}
        hints = self._hints(domains={'parentsquare.com'})
        out = scs.verify('Lakeside School', hints, parsed,
                         ['https://www.parentsquare.com/'])
        assert out['outcome'] == 'no_official_site'

    def test_login_only(self):
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://riverside.k12.ny.us',
            'state': 'NY', 'calendar_is_login_only': True,
            'calendar_urls': []}]}
        hints = self._hints(domains={'riverside.k12.ny.us'})
        out = scs.verify('Riverside Elementary', hints, parsed, [])
        assert out['outcome'] == 'login_only'

    def test_url_on_foreign_host_is_dropped(self):
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://riverside.k12.ny.us',
            'state': 'NY',
            'calendar_urls': ['https://someoneelse.com/calendar.pdf']}]}
        hints = self._hints(domains={'riverside.k12.ny.us'})
        out = scs.verify('Riverside Elementary', hints, parsed, [])
        assert out['outcome'] == 'verified'
        assert out['calendar_urls'] == []
        assert out['dropped_urls'] == 1

    def test_hallucinated_url_not_seen_and_not_on_domain_is_dropped(self):
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://riverside.k12.ny.us',
            'state': 'NY',
            'calendar_urls': ['https://riverside-fake-cdn.example/cal.pdf']}]}
        hints = self._hints(domains={'riverside.k12.ny.us'})
        out = scs.verify('Riverside Elementary', hints, parsed, [])
        assert out['calendar_urls'] == []
        assert out['dropped_urls'] == 1

    def test_off_site_url_is_dropped_even_when_search_returned_it(self):
        # Another host's calendar may be another school's year; only the
        # school's own site is followed from a search.
        seen = ['https://riverside.k12.ny.us/',
                'https://cdn.finalsite.net/riverside/calendar.pdf']
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://riverside.k12.ny.us',
            'state': 'NY', 'calendar_urls': seen[1:]}]}
        hints = self._hints(domains={'riverside.k12.ny.us'})
        out = scs.verify('Riverside Elementary', hints, parsed, seen)
        assert out['outcome'] == 'verified'
        assert out['calendar_urls'] == []
        assert out['dropped_urls'] == 1

    def test_parent_district_site_url_is_kept(self):
        parsed = {'candidates': [{
            'name': 'Lincoln Elementary',
            'official_website': 'https://lincoln.springfieldschools.org',
            'state': 'IL',
            'calendar_urls': ['https://springfieldschools.org/calendar.pdf']}]}
        out = scs.verify('Lincoln Elementary',
                         self._hints(tz='America/Chicago',
                                     domains={'lincoln.springfieldschools.org'}),
                         parsed, ['https://lincoln.springfieldschools.org/'])
        assert out['calendar_urls'] == [
            'https://springfieldschools.org/calendar.pdf']

    def test_no_candidates_is_not_found(self):
        out = scs.verify('Nowhere School', self._hints(), {'candidates': []}, [])
        assert out['outcome'] == 'not_found'

    def test_refused_host(self):
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://www.facebook.com/riverside',
            'state': 'NY'}]}
        hints = self._hints(domains={'riverside.k12.ny.us'})
        out = scs.verify('Riverside Elementary', hints, parsed, [])
        assert out['outcome'] == 'no_official_site'


# ---------------------------------------------------------------------------
# fetch_and_store
# ---------------------------------------------------------------------------

GOOD_PAGE_TEXT = (
    'Riverside Elementary School Calendar 2026-2027\n'
    'September 21: Yom Kippur - school closed\n'
    'October 12: Indigenous Peoples Day - school closed\n'
    'November 25-27: Thanksgiving recess - school closed\n'
)

LAST_YEAR_PAGE_TEXT = (
    'Riverside Elementary School Calendar 2025-2026\n'
    'September 21: Yom Kippur - school closed\n'
    'October 12: Indigenous Peoples Day - school closed\n'
    'November 25-27: Thanksgiving recess - school closed\n'
)


def _good_verified():
    return {
        'outcome': 'verified', 'domain': 'riverside.org',
        'name': 'Riverside Elementary', 'city': 'Riverside', 'state': 'NY',
        'zip': '10583', 'calendar_urls': ['https://riverside.org/calendar'],
        'dropped_urls': 0, 'street_address': '',
    }


class TestFetchAndStore:
    def test_good_calendar_is_saved_and_readable_back(self, tmp, monkeypatch):
        db = _db(tmp)
        monkeypatch.setattr(sc, 'fetch_document_text',
                            lambda url, http_get=None: (
                                (GOOD_PAGE_TEXT, 'ok')
                                if url == 'https://riverside.org/calendar'
                                else ('', 'http_404')))
        claude_call = _fake_claude([
            {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
             'kind': 'no_school'},
            {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
             'kind': 'no_school'},
            {'date': '2026-11-25', 'end_date': '2026-11-27',
             'title': 'Thanksgiving recess - school closed', 'kind': 'no_school'},
        ])
        result = scs.fetch_and_store(
            db, 'Riverside Elementary', _good_verified(), execute=True,
            as_of=TODAY, http_get=_no_ics_anywhere, claude_call=claude_call)
        assert result['outcome'] == 'needs_confirm'
        assert result['stored'] is False
        assert result['n_structure'] == 3
        assert result['source_url'] == 'https://riverside.org/calendar'
        assert db.get_school_calendar_by_key('riverside') is None

    def test_last_years_calendar_fails_check_and_stores_nothing(self, tmp, monkeypatch):
        db = _db(tmp)
        monkeypatch.setattr(sc, 'fetch_document_text',
                            lambda url, http_get=None: (
                                (LAST_YEAR_PAGE_TEXT, 'ok')
                                if url == 'https://riverside.org/calendar'
                                else ('', 'http_404')))
        claude_call = _fake_claude([
            {'date': '2025-09-21', 'title': 'Yom Kippur - school closed',
             'kind': 'no_school'},
            {'date': '2025-10-12', 'title': 'Indigenous Peoples Day - school closed',
             'kind': 'no_school'},
            {'date': '2025-11-25', 'end_date': '2025-11-27',
             'title': 'Thanksgiving recess - school closed', 'kind': 'no_school'},
        ])
        result = scs.fetch_and_store(
            db, 'Riverside Elementary', _good_verified(), execute=True,
            as_of=TODAY, http_get=_no_ics_anywhere, claude_call=claude_call)
        assert result['outcome'] == 'failed_check'
        assert result['stored'] is False
        assert db.get_school_calendar_by_key('riverside') is None

    def test_dry_run_writes_nothing(self, tmp, monkeypatch):
        db = _db(tmp)
        monkeypatch.setattr(sc, 'fetch_document_text',
                            lambda url, http_get=None: (
                                (GOOD_PAGE_TEXT, 'ok')
                                if url == 'https://riverside.org/calendar'
                                else ('', 'http_404')))
        claude_call = _fake_claude([
            {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
             'kind': 'no_school'},
            {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
             'kind': 'no_school'},
            {'date': '2026-11-25', 'end_date': '2026-11-27',
             'title': 'Thanksgiving recess - school closed', 'kind': 'no_school'},
        ])
        calls = []
        import school_location
        monkeypatch.setattr(
            school_location, 'remember_school_location',
            lambda *a, **k: calls.append(a), raising=False)
        result = scs.fetch_and_store(
            db, 'Riverside Elementary', _good_verified(), execute=False,
            as_of=TODAY, http_get=_no_ics_anywhere, claude_call=claude_call)
        assert result['outcome'] == 'would_save'
        assert result['stored'] is False
        assert db.get_school_calendar_by_key('riverside') is None
        assert calls == []

    def test_existing_calendar_with_upcoming_dates_is_never_overwritten(
            self, tmp, monkeypatch):
        db = _db(tmp)
        sc.apply_dates(db, 'riverside', 'Riverside Elementary', [
            {'date': '2026-10-20', 'title': 'Conference day',
             'kind': 'conference'},
        ], source='web')
        monkeypatch.setattr(
            sc, 'fetch_document_text',
            lambda *a, **k: (_ for _ in ()).throw(
                AssertionError('should never fetch — the school is not thin')))
        result = scs.fetch_and_store(
            db, 'Riverside Elementary', _good_verified(), execute=True,
            as_of=TODAY, http_get=_no_ics_anywhere)
        assert result['outcome'] == 'skipped_no_longer_thin'
        assert result['stored'] is False

    def test_zip_verified_only_on_homepage_text(self, tmp, monkeypatch):
        monkeypatch.setattr(
            sc, 'fetch_document_text',
            lambda url, http_get=None: (
                ('Welcome to Riverside Elementary. Zip 10583.', 'ok')
                if url == 'https://riverside.org' else ('', 'http_404')))
        assert scs.zip_verified('10583', 'riverside.org') is True
        assert scs.zip_verified('99999', 'riverside.org') is False

    def test_zip_never_verified_off_domain_pages(self, monkeypatch):
        monkeypatch.setattr(sc, 'fetch_document_text',
                            lambda url, http_get=None: ('', 'http_404'))
        assert scs.zip_verified('10583', 'riverside.org') is False


# ---------------------------------------------------------------------------
# run_nightly / provider errors / report
# ---------------------------------------------------------------------------

class _FakeExc(Exception):
    def __init__(self, msg, status_code=None):
        super().__init__(msg)
        self.status_code = status_code


class TestRunNightly:
    def test_provider_errors_increment_failures_and_report_not_working(
            self, tmp, monkeypatch):
        db = _db(tmp)
        _family(db, 'Riverside Elementary')

        def _boom(*a, **k):
            return None, [], 'missing_api_key'
        monkeypatch.setattr(scs, 'web_search', _boom)
        summary = scs.run_nightly(db, now_utc=datetime(2026, 9, 27),
                                  execute=False)
        assert summary['provider_errors'] == 1
        assert summary['failures_consecutive'] == 1
        built = scs.report_email(summary)
        assert built is not None
        subject, body = built
        assert 'DRY RUN' in body
        assert 'Search is not working' in body
        assert 'API key is missing' in body

    def test_three_consecutive_nights_of_failure_trips_not_working(self, tmp):
        scs._save_memory({'_failures': 2})
        summary = {'dry_run': True, 'schools': [], 'saved': 0,
                  'ambiguous': 0, 'failed_check': 0, 'no_public_calendar': 0,
                  'provider_errors': 0, 'failures_consecutive': 3}
        built = scs.report_email(summary)
        assert built is not None
        assert 'Search is not working' in built[1]

    def test_empty_night_sends_nothing(self):
        summary = {'dry_run': True, 'schools': [], 'saved': 0,
                  'ambiguous': 0, 'failed_check': 0, 'no_public_calendar': 0,
                  'provider_errors': 0, 'failures_consecutive': 0}
        assert scs.report_email(summary) is None

    def test_two_provider_errors_stop_the_night_early(self, tmp, monkeypatch):
        db = _db(tmp)
        _family(db, 'Riverside Elementary', email='a@example.com')
        _family(db, 'Maple Hollow Elementary', email='b@example.com')
        _family(db, 'PS 198', email='c@example.com')
        calls = []

        def _boom(school, *a, **k):
            calls.append(school)
            return None, [], 'timeout'
        monkeypatch.setattr(scs, 'web_search', _boom)
        summary = scs.run_nightly(db, now_utc=datetime(2026, 9, 27),
                                  execute=False)
        assert summary['stopped_by'] == 'provider_errors'
        assert len(calls) == 2

    def test_saved_school_end_to_end_through_run_nightly(self, tmp, monkeypatch):
        db = _db(tmp)
        _family(db, 'Riverside Elementary')
        parsed = {'candidates': [{
            'name': 'Riverside Elementary',
            'official_website': 'https://riverside.org',
            'city': 'Riverside', 'state': 'NY', 'zip': '10583',
            'calendar_urls': ['https://riverside.org/calendar'],
        }]}
        monkeypatch.setattr(scs, 'web_search',
                            lambda *a, **k: (parsed, [], None))
        monkeypatch.setattr(
            sc, 'fetch_document_text',
            lambda url, http_get=None: (
                (GOOD_PAGE_TEXT, 'ok')
                if url == 'https://riverside.org/calendar'
                else ('', 'http_404')))
        claude_call = _fake_claude([
            {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
             'kind': 'no_school'},
            {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
             'kind': 'no_school'},
            {'date': '2026-11-25', 'end_date': '2026-11-27',
             'title': 'Thanksgiving recess - school closed', 'kind': 'no_school'},
        ])
        summary = scs.run_nightly(
            db, now_utc=datetime(2026, 9, 27), execute=True,
            http_get=_no_ics_anywhere, claude_call=claude_call)
        assert summary['saved'] == 0
        assert summary['to_confirm'] == 1
        assert db.get_school_calendar_by_key('riverside') is None
        subject, body = scs.report_email(summary)
        assert 'Please confirm' in body
        assert 'Saved (now in their letters)' not in body
        assert 'Calendar: https://riverside.org/calendar' in body
        assert '/school-calendar/review/' in body
        assert '1 famil' in body

    def test_ambiguous_end_to_end_reports_needs_you(self, tmp, monkeypatch):
        db = _db(tmp)
        _family(db, 'Riverside Elementary', tz='America/New_York')
        parsed = {'candidates': [
            {'name': 'Riverside Elementary (A)',
             'official_website': 'https://riverside-a.k12.ny.us', 'state': 'NY'},
            {'name': 'Riverside Elementary (B)',
             'official_website': 'https://riverside-b.k12.ny.us', 'state': 'NY'},
        ]}
        monkeypatch.setattr(scs, 'web_search',
                            lambda school, hints, **k: (
                                parsed, [], None))
        # Both candidates pass identity via sender domains the family has
        # seen from both hosts.
        orig_search_targets = scs.search_targets

        def _targets(db_, today):
            base = orig_search_targets(db_, today)
            for t in base:
                t['sender_domains'] = ['riverside-a.k12.ny.us',
                                       'riverside-b.k12.ny.us']
            return base
        monkeypatch.setattr(scs, 'search_targets', _targets)
        summary = scs.run_nightly(db, now_utc=datetime(2026, 9, 27),
                                  execute=False)
        assert summary['ambiguous'] == 1
        subject, body = scs.report_email(summary)
        assert 'Needs you' in body

    def test_execute_writes_per_school_memory_but_dry_run_does_not(
            self, tmp, monkeypatch):
        db = _db(tmp)
        _family(db, 'Riverside Elementary')

        def _boom(*a, **k):
            return None, [], 'timeout'
        monkeypatch.setattr(scs, 'web_search', _boom)

        scs.run_nightly(db, now_utc=datetime(2026, 9, 27), execute=False)
        assert 'riverside' not in scs._load_memory()

        # A night the AI account was down starts no cooldown either: the
        # school is tried again tomorrow.
        scs.run_nightly(db, now_utc=datetime(2026, 9, 27), execute=True)
        assert 'riverside' not in scs._load_memory()
        assert scs._load_memory().get('_failures', 0) >= 1


# ---------------------------------------------------------------------------
# the search memory and the last-run report live in app_state
# ---------------------------------------------------------------------------

class TestMemoryInAppState:
    def test_memory_round_trips_through_the_table_not_a_file(self, tmp):
        import app_state
        scs._save_memory({'riverside': {'outcome': 'saved'}, '_failures': 1})
        assert scs._load_memory() == {'riverside': {'outcome': 'saved'},
                                      '_failures': 1}
        assert json.loads(app_state.get('memory:school_calendar_search')
                          )['_failures'] == 1
        assert not (tmp / 'school_calendar_searches.json').exists()

    def test_a_memory_left_on_disk_before_the_move_is_carried_across(self, tmp):
        (tmp / 'school_calendar_searches.json').write_text(json.dumps(
            {'riverside': {'searched_at': '2026-09-20T02:00:00',
                           'outcome': 'nothing'}, '_failures': 0}))
        assert scs._load_memory()['riverside']['outcome'] == 'nothing'
        # Read once: the table wins from then on.
        scs._save_memory({'_failures': 5})
        assert scs._load_memory() == {'_failures': 5}

    def test_a_broken_or_unreachable_memory_reads_as_empty(self, tmp, monkeypatch):
        import app_state
        app_state.set('memory:school_calendar_search', '{ nope')
        assert scs._load_memory() == {}
        app_state.set('memory:school_calendar_search', '[1]')
        assert scs._load_memory() == {}

        def boom(*a, **k):
            raise RuntimeError('db down')
        monkeypatch.setattr(app_state, 'get', boom)
        assert scs._load_memory() == {}

    def test_a_memory_that_cannot_be_saved_is_not_fatal(self, tmp, monkeypatch):
        import app_state

        def boom(*a, **k):
            raise RuntimeError('db down')
        monkeypatch.setattr(app_state, 'set_json', boom)
        scs._save_memory({'_failures': 1})            # must not raise

    def test_a_dry_rehearsal_still_writes_no_per_school_memory(
            self, tmp, monkeypatch):
        """Only the consecutive-error counter is saved on a dry run."""
        import app_state
        db = _db(tmp)
        _family(db, 'Riverside Elementary')
        monkeypatch.setattr(scs, 'web_search',
                            lambda *a, **k: (None, [], 'timeout'))
        scs.run_nightly(db, now_utc=datetime(2026, 9, 27), execute=False)
        saved = json.loads(app_state.get('memory:school_calendar_search'))
        assert set(saved) == {'_failures'}

    def test_the_memory_stays_small_enough_for_one_row(self, tmp):
        """A few hundred schools at ~0.5 KB each is still one small value."""
        big = {'school-%d' % i: {
            'searched_at': '2026-09-27T02:00:00', 'outcome': 'saved',
            'detail': '', 'domain': 'example-school-%d.k12.ny.us' % i,
            'city': 'Riverside', 'state': 'NY', 'zip': '10001',
            'source_url': 'https://example-school-%d.k12.ny.us/calendar' % i,
            'season': '2026-27'} for i in range(500)}
        scs._save_memory(big)
        assert len(scs._load_memory()) == 500
        import app_state
        assert len(app_state.get('memory:school_calendar_search')) < 300_000


class TestLastRunInAppState:
    def test_round_trip_and_none_when_never_run(self, tmp):
        assert scs.load_last_run() is None
        scs.save_last_run({'saved': 2, 'day': date(2026, 9, 27)})
        assert scs.load_last_run() == {'saved': 2, 'day': '2026-09-27'}
        assert not (tmp / 'school_calendar_search_last.json').exists()

    def test_a_report_left_on_disk_before_the_move_is_carried_across(self, tmp):
        (tmp / 'school_calendar_search_last.json').write_text(
            json.dumps({'saved': 7}))
        assert scs.load_last_run() == {'saved': 7}
        scs.save_last_run({'saved': 1})
        assert scs.load_last_run() == {'saved': 1}

    def test_unreachable_or_unwritable_is_not_fatal(self, tmp, monkeypatch):
        import app_state

        def boom(*a, **k):
            raise RuntimeError('db down')
        monkeypatch.setattr(app_state, 'set', boom)
        scs.save_last_run({'saved': 1})                # must not raise
        monkeypatch.setattr(app_state, 'get', boom)
        assert scs.load_last_run() is None


# ---------------------------------------------------------------------------
# discover_school(extra_pages=None) is byte-identical for old callers
# ---------------------------------------------------------------------------

def test_discover_school_extra_pages_default_is_identical(tmp, monkeypatch):
    db = _db(tmp)
    monkeypatch.setattr(sc, 'fetch_document_text',
                        lambda url, http_get=None: ('', 'http_404'))
    old = sc.discover_school(
        db, 'Riverside Elementary', domain='riverside.org', execute=False,
        include_candidate=True, http_get=_no_ics_anywhere)
    new = sc.discover_school(
        db, 'Riverside Elementary', domain='riverside.org', execute=False,
        include_candidate=True, http_get=_no_ics_anywhere, extra_pages=None)
    old.pop('_candidate', None)
    new.pop('_candidate', None)
    assert old == new


def test_discover_school_extra_pages_are_followed_first(tmp, monkeypatch):
    db = _db(tmp)

    def fake_fetch(url, http_get=None):
        if url == 'https://riverside.org/my-search-result':
            return GOOD_PAGE_TEXT, 'ok'
        return '', 'http_404'
    monkeypatch.setattr(sc, 'fetch_document_text', fake_fetch)
    claude_call = _fake_claude([
        {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
         'kind': 'no_school'},
        {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
         'kind': 'no_school'},
        {'date': '2026-11-25', 'end_date': '2026-11-27',
         'title': 'Thanksgiving recess - school closed', 'kind': 'no_school'},
    ])
    result = sc.discover_school(
        db, 'Riverside Elementary', domain='riverside.org', execute=False,
        include_candidate=True, http_get=_no_ics_anywhere,
        claude_call=claude_call,
        extra_pages=['https://riverside.org/my-search-result'])
    assert result['outcome'] == 'found_html'
    assert result['_candidate']['url'] == 'https://riverside.org/my-search-result'


def test_feed_trust_counts_this_school_year_only():
    # A real ICS feed carries several years and far more than 80 rows.
    rows = []
    for i in range(120):
        rows.append({'date': '2025-%02d-%02d' % (9 + i % 4, 1 + i % 27),
                     'title': 'Old %d' % i, 'kind': 'no_school'})
    assert not scs._feed_trustworthy(rows, '2026-09-27')
    rows += [
        {'date': '2026-10-12', 'title': 'Indigenous Peoples Day', 'kind': 'no_school'},
        {'date': '2026-11-26', 'title': 'Thanksgiving', 'kind': 'no_school'},
        {'date': '2026-12-21', 'title': 'Winter break', 'kind': 'no_school'},
    ]
    assert scs._feed_trustworthy(rows, '2026-09-27')


def test_report_puts_wrong_state_under_failed_check():
    built = scs.report_email({'dry_run': False, 'schools': [
        {'school': 'Waverly Park', 'outcome': 'wrong_state',
         'candidates': ['Waverly Park Elementary (NY)']},
        {'school': 'Kid Zone', 'outcome': 'nothing'},
    ]})
    subject, body = built
    assert 'failed a check' in body
    assert 'different state' in body
    assert 'Kid Zone -- no calendar on the school website' in body


# ---------------------------------------------------------------------------
# ChatGPT search (2026-09-29: the Anthropic account was switched off)
# ---------------------------------------------------------------------------

class _NS:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _openai_resp(text, sources=(), cited=()):
    return _NS(
        model='gpt-test', usage=None, output_text=text,
        output=[
            _NS(type='web_search_call',
                action=_NS(type='search', url=None,
                           sources=[_NS(type='url', url=u) for u in sources])),
            _NS(type='message', content=[_NS(
                type='output_text', text=text,
                annotations=[_NS(type='url_citation', url=u) for u in cited])]),
        ])


class _FakeResponses:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _fake_openai(*results):
    return _NS(responses=_FakeResponses(results))


_FOUND = ('{"candidates": [{"name": "Riverside Elementary", '
          '"official_website": "https://riverside.org", "state": "NY", '
          '"calendar_urls": ["https://riverside.org/calendar"]}], "notes": ""}')


class TestChatGPTSearch:
    def test_chatgpt_is_the_default(self):
        assert scs.search_vendor() == 'openai'

    def test_anthropic_is_the_rollback(self, monkeypatch):
        monkeypatch.setenv('SCHOOL_CALENDAR_SEARCH_VENDOR', 'anthropic')
        assert scs.search_vendor() == 'anthropic'
        assert scs.search_model() == 'claude-sonnet-4-6'

    def test_default_model_is_the_checker_model(self):
        import llm_client
        assert scs.search_model() == llm_client.check_openai_model()

    def test_parses_answer_and_collects_only_search_urls(self):
        client = _fake_openai(_openai_resp(
            _FOUND, sources=['https://riverside.org/'],
            cited=['https://riverside.org/calendar']))
        parsed, seen, err = scs.web_search(
            'Riverside Elementary', {}, client=client, model='gpt-test')
        assert err is None
        assert parsed['candidates'][0]['official_website'] == 'https://riverside.org'
        assert seen == ['https://riverside.org/',
                        'https://riverside.org/calendar']
        call = client.responses.calls[0]
        assert call['tools'] == [{'type': 'web_search'}]
        assert call['model'] == 'gpt-test'

    def test_a_site_the_search_never_returned_is_not_seen(self):
        client = _fake_openai(_openai_resp(_FOUND))
        _parsed, seen, err = scs.web_search(
            'Riverside Elementary', {}, client=client, model='gpt-test')
        assert err is None and seen == []

    def test_include_rejected_retries_without_it(self):
        client = _fake_openai(
            _FakeExc("400 Unknown parameter: 'include'", status_code=400),
            _openai_resp(_FOUND, sources=['https://riverside.org/']))
        parsed, seen, err = scs.web_search(
            'Riverside Elementary', {}, client=client, model='gpt-test')
        assert err is None and parsed and seen
        assert 'include' in client.responses.calls[0]
        assert 'include' not in client.responses.calls[1]

    def test_missing_key_reads_plainly(self):
        parsed, seen, err = scs.web_search('Riverside Elementary', {})
        assert (parsed, seen, err) == (None, [], 'missing_api_key')

    def test_switched_off_account_reads_plainly(self):
        client = _fake_openai(_FakeExc(
            "Error code: 400 - This organization has been disabled.",
            status_code=400))
        _parsed, _seen, err = scs.web_search(
            'Riverside Elementary', {}, client=client, model='gpt-test')
        assert err == 'account_disabled'

    def test_report_says_the_account_is_switched_off(self, tmp, monkeypatch):
        db = _db(tmp)
        _family(db, 'Riverside Elementary')
        monkeypatch.setattr(scs, 'web_search',
                            lambda *a, **k: (None, [], 'account_disabled'))
        summary = scs.run_nightly(db, now_utc=datetime(2026, 9, 27),
                                  execute=False)
        _subject, body = scs.report_email(summary)
        assert 'Search is not working' in body
        assert 'the AI account is switched off' in body

    def test_no_json_is_not_a_provider_error(self):
        client = _fake_openai(_openai_resp('I could not find it.'))
        parsed, _seen, err = scs.web_search(
            'Riverside Elementary', {}, client=client, model='gpt-test')
        assert parsed is None and err is None


# ---------------------------------------------------------------------------
# she confirms the school before any calendar is saved
# ---------------------------------------------------------------------------

_THREE_DAYS = [
    {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
     'kind': 'no_school'},
    {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
     'kind': 'no_school'},
    {'date': '2026-11-25', 'end_date': '2026-11-27',
     'title': 'Thanksgiving recess - school closed', 'kind': 'no_school'},
]


def _confirm_target(db, email='parent@example.com'):
    uid = _family(db, 'Riverside Elementary', email=email)
    return {
        'school_key': 'riverside',
        'school': 'Riverside Elementary',
        'user_ids': [uid],
        'family_count': 1,
    }


class TestFounderConfirms:
    def test_right_school_saves_exactly_the_days_she_saw(self, tmp, monkeypatch):
        db = _db(tmp)
        target = _confirm_target(db)
        stored = {
            'found_name': 'Riverside Elementary School',
            'domain': 'riverside.org',
            'city': 'Scarsdale', 'state': 'NY', 'zip': '',
            'zip_ok': False,
            'source_url': 'https://riverside.org/calendar',
            'dates': list(_THREE_DAYS),
        }
        review = scs.queue_confirm_review(db, target, stored)
        page = scs.review_page(review, review['token'])
        assert 'parent@example.com typed Riverside Elementary' in page
        assert 'Riverside Elementary School' in page
        assert 'https://riverside.org/calendar' in page
        assert 'Yom Kippur - school closed' in page
        assert 'Right school' in page
        assert db.get_school_calendar_by_key('riverside') is None

        # Opening the page does not save.
        again = scs.review_page(scs.get_review(review['token']), review['token'])
        assert 'Right school' in again
        assert db.get_school_calendar_by_key('riverside') is None

        done = scs.act_on_review(db, review['token'], 'right')
        assert done['status'] == 'saved'
        cal = db.get_school_calendar_by_key('riverside')
        assert cal['status'] == 'active'
        events = db.get_school_calendar_events(cal['id'])
        assert {e['date'] for e in events} == {
            '2026-09-21', '2026-10-12', '2026-11-25'}
        titles = {e['title'] for e in events}
        assert 'Yom Kippur - school closed' in titles
        # A second tap does not write a second copy.
        scs.act_on_review(db, review['token'], 'right')
        assert len(db.get_school_calendar_events(cal['id'])) == 3

    def test_wrong_school_is_not_suggested_again_this_year(self, tmp, monkeypatch):
        db = _db(tmp)
        target = _confirm_target(db)
        review = scs.queue_confirm_review(db, target, {
            'found_name': 'Riverside Elementary of Ohio',
            'domain': 'riverside-ohio.org',
            'source_url': 'https://riverside-ohio.org/calendar',
            'dates': list(_THREE_DAYS),
        })
        done = scs.act_on_review(db, review['token'], 'wrong')
        assert done['status'] == 'wrong'
        assert db.get_school_calendar_by_key('riverside') is None
        page = scs.review_page(done, review['token'])
        assert 'Marked wrong' in page

        parsed = {'candidates': [{
            'name': 'Riverside Elementary of Ohio',
            'official_website': 'https://riverside-ohio.org',
            'state': 'NY',
            'calendar_urls': ['https://riverside-ohio.org/calendar'],
        }]}
        monkeypatch.setattr(
            scs, 'web_search',
            lambda *a, **k: (parsed, ['https://riverside-ohio.org/'], None))
        summary = scs.run_nightly(
            db, now_utc=datetime(2026, 9, 27), execute=True,
            schools=[{
                'school_key': 'riverside',
                'school': 'Riverside Elementary',
                'user_ids': target['user_ids'],
                'family_count': 1,
                'timezones': ['America/New_York'],
                'grades': [],
                'sender_domains': ['riverside-ohio.org'],
            }])
        assert summary['to_confirm'] == 0
        assert summary['schools'][0]['outcome'] == 'already_wrong'
        built = scs.report_email(summary)
        body = '' if not built else built[1]
        assert 'riverside-ohio.org' not in body
        assert db.get_school_calendar_by_key('riverside') is None

    def test_pick_is_checked_the_next_night_and_still_not_saved(
            self, tmp, monkeypatch):
        db = _db(tmp)
        _family(db, 'Riverside Elementary', email='parent@example.com',
                tz='America/New_York')
        parsed = {'candidates': [
            {'name': 'Riverside Elementary (A)',
             'official_website': 'https://riverside-a.k12.ny.us',
             'state': 'NY',
             'calendar_urls': ['https://riverside-a.k12.ny.us/calendar']},
            {'name': 'Riverside Elementary (B)',
             'official_website': 'https://riverside-b.k12.ny.us',
             'state': 'NY'},
        ]}
        monkeypatch.setattr(scs, 'web_search', lambda *a, **k: (parsed, [], None))
        orig = scs.search_targets

        def _targets(db_, today, include_skipped=False):
            base = orig(db_, today, include_skipped=include_skipped)
            for t in base:
                t['sender_domains'] = ['riverside-a.k12.ny.us',
                                       'riverside-b.k12.ny.us']
            return base
        monkeypatch.setattr(scs, 'search_targets', _targets)
        summary = scs.run_nightly(db, now_utc=datetime(2026, 9, 27),
                                  execute=True)
        row = summary['schools'][0]
        assert row['outcome'] == 'ambiguous'
        assert '/school-calendar/review/' in (row.get('review_url') or '')
        token = row['review_url'].split('/school-calendar/review/')[1].split('?')[0]
        picked = scs.act_on_review(db, token, 'pick', 0)
        assert picked['status'] == 'picked'
        assert db.get_school_calendar_by_key('riverside') is None

        def _no_search(*a, **k):
            raise AssertionError('the picked school is checked, not searched again')
        monkeypatch.setattr(scs, 'web_search', _no_search)

        def _checked(db_, school, verified, execute, as_of, **k):
            assert verified.get('domain') == 'riverside-a.k12.ny.us'
            return {
                'outcome': 'needs_confirm', 'stored': False,
                'n': 1, 'n_structure': 1,
                'source_url': 'https://riverside-a.k12.ny.us/calendar',
                'dates': [{'date': '2026-10-12', 'title': 'No school',
                           'kind': 'no_school'}],
                'found_name': verified.get('name') or '',
                'domain': verified.get('domain') or '',
                'city': '', 'state': 'NY', 'zip': '', 'zip_ok': False,
            }
        monkeypatch.setattr(scs, 'fetch_and_store', _checked)
        nxt = scs.run_nightly(db, now_utc=datetime(2026, 9, 28), execute=True)
        assert nxt['to_confirm'] == 1
        assert nxt['schools'][0]['source_url'] == 'https://riverside-a.k12.ny.us/calendar'
        assert db.get_school_calendar_by_key('riverside') is None

    def test_review_link_is_the_only_way_in(self, tmp):
        import web_server
        db = Database(db_path=os.environ['DATABASE_PATH'])
        review = scs.queue_confirm_review(db, _confirm_target(db), {
            'found_name': 'Riverside Elementary School',
            'domain': 'riverside.org',
            'source_url': 'https://riverside.org/calendar',
            'dates': list(_THREE_DAYS),
        })
        web_server.app.config['TESTING'] = True
        client = web_server.app.test_client()
        url = '/school-calendar/review/%s' % review['token']
        assert client.get(url).status_code == 404
        assert client.get(url + '?t=nope').status_code == 404
        page = client.get(url + '?t=' + scs.review_sig(review['token']))
        assert page.status_code == 200
        body = page.get_data(as_text=True)
        assert 'parent@example.com typed Riverside Elementary' in body
        assert 'Open the calendar' in body
        assert db.get_school_calendar_by_key('riverside') is None
        saved = client.post(url, data={
            't': scs.review_sig(review['token']),
            'action': 'right',
        })
        assert saved.status_code == 200
        assert 'Saved' in saved.get_data(as_text=True)
        cal = db.get_school_calendar_by_key('riverside')
        assert cal is not None and cal['status'] == 'active'
