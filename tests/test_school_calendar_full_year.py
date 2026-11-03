"""A school website calendar is read for the whole year, not one month.

The 2026-10-19 nightly school calendar search proposed Pace Academy,
Germantown Academy and Eisenhower (Hopkins) with October days only: no
Thanksgiving, winter or spring break. Finalsite stamps its next-month
button with today's day of the month ("2026-11-20"), and the reader only
turned the page on "-01". Heritage Prep and Harpeth Hall use two other
Finalsite title shapes the reader did not know, and a quiet month ended
the walk. The Brownstone School's PDF arrived one word per line and the
model dropped every date range. Every page shape here is copied from
those schools' real markup.
"""

import school_calendar as sc
import school_calendar_search as scs


def _day(y, m, d, inner):
    # Finalsite's data-month is zero based.
    return ('<div class="fsCalendarDaybox"><div class="fsCalendarDate" '
            'data-day="%d" data-year="%d" data-month="%d">%d</div>%s</div>'
            % (d, y, m - 1, d, inner))


def _anchor_title(title, occ):
    return ('<a class="fsCalendarEventTitle fsCalendarEventLink" '
            'title="%s" data-occur-id="%s" href="#">%s</a>' % (title, occ, title))


def _link_title(title, occ):
    return ('<a class="fsCalendarTitle fsCalendarEventLink" title="%s" '
            'data-occur-id="%s" href="#">%s</a>' % (title, occ, title))


def _div_title(title):
    return ('<div class="fsCalendarEventTitle fsCalendarEventLink" >\n    %s\n  </div>'
            % title)


def _page(next_value, days):
    # A real quiet month still draws its day boxes.
    days = list(days) or [_day(2026, 1, 1, '')]
    return ('<html><body><div class="fsElement fsCalendar" '
            'data-calendar-ids=361,358>'
            '<button class="fsCalendarNextMonth fsRightArrow" value="%s">&gt;</button>'
            '%s</div></body></html>' % (next_value, ''.join(days)))


def _getter(pages):
    def get(url):
        for key, body in sorted(pages.items(), key=lambda kv: -len(kv[0])):
            if key in url:
                return body, 'text/html', None
        return '', 'text/html', 'http_404'
    return get


BASE = 'https://www.paceacademy.org/calendar'


def test_next_month_button_with_todays_day_still_turns_the_page():
    pages = {
        'cal_date=2026-11-01': _page('2026-12-01', [
            _day(2026, 11, 25, _anchor_title('No School: Thanksgiving Break', 'b'))]),
        'cal_date=2026-12-01': _page('2027-01-01', [
            _day(2026, 12, 21, _anchor_title('No School: Winter Break', 'c'))]),
        'cal_date=2027-01-01': _page('2027-02-01', []),
        'cal_date=2027-02-01': _page('2027-03-01', []),
        'cal_date=2027-03-01': _page('2027-04-01', [
            _day(2027, 3, 1, _anchor_title('No School: Spring Break', 'd'))]),
        'calendar': _page('2026-11-20', [
            _day(2026, 10, 12, _anchor_title('No School: Fall Break', 'a'))]),
    }
    hit = sc.follow_calendar_url(BASE, http_get=_getter(pages),
                                 school_name='Pace Academy', as_of='2026-10-20')
    titles = [r['title'] for r in hit['dates']]
    assert hit['kind'] == 'html_feed'
    assert 'No School: Thanksgiving Break' in titles
    assert 'No School: Winter Break' in titles
    # Two quiet months in a row (Jan, Feb) do not end the year.
    assert 'No School: Spring Break' in titles


def test_three_quiet_months_end_the_walk():
    pages = {'calendar': _page('2026-11-20', [
        _day(2026, 10, 12, _anchor_title('No School: Fall Break', 'a'))])}
    for m in ('2026-11-01', '2026-12-01', '2027-01-01'):
        y, mo, _ = m.split('-')
        nxt = '%04d-%02d-01' % ((int(y) + 1, 1) if mo == '12' else (int(y), int(mo) + 1))
        pages['cal_date=' + m] = _page(nxt, [])
    pages['cal_date=2027-02-01'] = _page('2027-03-01', [
        _day(2027, 2, 15, _anchor_title("No School: Presidents' Day", 'z'))])
    hit = sc.follow_calendar_url(BASE, http_get=_getter(pages),
                                 school_name='Pace Academy', as_of='2026-10-20')
    titles = [r['title'] for r in hit['dates']]
    assert titles == ['No School: Fall Break']


