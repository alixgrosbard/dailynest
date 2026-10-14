"""The nightly school calendar search misses a calendar that was easy to find.

Montessori Day School of Brooklyn (Dani Lever's son, 2026-10-13). Alix
found the public calendar at montessoridayschool.org/calendar in seconds,
while the nightly report said "could not confirm the school website".
Three separate causes, each pinned here:

1. Identity: the stricter rule wants every distinctive word of the typed
   name in the host, and "brooklyn" is not in montessoridayschool.org.
   A host that spells the school's own name as one word now counts
   (search only, and only when the search itself showed a page there).
2. The dates are a PICTURE of a table on a Wix page. The page text holds
   no dates. The search now reads calendar pictures.
3. The list opens with "Monday, July 6, Summer Program Begins". The page
   trust floor failed the whole page over that one pre-school-year row.

Plus the published 2026-27 days off, stored for the family now.
No network, no model call.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import school_calendar as sc
import school_calendar_search as scs

SCHOOL = 'Montessori Day School of Brooklyn'
CAL_URL = 'https://www.montessoridayschool.org/calendar'
WIX_IMG = ('https://static.wixstatic.com/media/'
           'e5380f_0cc03da487494ff8b1ecc3a82f4f5bb3~mv2.png')

# Trimmed from the real page (2026-10-13): Wix renders the calendar as one
# lazy image with a resized srcSet, plus the site logo.
PAGE_HTML = (
    '<html><head><title>Calendar | MontessoriDaySchool</title></head><body>'
    '<img src="https://static.wixstatic.com/media/e5380f_logo~mv2.png/v1/'
    'fill/w_80,h_40/logo.png" alt="logo">'
    '<h2>What\'s happening on Park Place?</h2>'
    '<img loading="lazy" sizes="779px" srcSet="' + WIX_IMG + '/v1/fill/'
    'w_773,h_958,al_c,q_90,enc_avif,quality_auto/1.png 1x, ' + WIX_IMG +
    '/v1/fill/w_1546,h_1916,al_c,q_90,enc_avif,quality_auto/1.png 2x" '
    'alt="1.png">'
    '</body></html>')

# What the picture says (read off the real image, 2026-10-13).
PICTURE_TEXT = """2026-2027 Quick Reference Calendar
Monday, July 6 Summer Program Begins (6 weeks)
Friday, August 14 Last Day of Summer Program
Tuesday-Friday, September 1-8 Staff Development-School Closed
Monday, September 7 Labor day-School Closed
Thursday, September 10 First Day of School
Monday, September 21 Yom Kippur-School Closed
Monday, October 12 Indigenous Peoples' Day-School Closed
Wednesday, November 11 Parent-Teacher Conferences-School Closed
"""

MODEL_ROWS = [
    {'date': '2026-07-06', 'title': 'Summer Program Begins', 'kind': 'event'},
    {'date': '2026-08-14', 'title': 'Last Day of Summer Program',
     'kind': 'event'},
    {'date': '2026-09-01', 'end_date': '2026-09-08',
     'title': 'Staff Development - School Closed', 'kind': 'pd_day'},
    {'date': '2026-09-07', 'title': 'Labor Day - School Closed',
     'kind': 'no_school'},
    {'date': '2026-09-10', 'title': 'First Day of School',
     'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'Yom Kippur - School Closed',
     'kind': 'no_school'},
    {'date': '2026-10-12', 'title': "Indigenous Peoples' Day - School Closed",
     'kind': 'no_school'},
    {'date': '2026-11-11',
     'title': 'Parent-Teacher Conferences - School Closed',
     'kind': 'no_school'},
]


# --- 1. a host that spells the school's name -----------------------------

class TestHostSpellsSchoolName:
    def test_montessori_day_school_of_brooklyn(self):
        assert scs._host_spells_school_name('montessoridayschool.org', SCHOOL)
        assert scs._host_spells_school_name('www.montessoridayschool.org',
                                            SCHOOL)

    def test_full_name_with_place_also_counts(self):
        assert scs._host_spells_school_name(
            'montessoridayschoolofbrooklyn.org', SCHOOL)

    @pytest.mark.parametrize('school,domain', [
        ('Country Day School', 'countrydayschool.org'),   # all boilerplate
        ('Day School of Brooklyn', 'dayschool.org'),      # boilerplate head
        ('Montessori Day School of Brooklyn', 'brooklynmontessori.org'),
        ('Montessori Day School of Brooklyn', 'montessori.org'),
        ('PS 9', 'ps9.org'),                              # too short
    ])
    def test_does_not_spell(self, school, domain):
        assert not scs._host_spells_school_name(domain, school)

    # Montessori Day School of Brooklyn now has a curated published year,
    # which already names its domain, so the general rule is pinned on a
    # school of the same shape that has none.
    OTHER = 'Hillside Day School of Queens'
    OTHER_CAL = 'https://www.hillsidedayschool.org/calendar'

    def _parsed(self):
        return {'candidates': [{
            'name': self.OTHER,
            'official_website': 'https://www.hillsidedayschool.org/',
            'state': 'NY', 'city': 'Queens',
            'calendar_urls': [self.OTHER_CAL]}]}

    def _hints(self):
        return {'timezones': ('America/New_York',), 'grades': (),
                'sender_domains': ()}

    def test_strict_rule_alone_refused_this_shape(self):
        assert not sc.inbox_school_domain(['hillsidedayschool.org'],
                                          self.OTHER)

    def test_verify_accepts_the_real_site_when_the_search_showed_it(self):
        out = scs.verify(self.OTHER, self._hints(), self._parsed(),
                         [self.OTHER_CAL])
        assert out['outcome'] == 'verified'
        assert out['domain'] == 'hillsidedayschool.org'
        assert out['calendar_urls'] == [self.OTHER_CAL]

    def test_a_site_the_search_never_showed_is_still_a_guess(self):
        out = scs.verify(self.OTHER, self._hints(), self._parsed(), [])
        assert out['outcome'] == 'no_official_site'

    def test_wrong_state_still_fails(self):
        parsed = self._parsed()
        parsed['candidates'][0]['state'] = 'CA'
        out = scs.verify(self.OTHER, self._hints(), parsed,
                         [self.OTHER_CAL])
        assert out['outcome'] == 'wrong_state'

    def test_montessori_day_school_site_now_verifies(self):
        parsed = {'candidates': [{
            'name': SCHOOL,
            'official_website': 'https://www.montessoridayschool.org/',
            'state': 'NY', 'calendar_urls': [CAL_URL]}]}
        out = scs.verify(SCHOOL, self._hints(), parsed, [CAL_URL])
        assert out['outcome'] == 'verified'
        assert out['domain'] == 'montessoridayschool.org'


# --- 2. a calendar posted as a picture -----------------------------------

class TestCalendarPicture:
    def test_finds_the_full_size_calendar_picture_not_the_logo(self):
        imgs = sc.find_calendar_images(PAGE_HTML, CAL_URL,
                                       'montessoridayschool.org')
        assert imgs == [WIX_IMG]

    def test_unknown_image_hosts_are_ignored(self):
        html = '<img src="https://ads.example.com/calendar.png">'
        assert sc.find_calendar_images(html, CAL_URL) == []

    def _stub_page(self, monkeypatch, read_calls):
        monkeypatch.setattr(sc, 'fetch_ics', lambda url, http_get=None:
                            sc.FetchResult(False, status='needs_user',
                                           body=PAGE_HTML,
                                           content_type='text/html'))
        monkeypatch.setattr(sc, '_structured_calendar_rows',
                            lambda *a, **k: ([], []))
        monkeypatch.setattr(sc, 'fetch_document_text',
                            lambda url, http_get=None: (
                                "Calendar What's happening on Park Place?",
                                'ok'))

        def fake_read(url, http_get=None):
            read_calls.append(url)
            return PICTURE_TEXT
        monkeypatch.setattr(sc, '_read_image_text', fake_read)

        def fake_extract(text, school_name='', as_of=None, claude_call=None):
            assert 'Quick Reference Calendar' in text
            return [dict(r) for r in MODEL_ROWS]
        monkeypatch.setattr(sc, 'extract_dates_from_text', fake_extract)

    def test_picture_dates_are_read_when_asked(self, monkeypatch):
        calls = []
        self._stub_page(monkeypatch, calls)
        hit = sc.follow_calendar_url(
            CAL_URL, school_name=SCHOOL, as_of='2026-10-13',
            domain='montessoridayschool.org', read_images=True)
        assert hit['kind'] == 'html_dates'
        assert hit['outcome'] == 'image'
        assert hit['url'] == CAL_URL
        assert hit['image_url'] == WIX_IMG
        assert hit['n_structure'] == 6
        assert calls == [WIX_IMG]

    def test_pictures_are_never_read_unless_asked(self, monkeypatch):
        calls = []
        self._stub_page(monkeypatch, calls)
        hit = sc.follow_calendar_url(
            CAL_URL, school_name=SCHOOL, as_of='2026-10-13',
            domain='montessoridayschool.org')
        assert hit['outcome'] == 'html_no_dates'
        assert calls == []

    def test_discover_school_reads_pictures_only_on_request(self, monkeypatch):
        calls = []
        self._stub_page(monkeypatch, calls)
        monkeypatch.setattr(sc, 'probe_domain', lambda d, http_get=None:
                            (None, None))
        off = sc.discover_school(
            None, SCHOOL, domain='montessoridayschool.org',
            extra_pages=[CAL_URL], as_of='2026-10-13',
            include_candidate=True)
        assert off['outcome'] == 'nothing'
        assert calls == []
        on = sc.discover_school(
            None, SCHOOL, domain='montessoridayschool.org',
            extra_pages=[CAL_URL], as_of='2026-10-13',
            include_candidate=True, read_images=True)
        assert on['outcome'] == 'found_html'
        assert on['_candidate']['image_url'] == WIX_IMG


# --- 3. a summer row does not fail the whole page ------------------------

class TestSchoolYearRows:
    def test_summer_row_fails_the_raw_floor(self):
        cleaned = sc.clean_page_dates(MODEL_ROWS)
        assert not sc.page_dates_trustworthy(cleaned, '2026-10-13')

    def test_this_school_year_keeps_the_real_days_off(self):
        rows = scs._this_school_year(
            sc.clean_page_dates(MODEL_ROWS), '2026-10-13')
        assert '2026-07-06' not in [r['date'] for r in rows]
        assert sc._n_structure(rows) == 6
        assert sc.page_dates_trustworthy(rows, '2026-10-13')

    def test_last_years_page_still_fails(self):
        old = [dict(r, date=r['date'].replace('2026', '2025'),
                    end_date=(r.get('end_date') or '').replace('2026', '2025'))
               for r in MODEL_ROWS]
        rows = scs._this_school_year(sc.clean_page_dates(old), '2026-10-13')
        assert not sc.page_dates_trustworthy(rows, '2026-10-13')

    def test_search_passes_read_images_and_proposes_the_days(self, monkeypatch):
        seen = {}

        def fake_discover(db, school, **kw):
            seen.update(kw)
            return {'outcome': 'found_html', '_candidate': {
                'url': CAL_URL, 'kind': 'html_dates',
                'dates': [dict(r) for r in MODEL_ROWS], 'n_structure': 6}}
        monkeypatch.setattr(sc, 'discover_school', fake_discover)
        monkeypatch.setattr(scs, 'school_needs_search', lambda *a, **k: True)
        monkeypatch.setattr(sc, 'find_calendar', lambda *a, **k: None)
        out = scs.fetch_and_store(
            None, SCHOOL, {'domain': 'montessoridayschool.org',
                           'calendar_urls': [CAL_URL]},
            False, '2026-10-13')
        assert seen.get('read_images') is True
        assert out['outcome'] == 'would_save'
        assert '2026-07-06' not in str(out.get('days_off'))


# --- the published days off, stored now ----------------------------------

class TestPublishedYear:
    def test_typed_name_finds_the_published_year(self):
        preset = sc.preset_for_school(SCHOOL)
        assert preset and preset['source_url'] == CAL_URL
        assert not sc.preset_is_generic(preset)

    def test_a_different_montessori_day_school_does_not(self):
        assert sc.preset_for_school('Montessori Day School') is None
        assert sc.preset_for_school('Montessori Day School of Queens') is None

    def test_dates_match_the_published_weekdays(self):
        from datetime import date
        weekday = {'2026-09-07': 0, '2026-09-10': 3, '2026-09-21': 0,
                   '2026-10-12': 0, '2026-11-11': 2}
        for row in sc.MDS_BROOKLYN_2026_27:
            if row['date'] in weekday:
                assert date.fromisoformat(row['date']).weekday() == \
                    weekday[row['date']]
            assert row['kind'] in sc.STRUCTURE_KINDS