def test_heritage_div_titles_and_an_empty_first_month():
    url = 'https://www.heritageprep.org/academics/academic-calendar'
    pages = {
        'cal_date=2026-11-01': _page('2026-12-01', [
            _day(2026, 11, 23, _div_title('Thanksgiving Break- No School'))]),
        'cal_date=2026-12-01': _page('2027-01-01', [
            _day(2026, 12, 21, _div_title('Christmas Break- No School'))]),
        'cal_date=2027-01-01': _page('2027-02-01', []),
        'cal_date=2027-02-01': _page('2027-03-01', []),
        'cal_date=2027-03-01': _page('2027-04-01', []),
        'academic-calendar': _page('2026-11-20', []),
    }
    hit = sc.follow_calendar_url(url, http_get=_getter(pages),
                                 school_name='Heritage Preparatory School',
                                 as_of='2026-10-20')
    rows = {(r['date'], r['title'], r['kind']) for r in hit['dates']}
    assert ('2026-11-23', 'Thanksgiving Break- No School', 'no_school') in rows
    assert ('2026-12-21', 'Christmas Break- No School', 'no_school') in rows


def test_harpeth_title_links_read_but_image_and_read_more_links_do_not():
    body = _page('2026-11-01', [_day(2026, 10, 14, (
        '<a class="fsCalendarEventLink" data-occur-id="9" href="#"><img></a>'
        '<a class="fsCalendarEventLink fsReadMoreLink" data-occur-id="9" '
        'href="#">Read More</a>'
        + _link_title('No School: 12th Grade', '9')))])
    rows, nxt = sc._structured_calendar_page(body)
    assert [r['title'] for r in rows] == ['No School: 12th Grade']
    assert nxt == '2026-11-01'


def test_an_empty_calendar_page_with_no_month_after_reads_nothing():
    hit = sc.follow_calendar_url(BASE, http_get=_getter({'calendar': _page('', [])}),
                                 school_name='Pace Academy', as_of='2026-10-20')
    assert hit['kind'] != 'html_feed'
    assert not hit.get('dates')


def test_events_held_on_a_holiday_are_not_days_off():
    for title in ('Holiday Marketplace', 'LS Holiday Program',
                  'Pop-up Holiday Book Shop', 'LS Books and Breakfast',
                  'CSO Holiday Assembly', 'Holiday Concert',
                  'Breakfast with Santa'):
        assert sc.classify(title) == 'event', title
    for title in ('Christmas Break- No School', 'Spring Break', 'Fall Break',
                  'Thanksgiving Holiday', 'Student holiday', 'Mid-Winter Break',
                  'Holiday Party - school closed', 'No School: Winter Break'):
        assert sc.classify(title) == 'no_school', title


BROWNSTONE_TEXT = '\n'.join(
    'November 25-27 Wednesday-Friday Thanksgiving Break School Closed '
    'December 18-1 Friday-Friday Winter Break School Closed April 9 Friday '
    'Parent/Teacher Conferences (1-3pm)** School Open'.split())


def test_one_word_per_line_pdf_text_is_joined_for_the_reader():
    squashed = sc._squash_document_text(BROWNSTONE_TEXT)
    assert '25-27 Wednesday-Friday Thanksgiving Break School Closed' in squashed
    # Ordinary multi-word lines keep their line breaks.
    assert sc._squash_document_text('Sept 7 Labor Day\nOct 12 Fall Break') == (
        'Sept 7 Labor Day\nOct 12 Fall Break')


def test_reader_is_told_about_ranges_and_school_open_rows():
    seen = {}

    def fake_call(prompt):
        seen['prompt'] = prompt
        return '{"dates": []}'

    sc.extract_dates_from_text(BROWNSTONE_TEXT, school_name='The Brownstone School',
                               as_of='2026-10-20', claude_call=fake_call)
    prompt = seen['prompt']
    assert 'end_date = last' in prompt
    assert '"School Open"' in prompt
    assert '25-27 Wednesday-Friday Thanksgiving Break' in prompt


def test_a_full_year_finalsite_page_passes_the_search_save_check():
    pages = {
        'calendar': _page('2026-11-20', [
            _day(2026, 10, 12, _anchor_title('No School: Fall Break', 'a'))]),
        'cal_date=2026-11-01': _page('2026-12-01', [
            _day(2026, 11, 25, _anchor_title('No School: Thanksgiving Break', 'b'))]),
        'cal_date=2026-12-01': _page('2027-01-01', [
            _day(2026, 12, 21, _anchor_title('No School: Winter Break', 'c'))]),
    }
    hit = sc.follow_calendar_url(BASE, http_get=_getter(pages),
                                 school_name='Pace Academy', as_of='2026-10-20')
    assert scs._feed_trustworthy(hit['dates'], '2026-10-20')


def test_williamson_county_year_needs_district_proof():
    tn = {'user_id': 'u', 'sender_domains': {'wges.wcs.edu'},
          'timezone': 'America/Chicago', 'email': 'a@example.com'}
    ny = {'user_id': 'u', 'sender_domains': set(),
          'timezone': 'America/New_York', 'email': 'a@example.com'}
    for typed in ('Grassland Middle School', 'Walnut Grove Elementary'):
        assert sc.preset_for_school(typed, user_ctx=tn)['school_name'] == (
            'Williamson County Schools')
    assert sc.preset_for_school('Walnut Grove Elementary', user_ctx=ny) is None
