"""School calendar spine for Digest 2.0 (2026-08-15).

School-scoped shared ICS / published dates / PDF ingest. Founder-only
while SCHOOL_CALENDAR_SPINE is off-by-default. Injects closure kinds
into the 2.0 Remember block so childcare-planning dates show 30 days
out. Gap C (2026-08-15 addendum): PDF ingest reuses link_fetcher —
no second extractor. Email ICS/webcal + one-hop HTML follow
(Ramapo-style "click here") are the coverage path; attached
PDFs are not. Gap D: a once-per-user-per-school assurance
line, then silent unless the stored calendar actually changed.
The intro sentence is behind SCHOOL_CALENDAR_ASSURANCE (default
OFF) so dates can still flow in Remember / Coming Up while the
line stays out of mail and does not stamp. Live intro also waits
until a stored first-day date is today or past (NOW-only; preview
ignores it). `/admin/oneshot-preview&assurance=1` renders the
line and never stamps.

Sunset: D retires when coverage is universal enough that saying it
is no longer news (revisit at fleet). C does not retire; it is the
ingest surface. The flag itself still widens to friendlies after 2
clean founder weeks, then fleet once the coverage ledger is green.

Stress-test 2026-08-15: ECFS `?ical=1` is public but it is the WordPress
EVENTS calendar (coffee with principals), not the academic closure
calendar. Closures live on the public short calendar page
https://www.ecfs.org/ecfs-short-calendar/. A feed is preferred; a
school with published dates but no academic ICS uses set-dates
(source='web') or PDF ingest (source='pdf'). HTML / login-wall
responses never get parsed.
"""
import json
import os
import re
import time
from html.parser import HTMLParser
from datetime import datetime, timedelta, date as date_cls
from urllib.parse import parse_qsl, urlencode, urlparse, urljoin, urlunparse
import db_portable
import llm_client

FOUNDER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

STRUCTURE_KINDS = frozenset({
    'no_school', 'half_day', 'pd_day', 'conference', 'first_last_day',
})
VALID_KINDS = STRUCTURE_KINDS | {'event', 'break'}
VALID_SOURCES = frozenset({
    'email_link', 'web', 'manual', 'user_upload', 'pdf',
})
VALID_STATUS = frozenset({'active', 'needs_user', 'error'})

FETCH_TIMEOUT_SEC = 15
FETCH_MAX_BYTES = 2 * 1024 * 1024
REFRESH_AFTER_DAYS = 6
REMEMBER_HORIZON_DAYS = 60
NOTICE_HORIZON_DAYS = 30

# Published 2026–27 ECFS short calendar (public page, fetched 2026-08-15).
# Used by admin preset=ecfs-2026-27 so tonight's digest has closures even
# though the public ICS is the events feed, not this list.
ECFS_SHORT_CALENDAR_2026_27 = (
    {'date': '2026-09-10', 'title': 'First day of school',
     'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
     'kind': 'no_school'},
    {'date': '2026-10-12', 'title': "Indigenous Peoples' Day - school closed",
     'kind': 'no_school'},
    {'date': '2026-11-25', 'end_date': '2026-11-29',
     'title': 'Fall Recess - school closed', 'kind': 'no_school'},
    {'date': '2026-12-21', 'end_date': '2027-01-03',
     'title': 'Winter Recess - school closed', 'kind': 'no_school'},
    {'date': '2027-01-18', 'title': 'Martin Luther King Jr. Day - school closed',
     'kind': 'no_school'},
    {'date': '2027-02-15', 'title': "Presidents Day - school closed",
     'kind': 'no_school'},
    {'date': '2027-02-16',
     'title': 'Faculty/Staff professional development - no classes',
     'kind': 'pd_day'},
    {'date': '2027-03-09', 'title': 'Eid al-Fitr - school closed',
     'kind': 'no_school'},
    {'date': '2027-03-15', 'end_date': '2027-03-28',
     'title': 'Spring Recess - school closed', 'kind': 'no_school'},
    {'date': '2027-04-22', 'end_date': '2027-04-23',
     'title': 'Passover - school closed', 'kind': 'no_school'},
    {'date': '2027-05-07',
     'title': "Founder's Day - 12:30pm dismissal (MS/US)",
     'kind': 'half_day'},
    {'date': '2027-05-31', 'title': 'Memorial Day - school closed',
     'kind': 'no_school'},
    {'date': '2027-06-08', 'title': 'Last day of classes',
     'kind': 'first_last_day'},
)

# Montessori Day School of Brooklyn, 2026-27 Quick Reference Calendar.
# The school posts it as a picture on https://www.montessoridayschool.org/calendar
# (Alix sent the link 2026-10-13 for Dani Lever's son; the nightly search
# had refused the site). The published list stops at Nov 20, 2026; the
# summer program and school events on it are not school days off.
MDS_BROOKLYN_2026_27 = (
    {'date': '2026-09-01', 'end_date': '2026-09-08',
     'title': 'Staff development - school closed', 'kind': 'pd_day'},
    {'date': '2026-09-07', 'title': 'Labor Day - school closed',
     'kind': 'no_school'},
    {'date': '2026-09-10', 'title': 'First day of school',
     'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
     'kind': 'no_school'},
    {'date': '2026-10-12', 'title': "Indigenous Peoples' Day - school closed",
     'kind': 'no_school'},
    {'date': '2026-11-11',
     'title': 'Parent-teacher conferences - school closed',
     'kind': 'no_school'},
)

# Avenues New York Family Calendar 2026-27. Grace Ormond emailed the
# screenshot 2026-08-31; dates in red (Eid, May conferences) are stored
# as published and still subject to the school's own change note.
# These dates stay on her account. Another family types the same school
# and fetches its own public source.
AVENUES_NY_FAMILY_CALENDAR_2026_27 = (
    {'date': '2026-09-07', 'title': 'Labor Day, campus closed',
     'kind': 'no_school'},
    {'date': '2026-09-09',
     'title': 'First day for LD & UD, phase-in begins for ELC',
     'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'Yom Kippur, campus closed',
     'kind': 'no_school'},
    {'date': '2026-10-09',
     'title': 'Professional Development, no classes for students',
     'kind': 'pd_day'},
    {'date': '2026-10-12',
     'title': "Indigenous Peoples' Day, campus closed",
     'kind': 'no_school'},
    {'date': '2026-11-23', 'end_date': '2026-11-24',
     'title': 'ELC, LD, & UD virtual conferences, no classes for students',
     'kind': 'conference'},
    {'date': '2026-11-25', 'end_date': '2026-11-27',
     'title': 'Thanksgiving break, campus closed',
     'kind': 'no_school'},
    {'date': '2026-12-21', 'end_date': '2027-01-03',
     'title': 'Winter break, campus closed',
     'kind': 'no_school'},
    {'date': '2027-01-18',
     'title': 'Martin Luther King Jr. Day, campus closed',
     'kind': 'no_school'},
    {'date': '2027-02-11', 'end_date': '2027-02-12',
     'title': 'ELC virtual conferences, no classes for ELC students only',
     'kind': 'conference'},
    {'date': '2027-02-15', 'title': "Presidents' Day, campus closed",
     'kind': 'no_school'},
    {'date': '2027-02-16',
     'title': 'Professional Development, no classes for students',
     'kind': 'pd_day'},
    {'date': '2027-03-09', 'title': 'Eid al Fitr, campus closed',
     'kind': 'no_school'},
    {'date': '2027-03-15', 'end_date': '2027-03-28',
     'title': 'Spring break, campus closed',
     'kind': 'no_school'},
    {'date': '2027-04-22', 'title': 'Passover, campus closed',
     'kind': 'no_school'},
    {'date': '2027-04-23', 'end_date': '2027-04-26',
     'title': 'UD virtual conferences, no classes for UD students',
     'kind': 'conference'},
    {'date': '2027-05-27', 'end_date': '2027-05-28',
     'title': 'ELC & LD virtual conferences, no classes for ELC & LD students',
     'kind': 'conference'},
    {'date': '2027-05-31', 'title': 'Memorial Day, campus closed',
     'kind': 'no_school'},
    {'date': '2027-06-04',
     'title': 'Graduation, no classes for UD students only',
     'kind': 'conference'},
    {'date': '2027-06-18',
     'title': 'Last day of school, half day for students',
     'kind': 'first_last_day'},
)

# Hopkins Public Schools 2026-27 (PDF rev 3/16/2026). Nora's roster says
# Eisenhower; Malachi/Mecca are at Eisenhower Elementary. E-12 and E-5
# closures only — middle/high conference days stay out.
HOPKINS_EISENHOWER_2026_27 = (
    {'date': '2026-08-31',
     'title': 'First day of school, grades 1-5',
     'kind': 'first_last_day'},
    {'date': '2026-09-01',
     'title': 'First day of school, kindergarten',
     'kind': 'first_last_day'},
    {'date': '2026-09-07', 'title': 'Labor Day, no school',
     'kind': 'no_school'},
    {'date': '2026-09-21', 'title': 'Yom Kippur, no school',
     'kind': 'no_school'},
    {'date': '2026-10-12',
     'title': 'Grading day and professional development, no school E-5',
     'kind': 'pd_day'},
    {'date': '2026-10-13', 'end_date': '2026-10-14',
     'title': 'Conferences, no school E-5',
     'kind': 'conference'},
    {'date': '2026-10-15', 'end_date': '2026-10-16',
     'title': 'MEA, no school',
     'kind': 'no_school'},
    {'date': '2026-11-03',
     'title': 'Professional development, no school',
     'kind': 'pd_day'},
    {'date': '2026-11-25', 'end_date': '2026-11-27',
     'title': 'Thanksgiving break, no school',
     'kind': 'no_school'},
    {'date': '2026-11-30',
     'title': 'Professional development, no school',
     'kind': 'pd_day'},
    {'date': '2026-12-21', 'end_date': '2027-01-01',
     'title': 'Winter break, no school',
     'kind': 'no_school'},
    {'date': '2027-01-18',
     'title': 'Martin Luther King Jr. Day, no school',
     'kind': 'no_school'},
    {'date': '2027-01-22', 'title': 'Grading day, no school',
     'kind': 'pd_day'},
    {'date': '2027-02-15',
     'title': 'Professional development, no school',
     'kind': 'pd_day'},
    {'date': '2027-03-05',
     'title': 'Grading day and professional development, no school E-5',
     'kind': 'pd_day'},
    {'date': '2027-03-08', 'end_date': '2027-03-09',
     'title': 'Conferences, no school E-5',
     'kind': 'conference'},
    {'date': '2027-03-10', 'title': 'Eid al-Fitr, no school',
     'kind': 'no_school'},
    {'date': '2027-03-26',
     'title': 'Professional development, no school',
     'kind': 'pd_day'},
    {'date': '2027-03-29', 'end_date': '2027-04-02',
     'title': 'Spring break, no school',
     'kind': 'no_school'},
    {'date': '2027-05-17', 'title': 'Eid al-Adha, no school',
     'kind': 'no_school'},
    {'date': '2027-05-31', 'title': 'Memorial Day, no school',
     'kind': 'no_school'},
    {'date': '2027-06-09', 'title': 'Last day of school',
     'kind': 'first_last_day'},
)

# Fort Worth ISD Traditional 2026-27 for Waverly Park. Alix: use Ft. Worth
# (not Lynbrook NY). Student days only.
FWISD_WAVERLY_PARK_2026_27 = (
    {'date': '2026-08-10', 'title': 'First day of school',
     'kind': 'first_last_day'},
    {'date': '2026-09-07', 'title': 'Labor Day, no school',
     'kind': 'no_school'},
    {'date': '2026-09-21', 'title': 'Student holiday, no school',
     'kind': 'no_school'},
    {'date': '2026-10-08', 'end_date': '2026-10-12',
     'title': 'Fall break, no school',
     'kind': 'no_school'},
    {'date': '2026-11-23', 'end_date': '2026-11-27',
     'title': 'Thanksgiving break, no school',
     'kind': 'no_school'},
    {'date': '2026-12-21', 'end_date': '2027-01-04',
     'title': 'Winter break, no school',
     'kind': 'no_school'},
    {'date': '2027-01-18',
     'title': 'Martin Luther King Jr. Day, no school',
     'kind': 'no_school'},
    {'date': '2027-02-15',
     'title': "Presidents' Day, no school",
     'kind': 'no_school'},
    {'date': '2027-03-15', 'end_date': '2027-03-19',
     'title': 'Spring break, no school',
     'kind': 'no_school'},
    {'date': '2027-03-26', 'title': 'Good Friday, no school',
     'kind': 'no_school'},
    {'date': '2027-05-21', 'title': 'Last day of school',
     'kind': 'first_last_day'},
)

# Preset fields (2026-09-01):
#   domains     — the school's own sender domains. A GENERIC preset applies
#                 to a family only when their inbox already carries mail
#                 from one of these (or the timezone + full-name rule).
#   timezone    — the school's IANA zone, for the full-name rule.
#   generic     — the school name is one common surname / place word
#                 (Eisenhower, Waverly Park). There is an Eisenhower in
#                 nearly every state; "Eisenhower Middle School" typed by a
#                 family in New York must NOT get Hopkins, Minnesota's
#                 holidays pinned on their kid. A blank is recoverable;
#                 another state's calendar under a kid's name is not.
#   place_words — words that make a typed name the FULL name of THIS
#                 school ("Eisenhower Elementary Hopkins"), accepted only
#                 together with a matching timezone.
# Cobb County School District (GA) 2026-27, read 2026-09-03 off the two PDFs
# Kristin Pinnell's district publishes for Harrison High School and Lost
# Mountain Middle School (cobbk12.org/harrison/calendars and
# cobbk12.org/lostmountain/calendars). District-wide closures; the
# elementary/middle conference week is on the middle-school preset only.
_COBB_COUNTY_2026_27_COMMON = (
    {'date': '2026-09-07', 'title': 'Labor Day - school closed',
     'kind': 'no_school'},
    {'date': '2026-09-21', 'end_date': '2026-09-25',
     'title': 'Fall Break - school closed', 'kind': 'no_school'},
    {'date': '2026-10-12', 'title': 'Digital Learning Day', 'kind': 'pd_day'},
    {'date': '2026-11-03', 'title': 'Election Day - student holiday',
     'kind': 'no_school'},
    {'date': '2026-11-23', 'end_date': '2026-11-27',
     'title': 'Thanksgiving Holidays - school closed', 'kind': 'no_school'},
    {'date': '2026-12-01', 'title': 'Digital Learning Day', 'kind': 'pd_day'},
    {'date': '2026-12-17', 'end_date': '2026-12-18',
     'title': 'Early Release - all levels', 'kind': 'half_day'},
    {'date': '2026-12-21', 'end_date': '2027-01-04',
     'title': 'Winter Holidays - school closed', 'kind': 'no_school'},
    {'date': '2027-01-18', 'title': 'MLK, Jr. Day - school closed',
     'kind': 'no_school'},
    {'date': '2027-02-15', 'end_date': '2027-02-19',
     'title': 'Winter Break - school closed', 'kind': 'no_school'},
    {'date': '2027-03-01', 'title': 'Digital Learning Day', 'kind': 'pd_day'},
    {'date': '2027-04-05', 'end_date': '2027-04-09',
     'title': 'Spring Break - school closed', 'kind': 'no_school'},
    {'date': '2027-05-17', 'end_date': '2027-05-19',
     'title': 'Early Release - all levels', 'kind': 'half_day'},
    {'date': '2027-05-19', 'title': 'Last Day of School',
     'kind': 'first_last_day'},
    {'date': '2027-05-31', 'title': 'Memorial Day - school closed',
     'kind': 'no_school'},
)
COBB_HARRISON_HIGH_2026_27 = _COBB_COUNTY_2026_27_COMMON
COBB_LOST_MOUNTAIN_MIDDLE_2026_27 = _COBB_COUNTY_2026_27_COMMON + (
    {'date': '2026-10-13', 'end_date': '2026-10-16',
     'title': 'Elementary/Middle School Conference Week',
     'kind': 'conference'},
)

# Minneapolis Public Schools 2026-27 (district calendar, read off the
# district's published calendar 2026-09-09 for Emily Arsenault's first
# letter: Keewaydin Elementary, August). Only dates the published
# calendar states; Presidents' Day and the like are NOT here because
# they were not read off the source. mpls.k12.mn.us is the Finalsite
# sender domain; mpschools.org is the district's newer site.
MPS_2026_27 = (
    {'date': '2026-09-08', 'title': 'First day of school (grades 1-12)',
     'kind': 'first_last_day'},
    {'date': '2026-09-10', 'title': 'First day of school (Pre-K and Kindergarten)',
     'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'No school (Yom Kippur)', 'kind': 'no_school'},
    {'date': '2026-10-14', 'title': 'Parent-teacher conferences (no school)',
     'kind': 'conference'},
    {'date': '2026-10-15', 'end_date': '2026-10-16', 'title': 'MEA break (no school)',
     'kind': 'no_school'},
    {'date': '2026-11-13', 'title': 'Record-keeping day (no school)',
     'kind': 'no_school'},
    {'date': '2026-11-25', 'end_date': '2026-11-27',
     'title': 'Thanksgiving break (no school)', 'kind': 'no_school'},
    {'date': '2026-12-21', 'end_date': '2027-01-01',
     'title': 'Winter break (no school, classes resume Jan 4)', 'kind': 'no_school'},
    {'date': '2027-01-18', 'title': 'No school (Martin Luther King Jr. Day)',
     'kind': 'no_school'},
    {'date': '2027-02-12', 'title': 'Parent-teacher conferences (no school)',
     'kind': 'conference'},
    {'date': '2027-04-05', 'end_date': '2027-04-09', 'title': 'Spring break (no school)',
     'kind': 'no_school'},
    {'date': '2027-05-31', 'title': 'No school (Memorial Day)', 'kind': 'no_school'},
    {'date': '2027-06-11', 'title': 'Last day of school', 'kind': 'first_last_day'},
)

# Williamson County Schools (TN) 2026-27, board-approved Nov 17, 2025,
# read 2026-10-20 off docs.wcs.edu for Meg Roth's two schools (Walnut
# Grove Elementary, Grassland Middle). District-wide days only; the K-5
# early releases are elementary only and stay out.
WCS_2026_27 = (
    {'date': '2026-08-10', 'title': 'First day of school (grades 1-12), half day',
     'kind': 'first_last_day'},
    {'date': '2026-08-17',
     'title': 'First full day for Pre-K and kindergarten',
     'kind': 'first_last_day'},
    {'date': '2026-09-07', 'title': 'Labor Day, no school', 'kind': 'no_school'},
    {'date': '2026-10-12', 'end_date': '2026-10-16',
     'title': 'Fall break, no school', 'kind': 'no_school'},
    {'date': '2026-11-03', 'title': 'Election Day, no students',
     'kind': 'pd_day'},
    {'date': '2026-11-23', 'end_date': '2026-11-27',
     'title': 'Thanksgiving break, no school', 'kind': 'no_school'},
    {'date': '2026-12-18', 'title': 'End of first semester, half day',
     'kind': 'half_day'},
    {'date': '2026-12-21', 'end_date': '2027-01-04',
     'title': 'Winter break, no school', 'kind': 'no_school'},
    {'date': '2027-01-18', 'title': 'Martin Luther King Jr. Day, no school',
     'kind': 'no_school'},
    {'date': '2027-02-12', 'end_date': '2027-02-15',
     'title': "Mid-winter break and Presidents' Day, no school",
     'kind': 'no_school'},
    {'date': '2027-03-15', 'end_date': '2027-03-19',
     'title': 'Spring break, no school', 'kind': 'no_school'},
    {'date': '2027-03-26', 'title': 'Spring holiday, no school',
     'kind': 'no_school'},
    {'date': '2027-05-27', 'title': 'Last day for students, half day',
     'kind': 'first_last_day'},
)

# Distinctive names (ECFS, Avenues, Breck, Riverdale ...) are not generic
# and keep today's behaviour: the name alone is enough.
#
# A DISTRICT preset (`district: True`, 2026-09-09) is a published year
# shared by every school in a public district. It is never matched by
# the typed school name alone (a district has hundreds of schools and
# the family typed one of them); it applies when the typed name carries
# the explicit district name, or names a school in `schools`,
# with supporting family timezone or district mail. Family mail by itself
# never establishes which district a particular child attends.
PRESETS = {
    'mps-2026-27': {
        'school_key': 'minneapolis-public-schools',
        'school_name': 'Minneapolis Public Schools',
        'district': True,
        'generic': True,
        'domains': ('mpls.k12.mn.us', 'mpschools.org'),
        'timezone': 'America/Chicago',
        'source_url': (
            'https://resources.finalsite.net/images/v1773169079/'
            'mplsk12mnus/ge5clwh0shgydwvthwbs/'
            'SYCalendar-English-2026-27.pdf'),
        'place_words': ('minneapolis', 'mpls', 'minneapolis public'),
        'schools': ('keewaydin',),
        'dates': MPS_2026_27,
    },
    # Williamson County Schools, TN (2026-10-20). "Walnut Grove" is a
    # common name, so the district year needs wcs.edu mail or the
    # family's Central timezone with a listed school.
    'wcs-2026-27': {
        'school_key': 'williamson-county-schools',
        'school_name': 'Williamson County Schools',
        'district': True,
        'generic': True,
        'domains': ('wcs.edu',),
        'timezone': 'America/Chicago',
        'source_url': (
            'https://docs.wcs.edu/pdf/hr/'
            'Student-School-Calendar-2026-2027.pdf'),
        'place_words': ('williamson county', 'wcs', 'franklin'),
        'schools': ('grassland', 'grassland middle', 'walnut grove',
                    'walnut grove elementary'),
        'dates': WCS_2026_27,
    },
    # Cobb County, GA (2026-09-03). "Harrison" alone is a generic name
    # (Harrison NY, Harrison NJ...), so it needs proof: the pinned family,
    # district mail in the inbox, or the full typed name in the district's
    # timezone. "Lost Mountain" is distinctive.
    'cobb-harrison-high-2026-27': {
        'school_key': 'harrison',
        'school_name': 'Harrison High School',
        'generic': True,
        'families': ('krissi85de@gmail.com',),
        'domains': ('cobbk12.org',),
        'timezone': 'America/New_York',
        'source_url': (
            'https://media.cobbk12.org/media/WWWCobb/medialib/'
            '2026-27-year-at-a-glance.59da33112275.pdf'),
        'place_words': ('cobb', 'cobbk12', 'kennesaw', 'harrison high'),
        'dates': COBB_HARRISON_HIGH_2026_27,
    },
    'cobb-lost-mountain-middle-2026-27': {
        'school_key': 'lost-mountain',
        'school_name': 'Lost Mountain Middle School',
        'domains': ('cobbk12.org',),
        'timezone': 'America/New_York',
        'source_url': (
            'https://media.cobbk12.org/media/WWWCobb/medialib/'
            '2026-27-year-at-a-glance.59da33112275.pdf'),
        'dates': COBB_LOST_MOUNTAIN_MIDDLE_2026_27,
    },

    'ecfs-2026-27': {
        'school_key': 'ecfs.org',
        'school_name': 'Ethical Culture Fieldston School',
        'domains': ('ecfs.org',),
        'timezone': 'America/New_York',
        'source_url': 'https://www.ecfs.org/ecfs-short-calendar/',
        'dates': ECFS_SHORT_CALENDAR_2026_27,
    },
    'mds-brooklyn-2026-27': {
        'school_key': 'montessori-day-school-of-brooklyn',
        'school_name': 'Montessori Day School of Brooklyn',
        'domains': ('montessoridayschool.org',),
        'timezone': 'America/New_York',
        'source_url': 'https://www.montessoridayschool.org/calendar',
        'dates': MDS_BROOKLYN_2026_27,
    },
    'avenues-ny-2026-27': {
        'school_key': 'avenues-the-world',
        'school_name': 'Avenues The World School',
        'domains': ('avenues.org',),
        'timezone': 'America/New_York',
        # One parent's emailed screenshot. Not a public source, so mail
        # from avenues.org and a New York timezone are not enough.
        'from_account': True,
        'families': ('grace.b.ormond@gmail.com',),
        'dates': AVENUES_NY_FAMILY_CALENDAR_2026_27,
    },
    'hopkins-eisenhower-2026-27': {
        'school_key': 'eisenhower',
        'school_name': 'Eisenhower',
        'generic': True,
        # The family this year was seeded for (2026-09-01). A pinned family
        # never needs inbox or timezone proof; every other family does.
        'families': ('norafmurphy@gmail.com',),
        'domains': ('hopkinsschools.org',),
        'timezone': 'America/Chicago',
        'source_url': (
            'https://www.hopkinsschools.org/fs/resource-manager/view/'
            'b207b195-c695-41e7-869b-0cd2d6158af3'),
        'place_words': ('hopkins', 'hopkinsschools', 'minnetonka'),
        'dates': HOPKINS_EISENHOWER_2026_27,
    },
    'fwisd-waverly-park-2026-27': {
        'school_key': 'waverly-park',
        'school_name': 'Waverly Park',
        'domains': ('fwisd.org',),
        'timezone': 'America/Chicago',
        'source_url': (
            'https://resources.finalsite.net/images/v1789593116/fwisdorg/'
            'jucfh8l7efkl4n1nio8g/'
            'Calendar-2026-2027_Traditional-English.pdf'),
        'place_words': ('fwisd', 'fort worth', 'fortworth'),
        'dates': FWISD_WAVERLY_PARK_2026_27,
    },
}

# find_calendar / preset_for_school context for callers that are not one
# family: the preset seeder (looking up the preset's OWN row) and the admin
# coverage inventory. Never pass this on a render or seed-for-user path.
ANY_FAMILY = {'_any_family': True}

# Title needles that mean "this row is already the published school day."
# Used so First day of school (already in the brief) is not added twice.
_STRUCTURE_DEDUP_NEEDLES = (
    'first day', 'last day', 'school closed', 'no school', 'no classes',
    'yom kippur', 'indigenous', 'fall recess', 'winter recess',
    'spring recess', 'professional development', 'conference',
    'half day', 'eid', 'passover', 'memorial day', 'presidents day',
    "founder's day", 'founders day', 'martin luther',
)

# A synagogue/church service on the same date as a stored closure must
# not count as that closure. "yom kippur" is a structure needle, so
# "Yom Kippur morning service" would otherwise steal the stamp and then
# survive apply_congregation_adult. School-closed wording still matches.
_ADULT_SERVICE_SHAPE_RE = re.compile(
    r'\b(?:services?|sanctuary|yizkor|kol\s+nidre|sermon|tickets?|'
    r'memorial\s+book|yahrzeit)\b',
    re.IGNORECASE,
)
_SCHOOL_DAY_SHAPE_RE = re.compile(
    r'\b(?:school\s+closed|schools\s+closed|no\s+school|no\s+classes|'
    r'early\s+dismissal|half\s+day|building\s+closed)\b',
    re.IGNORECASE,
)

# Known public ICS URLs (not date presets). Probe these first so the
# automatic path can succeed against a real school, not just ECFS.
# Concierge Google 2026-08-15: page_148.ics is the live public feed;
# calendar_378.ics stays as a fallback.
SCHOOL_ICS_URLS = {
    'horacemann.org': (
        'https://www.horacemann.org/calendar/page_148.ics',
        'https://www.horacemann.org/calendar/calendar_378.ics',
    ),
}

# Published HTML / PDF calendar pages from the agent Google sweep
# (spec (b) — not product automation). Discover follows these the
# same way it follows an email "click here": ICS nested on the page
# wins; otherwise extract dates and park as needs_user.
SCHOOL_CALENDAR_PAGES = {
    'ecfs.org': (
        'https://www.ecfs.org/ecfs-short-calendar/',
        'https://www.ecfs.org/family-portal/calendar/',
    ),
    'dalton.org': (
        'https://www.dalton.org/academic-calendar',
        'https://www.dalton.org/calendar',
    ),
    'brearley.org': (
        'https://www.brearley.org/academic-calendar/',
    ),
    'trinityschoolnyc.org': (
        'https://www.trinityschoolnyc.org/calendar-news-and-media/calendar',
    ),
    'horacemann.org': (
        'https://www.horacemann.org/pagecalpop.cfm?calview=grid&p=148&period=month',
    ),
    'riverdale.edu': (
        'https://www.riverdale.edu/wp-content/uploads/2026/02/2026-27-parent-calendar-REV-050726.pdf',
    ),
    # Minneapolis Public Schools (2026-09-09): the district's calendar
    # page on both of its domains, plus the published 2026-27 PDF.
    'mpls.k12.mn.us': (
        'https://mpls.k12.mn.us/calendars',
        'https://resources.finalsite.net/images/v1773169079/mplsk12mnus/ge5clwh0shgydwvthwbs/SYCalendar-English-2026-27.pdf',
    ),
    'mpschools.org': (
        'https://www.mpschools.org/about-mps/calendars',
    ),
}

# Known domains for the coverage sweep. Keys are the *legacy* slugs
# (school_key(..., fold=False)) so existing prod rows still match.
# guess_domain compares by folded school_key, so ECFS / Dalton /
# Horace Mann still resolve after trailing "school" is stripped.
SCHOOL_DOMAINS = {
    'ethical-culture-fieldston-school': 'ecfs.org',
    'the-dalton-school': 'dalton.org',
    'the-brearley-school': 'brearley.org',
    'trinity-school': 'trinityschoolnyc.org',
    'the-spence-school': 'spenceschool.org',
    'the-chapin-school': 'chapin.edu',
    'the-nightingale-bamford-school': 'nightingale.org',
    'collegiate-school': 'collegiateschool.org',
    'riverdale-country-school': 'riverdale.edu',
    'horace-mann-school': 'horacemann.org',
    'saint-ann-s-school': 'saintannsny.org',
    'the-brownstone-school': 'brownstoneschool.org',
    'keewaydin-elementary': 'mpls.k12.mn.us',
    'keewaydin': 'mpls.k12.mn.us',
    'minneapolis-public-schools': 'mpls.k12.mn.us',
}

_CALENDAR_DOC_HINT = re.compile(
    r'calendar|school[\s_\-]*year|important[\s_\-]+dates|year[\s_\-]+at[\s_\-]+a[\s_\-]+glance',
    re.I,
)
_CLICK_HERE_RE = re.compile(
    r'click\s+here|tap\s+here|view\s+(it|this|here)|read\s+more|'
    r'see\s+(the\s+)?calendar|subscribe\s+here',
    re.I,
)
_PUBLISHED_CAL_PATH_RE = re.compile(
    r'academic[-_]?calendar|short[-_]?calendar|important[-_]?dates|'
    r'year[-_]?at[-_]?a[-_]?glance|parent[-_]?calendar',
    re.I,
)
_CLOSURE_HINT = re.compile(
    r'school closed|no school|schools closed|'
    r'professional development|first day of (school|classes)|'
    r'last day of (school|classes)|thanksgiving recess|winter recess',
    re.I,
)
_PDF_URL_RE = re.compile(
    r'(https?://[^\s<>"\']+\.pdf(?:\?[^\s<>"\']*)?)',
    re.I,
)
_PDF_HREF_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    re.I | re.S,
)
_PDF_ATTACH_RE = re.compile(
    r'\[([^\]]+\.pdf)\]',
    re.I,
)

_CLASSIFY = (
    ('half_day', (
        'half day', 'half-day', 'early dismissal', 'noon dismissal',
        '12:30 dismissal', '12:30pm dismissal', 'early release',
    )),
    ('pd_day', (
        'professional development', 'staff development',
        'faculty/staff', 'faculty and staff', 'no classes for students',
    )),
    ('conference', (
        'parent-teacher', 'parent teacher', 'conferences', 'conference day',
    )),
    ('first_last_day', (
        'first day of school', 'first day of classes', 'last day of classes',
        'last day of school', 'first day', 'last day',
    )),
    ('no_school', (
        'no school', 'school closed', 'schools closed', 'holiday',
        'recess', 'break', 'closed',
    )),
)


def _truthy(val):
    return (str(val or '').strip().lower() in ('1', 'true', 'yes', 'on'))


_OFF_VALUES = ('0', 'false', 'no', 'off')


def _killsw_on(name):
    """Kill-switch read: unset = ON; an off-value turns it off."""
    return str(os.environ.get(name) or '').strip().lower() not in _OFF_VALUES


def school_calendar_spine_enabled():
    """Published school days ride the letter. KILL SWITCH (unset = ON)
    since 2026-09-09 — founder, after Emily Arsenault's first letter
    carried almost no school dates: "make sure it always looks for the
    school calendar." Was a default-OFF rollout flag from 2026-08-15.
    Set `0` to restore the pre-spine letter byte for byte."""
    return _killsw_on('SCHOOL_CALENDAR_SPINE')


def school_calendar_assurance_enabled():
    """Gap D intro line ("We've got … calendar. N days off…"). Default
    OFF. Spine can be on (Remember / Coming Up dates still flow) while
    this stays off so the sentence never lands in mail and never stamps
    school_calendar_announcements. SUNSET: flip ON when the founder
    wants the intro in emails, then delete the flag once that is the
    default (coverage universal enough that saying it is no longer news).
    """
    return _truthy(os.environ.get('SCHOOL_CALENDAR_ASSURANCE'))


def school_calendar_fleet_enabled():
    """Every family reads their own school's stored closures, not just
    the founder. KILL SWITCH (unset = ON) since 2026-09-09, chained to
    SCHOOL_CALENDAR_SPINE, read at call time; set `0` for the founder-only
    allowlist this was born with.

    Born 2026-08-31: fourteen schools had a stored 2026-27 year on file
    (23 families) and not one of those families could see it, because
    `enabled_for` gated on FOUNDER_ALLOWLIST and `SCHOOL_CALENDAR_ACCOUNTS`
    can only NARROW that frozenset. Seeding a calendar therefore did
    nothing for anybody but the founder, and no env var could change it.

    A family with no stored calendar renders exactly as before: every
    consumer reads `get_school_calendar_events_for_user`, which returns
    nothing when the school has no row. The intro sentence is NOT part of
    this — it keeps its own SCHOOL_CALENDAR_ASSURANCE gate, so flipping
    this adds dates and no new prose.

    SUNSET: retire (make unconditional, delete this flag and
    FOUNDER_ALLOWLIST together) once ON two clean weeks with no family
    reporting a closure we published that their school did not have.
    """
    if not school_calendar_spine_enabled():
        return False
    return _killsw_on('SCHOOL_CALENDAR_FLEET')


def school_calendar_lookup_enabled():
    """A family's build LOOKS for a calendar the store does not have.

    KILL SWITCH (unset = ON, chained to the spine), 2026-09-09. Before
    this, `discover_school` ran only from an admin URL, the coverage
    sweep, and the founder-only ledger build, so a new family whose
    school had no preset and whose inbox never carried the district
    calendar (Emily Arsenault, Keewaydin Elementary, Minneapolis) got a
    first letter with no school dates at all. ON: `ensure_calendars_for_user`
    runs on a live build for every registered school with no active
    year on file, once per school per REFRESH_AFTER_DAYS, inside a
    wall-clock budget (`SCHOOL_CALENDAR_LOOKUP_SECONDS`, default 90,
    15-300), and a published page or PDF whose extracted dates pass
    `page_dates_trustworthy` is stored ACTIVE instead of parked for a
    human. That founder note is OFF for the ordinary live-build path
    (commit 20c1c6e turned it off; `ensure_calendars_for_user`'s default
    `notify=None` stays quiet) — the nightly web-search job
    (`school_calendar_search.py`, 2026-09-27) is what tells the founder
    now, in one combined daily report, not a note per school. Set `0` to
    go back to admin-only discovery with pages parked as needs_user.
    SUNSET: retire the switch after two clean weeks of new signups; keep
    the rule."""
    if not school_calendar_spine_enabled():
        return False
    return _killsw_on('SCHOOL_CALENDAR_LOOKUP')


def lookup_budget_seconds():
    raw = (os.environ.get('SCHOOL_CALENDAR_LOOKUP_SECONDS') or '').strip()
    try:
        val = int(raw) if raw else 90
    except ValueError:
        val = 90
    return max(15, min(val, 300))


def _narrow_allowlist(allowed, env_name):
    raw = (os.environ.get(env_name) or '').strip()
    if not raw:
        return allowed
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def _narrow_or_all(env_name):
    """Fleet scope: an address list narrows it, empty means everyone."""
    raw = (os.environ.get(env_name) or '').strip()
    if not raw:
        return None
    return frozenset(e.strip().lower() for e in raw.split(',') if e.strip())


def enabled_for(email):
    if not school_calendar_spine_enabled():
        return False
    addr = (email or '').strip().lower()
    if school_calendar_fleet_enabled():
        scope = _narrow_or_all('SCHOOL_CALENDAR_ACCOUNTS')
        return bool(addr) and (scope is None or addr in scope)
    return addr in _narrow_allowlist(FOUNDER_ALLOWLIST, 'SCHOOL_CALENDAR_ACCOUNTS')


def _preset_key(preset):
    return (school_key((preset or {}).get('school_key'))
            or school_key((preset or {}).get('school_name')))


def preset_is_generic(preset):
    """A preset whose name is one common surname / place word.

    Explicit `generic: True`, or a school_name that folds to a single
    word. Distinctive multi-word names (Ethical Culture Fieldston,
    Avenues The World) are never generic.
    """
    if not isinstance(preset, dict):
        return False
    if preset.get('generic') or preset.get('district'):
        return True
    folded = _fold_phrase((preset.get('school_name') or '').lower())
    words = [w for w in re.findall(r'[a-z0-9]+', folded) if w]
    return len(words) <= 1


def _sender_domain(sender):
    m = re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
    if not m:
        return ''
    return m.group(1).strip('.').rstrip('>')


def sender_domains_for_user(db, user_id):
    """Domains this family's inbox has already shown the scanner.

    Reuses the cheapest existing read (`get_scanner_seen_mail`:
    processed_emails plus capture_log). Never fetches Gmail. Fails
    CLOSED to an empty set — no evidence means no generic preset.
    """
    out = set()
    if db is None or not user_id:
        return out
    try:
        rows = db.get_scanner_seen_mail(user_id, limit=2000) or []
    except Exception as e:
        print('[school-calendar] sender-domain read skipped: %s' % e)
        return out
    for r in rows:
        d = _sender_domain((r or {}).get('sender') if isinstance(r, dict) else '')
        if d:
            out.add(d)
    return out


def user_context(db, user_id):
    """What preset_applies needs to know about one family.

    {'timezone': users.timezone, 'sender_domains': set()}. Every read
    fails closed to blank, which means a generic preset does not apply.
    """
    ctx = {'timezone': '', 'sender_domains': set(), 'user_id': user_id,
           'email': ''}
    if db is None or not user_id:
        return ctx
    try:
        user = db.get_user(user_id) or {}
        ctx['timezone'] = (user.get('timezone') or '').strip()
        ctx['email'] = (user.get('email') or '').strip().lower()
    except Exception as e:
        print('[school-calendar] user timezone read skipped: %s' % e)
    ctx['sender_domains'] = sender_domains_for_user(db, user_id)
    return ctx


def _domain_hit(have, wanted):
    for h in have:
        h = (h or '').lower().strip()
        for d in wanted:
            d = (d or '').lower().strip()
            if d and (h == d or h.endswith('.' + d)):
                return True
    return False


def _screenshot_preset(preset):
    """Dates copied from one parent's email, not a public school page."""
    return bool(isinstance(preset, dict) and preset.get('from_account'))


def preset_applies(user_ctx, preset):
    """May this preset's dates be shown to THIS family?

    A screenshot preset stays with the account that sent it. Mail from
    the school and a matching timezone do not copy those dates.
    Distinctive public preset → always. Generic preset (one common word) →
    only when (1) the family's inbox carries mail from the school's own
    sender domain, or (2) the family's stored timezone matches the
    school's AND the typed school name is the full name (carries one of
    the preset's place words). No context, or neither test → False, and
    nothing renders. Used by BOTH preset_for_school and find_calendar.
    ANY_FAMILY is the one non-family caller escape (seeder, admin
    inventory) and it does not unlock a screenshot.
    """
    if _screenshot_preset(preset):
        ctx = user_ctx if isinstance(user_ctx, dict) else None
        fam = ((ctx or {}).get('email') or '').strip().lower()
        allowed = {(f or '').strip().lower()
                   for f in (preset.get('families') or ())}
        return bool(fam and fam in allowed)
    if not preset_is_generic(preset):
        return True
    ctx = user_ctx if isinstance(user_ctx, dict) else None
    if not ctx:
        return False
    if ctx.get('_any_family'):
        return True
    fam = (ctx.get('email') or '').strip().lower()
    if fam and fam in {(f or '').strip().lower()
                       for f in (preset.get('families') or ())}:
        return True
    if _domain_hit(ctx.get('sender_domains') or (), preset.get('domains') or ()):
        return True
    tz = (ctx.get('timezone') or '').strip()
    if tz and tz == (preset.get('timezone') or ''):
        typed_raw = ctx.get('typed_school') or ''
        typed = ' '.join(re.findall(r'[a-z0-9]+', typed_raw.lower()))
        if typed:
            padded = ' ' + typed + ' '
            for w in preset.get('place_words') or ():
                wf = ' '.join(re.findall(r'[a-z0-9]+', (w or '').lower()))
                if wf and (' ' + wf + ' ') in padded:
                    return True
            # A school the district preset lists by name, typed in the
            # district's own timezone (Keewaydin Elementary, Chicago).
            typed_key = school_key(typed_raw)
            for name in preset.get('schools') or ():
                if typed_key and typed_key == school_key(name):
                    return True
    return False


def _with_typed(user_ctx, typed_name):
    if not isinstance(user_ctx, dict):
        return user_ctx
    ctx = dict(user_ctx)
    ctx['typed_school'] = typed_name or ''
    return ctx


def _full_name_key(school_name, preset):
    """Key of a typed FULL name with this generic preset's place words
    removed ("Eisenhower Elementary Hopkins" → eisenhower), or '' when
    the typed name carries none of them."""
    words = re.findall(r'[a-z0-9]+', (school_name or '').lower())
    if not words:
        return ''
    place = set()
    for w in (preset or {}).get('place_words') or ():
        place.update(re.findall(r'[a-z0-9]+', (w or '').lower()))
    if not place or not (set(words) & place):
        return ''
    rest = ' '.join(w for w in words if w not in place)
    return school_key(rest) if rest else ''


def preset_is_district(preset):
    return bool(isinstance(preset, dict) and preset.get('district'))


def _district_typed_hit(school_name, preset):
    """Only a listed school or an explicit district name establishes membership.

    A city in a private school's name is not public-district enrollment.
    """
    words = re.findall(r'[a-z0-9]+', (school_name or '').lower())
    if not words:
        return False
    padded = ' ' + ' '.join(words) + ' '
    district_name = ' '.join(re.findall(
        r'[a-z0-9]+', (preset.get('school_name') or '').lower()))
    if district_name and (' ' + district_name + ' ') in padded:
        return True
    key = school_key(school_name)
    for name in (preset or {}).get('schools') or ():
        if key and key == school_key(name):
            return True
    return False


def _district_hit(school_name, preset, user_ctx):
    """District membership must be evidence about this roster school."""
    return bool(preset_is_district(preset)
                and _district_typed_hit(school_name, preset))


def _typed_matches_preset(school_name, preset):
    key = school_key(school_name)
    pk = _preset_key(preset)
    if not key or not pk:
        return False
    if pk == key:
        return True
    # A full typed name ('Waverly Park Elementary FWISD') keys onto the
    # preset whether or not the preset is generic; generic ones then still
    # have to pass preset_applies.
    return _full_name_key(school_name, preset) == pk


def preset_for_school(school_name, user_ctx=None):
    """Published year for a roster school name, or None.

    Matches ECFS / Ethical Culture Fieldston School / ecfs.org onto the
    2026-27 short calendar. Unknown schools return None — we never invent
    dates. A GENERIC preset (Eisenhower, Waverly Park) needs `user_ctx`
    (see user_context) and preset_applies; without it, None. The full
    name ("Eisenhower Elementary Hopkins") keys onto the same preset.
    """
    if not school_key(school_name):
        return None
    # A child's exact school always wins over a district fallback.
    for preset in PRESETS.values():
        if _typed_matches_preset(school_name, preset):
            if preset_applies(_with_typed(user_ctx, school_name), preset):
                return preset
            return None
    for preset in PRESETS.values():
        if (_district_hit(school_name, preset, user_ctx)
                and preset_applies(_with_typed(user_ctx, school_name), preset)):
            return preset
    return None


def preset_for_calendar_row(cal):
    """The preset a stored calendar row was seeded from, or None."""
    if not isinstance(cal, dict):
        return None
    keys = set()
    for raw in (cal.get('school_key') or '', cal.get('school_name') or ''):
        if raw:
            keys.add(school_key(raw, fold=True))
    keys.discard('')
    if not keys:
        return None
    for preset in PRESETS.values():
        if _preset_key(preset) in keys:
            return preset
    return None


def valid_published_source_url(value):
    """Return a safe public HTTP(S) source URL, never a browser capability."""
    raw = str(value or '').strip()
    if (not raw or any(char in raw for char in '\\"\'<>')
            or any(ord(char) < 33 or char.isspace() for char in raw)):
        return ''
    try:
        parsed = urlparse(raw)
        parsed.port
    except (TypeError, ValueError):
        return ''
    if (parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or not _url_is_fetchable(raw, resolve=False)):
        return ''
    try:
        import ipaddress
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        return ''
    return raw


def published_source_url(cal, event_row):
    """The source bound to this stored calendar and exact published row."""
    if not isinstance(cal, dict) or not isinstance(event_row, dict):
        return ''
    # source_url is a verified display/provenance link.  It must win over
    # the refresh feed because a public PDF or page is not necessarily an
    # ingestible feed.  Refresh continues to read feed_url only.
    for candidate in (cal.get('source_url'), cal.get('feed_url'), cal.get('source')):
        safe = valid_published_source_url(candidate)
        if safe:
            return safe
    preset = preset_for_calendar_row(cal)
    if not preset:
        return ''
    source_url = valid_published_source_url(preset.get('source_url'))
    if not source_url:
        return ''
    date = str(event_row.get('date') or '')[:10]
    title = str(event_row.get('title') or '').strip()
    for published in preset.get('dates') or ():
        if (str(published.get('date') or '')[:10] == date
                and str(published.get('end_date') or published.get('date') or '')[:10]
                    == str(event_row.get('end_date') or event_row.get('date') or '')[:10]
                and _structure_titles_match(title, published.get('title'))):
            return source_url
    return ''


def calendar_was_fetched(cal):
    """True when this account saved a page it fetched.

    A borrowed preset address is not a fetch. The calendar's own feed
    or source link is.
    """
    if not isinstance(cal, dict):
        return False
    for key in ('feed_url', 'source_url'):
        url = str(cal.get(key) or '').strip().lower()
        if url.startswith(('http://', 'https://', 'webcal://')):
            return True
    return False


def _date_title_pair(date, title):
    when = (date or '')[:10]
    text = re.sub(r'\s+', ' ', (title or '').strip().lower())
    if not when or not text:
        return None
    return (when, text)


def _pairs_for_dates(dates):
    pairs = set()
    for row in dates or ():
        if not isinstance(row, dict):
            continue
        pair = _date_title_pair(row.get('date'), row.get('title'))
        if pair:
            pairs.add(pair)
    return pairs


def shared_date_sets():
    """Screenshot pairs, public-preset pairs, and the accounts that sent screenshots."""
    shot = set()
    shared = set()
    keepers = set()
    for preset in PRESETS.values():
        pairs = _pairs_for_dates(preset.get('dates'))
        if _screenshot_preset(preset):
            shot |= pairs
            for fam in preset.get('families') or ():
                text = (fam or '').strip().lower()
                if text:
                    keepers.add(text)
        else:
            shared |= pairs
    return shot, shared, keepers


def _preset_key_for(preset):
    return (school_key(preset.get('school_key') or '')
            or school_key(preset.get('school_name') or ''))


_OWN_ORIGINS = frozenset({
    'fetched', 'upload', 'user_upload', 'manual', 'added',
})


def _as_own_fetch(value):
    """True only for the per-day mark a fetch writes on that row."""
    if value is True:
        return True
    if isinstance(value, (int, float)) and int(value) == 1:
        return True
    return str(value or '').strip().lower() in ('1', 'true', 'yes')


def _kept_origin(origin, raw_uid='', calendar_source='', own_fetch=False):
    """True when this row itself records a day this account fetched or added.

    A web address on the calendar is not that record. Neither is a
    later change to the calendar's source. Only this row's own mark,
    a feed id the fetch wrote on this row, or the per-day fetch record
    confirms it.
    """
    del calendar_source
    if _as_own_fetch(own_fetch):
        return True
    text = (origin or '').strip().lower()
    if text in _OWN_ORIGINS:
        return True
    if not text and (raw_uid or '').strip():
        return True
    return False


def _origin_for_save(source, feed_url, source_url):
    """How this save should mark the days it writes.

    A missing address is not proof the day was copied. A family who
    types the day in passes source manual, and that mark stays.
    """
    if calendar_was_fetched({'feed_url': feed_url, 'source_url': source_url}):
        return 'fetched'
    kind = (source or '').strip().lower()
    if kind in ('upload', 'user_upload'):
        return 'upload'
    if kind in ('manual', 'added'):
        return 'manual'
    return 'copied'


def _shared_fingerprint_hit(date, title, email, school_key_value=''):
    """True when this date and title are on a shared list for this school.

    The account that sent a screenshot is not a hit. A different
    school's same holiday is not a hit.
    """
    pair = _date_title_pair(date, title)
    if not pair:
        return False
    typed = school_key(school_key_value) if school_key_value else ''
    _shot, _shared, keepers = shared_date_sets()
    fam = (email or '').strip().lower()
    for preset in PRESETS.values():
        if pair not in _pairs_for_dates(preset.get('dates')):
            continue
        preset_key = _preset_key_for(preset)
        if typed and preset_key and typed != preset_key:
            continue
        if not typed and not _screenshot_preset(preset):
            continue
        if _screenshot_preset(preset) and fam in keepers:
            continue
        return True
    return False


def copied_shared_date(date, title, email, fetched=False, school_key_value='',
                       origin='', raw_uid='', calendar_source='',
                       calendar_fetched=False, copy_count=0,
                       from_published_copy=False, own_fetch=False):
    """A shared-list day this account has not confirmed.

    Used to hold the day out of a letter. The parent who sent the
    screenshot keeps those days. A day this account fetched, uploaded,
    or added is confirmed, including a title that matches. A web
    address on the calendar does not confirm a day. The per-day fetch
    record does, even when the origin mark was cleared later. An
    unclear older row stays in storage. A matching title on a
    different school stays.
    """
    del fetched, calendar_fetched, copy_count
    if _kept_origin(origin, raw_uid, calendar_source, own_fetch=own_fetch):
        return False
    if not _shared_fingerprint_hit(date, title, email, school_key_value):
        return False
    return True


def _stored_copy_to_delete(origin, date, title, email, school_key_value='',
                           raw_uid='', calendar_source='',
                           from_published_copy=False, own_fetch=False):
    """Only a day marked as a copy is removed from storage.

    An unclear older row stays, so a real closure is never deleted
    just because nothing recorded where it came from.
    """
    if not copied_shared_date(
            date, title, email, False, school_key_value,
            origin=origin, raw_uid=raw_uid, calendar_source=calendar_source,
            from_published_copy=from_published_copy, own_fetch=own_fetch):
        return False
    if from_published_copy:
        return True
    return (origin or '').strip().lower() == 'copied'


def _viewer_email(db, user_id):
    try:
        return ((db.get_user(user_id) or {}).get('email') or '').strip().lower()
    except Exception:
        return ''


def _window_copy_counts(rows, email):
    """Untagged shared-list matches in this letter window, per calendar."""
    grouped = {}
    for row in rows or []:
        grouped.setdefault(row.get('calendar_id'), []).append(row)
    counts = {}
    for cid, group in grouped.items():
        sample = group[0]
        counts[cid] = _untagged_copy_count(
            group, email, sample.get('school_key') or '',
            sample.get('calendar_source') or '')
    return counts


def _row_was_copied(row, email, copy_counts):
    cid = row.get('calendar_id')
    return copied_shared_date(
        row.get('date'), row.get('title'), email, False,
        row.get('school_key') or '',
        origin=row.get('event_origin') or '',
        raw_uid=row.get('raw_uid') or '',
        calendar_source=row.get('calendar_source') or '',
        calendar_fetched=bool(row.get('calendar_fetched')),
        copy_count=(copy_counts or {}).get(cid, 0),
        own_fetch=row.get('own_fetch'))


def _saved_briefing_copy(ev):
    """A letter row saved from the school calendar, not from an email."""
    if not isinstance(ev, dict):
        return False
    if str(ev.get('gmail_id') or '').strip():
        return False
    if str(ev.get('source_email_id') or '').strip():
        return False
    return (str(ev.get('source_subject') or '').strip().lower()
            == 'published school calendar')


def _drop_saved_briefing_copy(events, date, title):
    """Take one unconfirmed day's saved briefing copy off the letter."""
    pair = _date_title_pair(date, title)
    if not pair:
        return list(events or [])
    kept = []
    for ev in events or []:
        if not isinstance(ev, dict):
            kept.append(ev)
            continue
        if (_date_title_pair(ev.get('date'), ev.get('title')) == pair
                and _saved_briefing_copy(ev)):
            continue
        kept.append(ev)
    return kept


def _untagged_copy_count(rows, email, school_key_value, source):
    """How many days on this calendar match a shared list and are unmarked."""
    total = 0
    for row in rows or []:
        if _kept_origin(
                row.get('event_origin') or '', row.get('raw_uid') or '', source,
                own_fetch=row.get('own_fetch')):
            continue
        if (row.get('event_origin') or '').strip().lower() == 'copied':
            continue
        if _shared_fingerprint_hit(
                row.get('date'), row.get('title'), email, school_key_value):
            total += 1
    return total


def _strip_shared_copies(db, cal, email):
    """Delete copied shared days before a real fetch can make them look official."""
    if not cal or not cal.get('id'):
        return 0
    try:
        rows = db.get_school_calendar_events(cal['id']) or []
    except Exception:
        return 0
    keep = []
    dropped = 0
    source = cal.get('source') or ''
    for row in rows:
        if _stored_copy_to_delete(
                row.get('event_origin') or '',
                row.get('date'), row.get('title'), email,
                cal.get('school_key') or '',
                raw_uid=row.get('raw_uid') or '',
                calendar_source=source,
                own_fetch=row.get('own_fetch')):
            dropped += 1
            continue
        keep.append(row)
    if not dropped:
        return 0
    db.replace_school_calendar_events(cal['id'], keep, merge=False)
    return dropped


def _needs_own_fetch(db, cal, email):
    """A copied shared day must not count as this account's calendar.

    A web address on the calendar does not. Only days this account
    fetched or added do.
    """
    if not cal or not cal.get('id'):
        return False
    try:
        rows = db.get_school_calendar_events(cal['id']) or []
    except Exception:
        return False
    source = cal.get('source') or ''
    fetched = calendar_was_fetched(cal)
    copies = _untagged_copy_count(rows, email, cal.get('school_key') or '', source)
    return any(
        copied_shared_date(
            row.get('date'), row.get('title'), email, False,
            cal.get('school_key') or '',
            origin=row.get('event_origin') or '',
            raw_uid=row.get('raw_uid') or '',
            calendar_source=source,
            calendar_fetched=fetched,
            copy_count=copies,
            own_fetch=row.get('own_fetch'))
        for row in rows)


def _purge_decisions(calendars, events, pending):
    """Which stored copies and saved briefing rows to delete.

    A day this account fetched or uploaded stays. An unclear older
    day stays in storage too, and it does not count as proof, so its
    saved briefing copy does not stay. A calendar address does not
    keep that copy. A day marked as a copy is removed. The account
    that sent the screenshot keeps those days.
    """
    by_cal = {}
    for cal in calendars or []:
        by_cal[cal.get('id')] = (
            (cal.get('email') or '').strip().lower(),
            cal.get('school_key') or '',
            cal.get('source') or '',
            str(cal.get('user_id') or '').strip(),
            calendar_was_fetched(cal),
        )
    grouped = {}
    for row in events or []:
        grouped.setdefault(row.get('calendar_id'), []).append(row)
    counts = {}
    for cid, rows in grouped.items():
        email, cal_key, source, _uid, _fetched = by_cal.get(
            cid, ('', '', '', '', False))
        counts[cid] = _untagged_copy_count(rows, email, cal_key, source)
    drop_events = []
    kept_pairs = set()
    for row in events or []:
        email, cal_key, source, uid, _fetched = by_cal.get(
            row.get('calendar_id'), ('', '', '', '', False))
        pair = _date_title_pair(row.get('date'), row.get('title'))
        origin = row.get('event_origin') or ''
        if _stored_copy_to_delete(
                origin, row.get('date'), row.get('title'), email, cal_key,
                raw_uid=row.get('raw_uid') or '', calendar_source=source):
            drop_events.append(row.get('id'))
            continue
        if copied_shared_date(
                row.get('date'), row.get('title'), email, False, cal_key,
                origin=origin, raw_uid=row.get('raw_uid') or '',
                calendar_source=source, calendar_fetched=_fetched,
                own_fetch=row.get('own_fetch')):
            # Still stored, and still off the letter. It does not keep
            # the saved briefing copy. A calendar address is not proof
            # of this day.
            continue
        if uid and pair:
            kept_pairs.add((uid, pair))
    drop_pending = []
    for row in pending or []:
        subject = (row.get('source_subject') or '').strip().lower()
        if subject != 'published school calendar':
            continue
        pair = _date_title_pair(row.get('start_time'), row.get('title'))
        if not pair:
            continue
        uid = str(row.get('user_id') or '').strip()
        if (uid, pair) in kept_pairs:
            continue
        email = (row.get('email') or '').strip().lower()
        key = (row.get('school_calendar_key') or '').strip()
        if copied_shared_date(
                row.get('start_time'), row.get('title'), email, False, key,
                from_published_copy=True):
            drop_pending.append(row.get('event_id'))
    return drop_events, drop_pending


def _sqlite_columns(conn, table):
    import database
    return database.sqlite_column_names(conn, table)


# A day already marked fetched keeps that mark on the day itself.
# A blank older day is not filled in from the calendar's address or
# its fetch time. Those do not say where that one day came from.
OWN_FETCH_FROM_ORIGIN_SQL = """
UPDATE school_calendar_events
   SET own_fetch = 1
 WHERE LOWER(TRIM(COALESCE(event_origin, ''))) = 'fetched'
   AND (own_fetch IS NULL OR own_fetch = 0)
"""


def recover_historical_own_fetches(conn):
    """Fill the per-day record only where that day is already marked fetched.

    A calendar address and a fetch time are not proof of each older day.
    A blank day stays blank, so a copied screenshot or a former shared
    day stays off the letter until this account fetches or adds that day.
    """
    conn.execute(OWN_FETCH_FROM_ORIGIN_SQL)


def purge_copied_shared_dates_sqlite(conn):
    """Remove copied shared days already stored on the wrong accounts."""
    cur = conn.cursor()
    cal_cols = _sqlite_columns(conn, 'school_calendars')
    source_sql = 'c.source' if 'source' in cal_cols else "''"
    calendars = [dict(zip(
        ('id', 'user_id', 'feed_url', 'source_url', 'school_key', 'email',
         'source'), row))
        for row in cur.execute(
            """SELECT c.id, c.user_id, c.feed_url, c.source_url, c.school_key,
                      u.email, %s
                 FROM school_calendars c
                 LEFT JOIN users u ON u.id = c.user_id""" % source_sql).fetchall()]
    ev_cols = _sqlite_columns(conn, 'school_calendar_events')
    origin_sql = 'event_origin' if 'event_origin' in ev_cols else "''"
    uid_sql = 'raw_uid' if 'raw_uid' in ev_cols else "''"
    own_sql = 'own_fetch' if 'own_fetch' in ev_cols else '0'
    events = [dict(zip(
        ('id', 'calendar_id', 'date', 'title', 'event_origin', 'raw_uid',
         'own_fetch'), row))
        for row in cur.execute(
            "SELECT id, calendar_id, date, title, %s, %s, %s "
            "FROM school_calendar_events" % (origin_sql, uid_sql, own_sql)
        ).fetchall()]
    pending = [dict(zip(
        ('event_id', 'user_id', 'title', 'start_time', 'source_subject',
         'school_calendar_key', 'email'), row))
        for row in cur.execute(
            """SELECT p.event_id, p.user_id, p.title, p.start_time,
                      p.source_subject, p.school_calendar_key, u.email
                 FROM pending_events p
                 LEFT JOIN users u ON u.id = p.user_id""").fetchall()]
    drop_events, drop_pending = _purge_decisions(calendars, events, pending)
    for event_id in drop_events:
        if event_id is None:
            continue
        cur.execute(
            "DELETE FROM school_calendar_events WHERE id = ?", (event_id,))
    for event_id in drop_pending:
        if not event_id:
            continue
        cur.execute(
            "DELETE FROM pending_events WHERE event_id = ?", (event_id,))
    if drop_events or drop_pending:
        print('[school-calendar] removed %s copied school day(s) '
              'and %s saved briefing cop%s' % (
                  len(drop_events), len(drop_pending),
                  'y' if len(drop_pending) == 1 else 'ies'))
    return {'events': len(drop_events), 'pending': len(drop_pending)}


def _postgres_columns(bind, table):
    from sqlalchemy import text
    rows = bind.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = :name"), {'name': table}).fetchall()
    return {row[0] for row in rows}


def purge_copied_shared_dates_postgres(bind):
    """Same cleanup on Postgres. Does not copy a day onto another account."""
    from sqlalchemy import text

    def _all(sql):
        return [dict(row) for row in bind.execute(text(sql)).mappings().all()]

    cal_cols = _postgres_columns(bind, 'school_calendars')
    source_sql = 'c.source' if 'source' in cal_cols else "''"
    calendars = _all(
        """SELECT c.id, c.user_id, c.feed_url, c.source_url, c.school_key,
                  u.email, %s AS source
             FROM school_calendars c
             LEFT JOIN users u ON u.id = c.user_id""" % source_sql)
    ev_cols = _postgres_columns(bind, 'school_calendar_events')
    origin_sql = 'event_origin' if 'event_origin' in ev_cols else "''"
    uid_sql = 'raw_uid' if 'raw_uid' in ev_cols else "''"
    own_sql = 'own_fetch' if 'own_fetch' in ev_cols else '0'
    events = _all(
        "SELECT id, calendar_id, date, title, %s AS event_origin, "
        "%s AS raw_uid, %s AS own_fetch FROM school_calendar_events"
        % (origin_sql, uid_sql, own_sql))
    pending = _all(
        """SELECT p.event_id, p.user_id, p.title, p.start_time,
                  p.source_subject, p.school_calendar_key, u.email
             FROM pending_events p
             LEFT JOIN users u ON u.id = p.user_id""")
    drop_events, drop_pending = _purge_decisions(calendars, events, pending)
    for event_id in drop_events:
        if event_id is None:
            continue
        bind.execute(text(
            "DELETE FROM school_calendar_events WHERE id = :id"),
            {'id': event_id})
    for event_id in drop_pending:
        if not event_id:
            continue
        bind.execute(text(
            "DELETE FROM pending_events WHERE event_id = :id"),
            {'id': event_id})
    if drop_events or drop_pending:
        print('[school-calendar] removed %s copied school day(s) '
              'and %s saved briefing cop%s' % (
                  len(drop_events), len(drop_pending),
                  'y' if len(drop_pending) == 1 else 'ies'))
    return {'events': len(drop_events), 'pending': len(drop_pending)}


def _row_allowed(cal, typed_name, user_ctx):
    """A stored row seeded from a generic preset needs preset_applies.

    A screenshot preset's dates are not copied onto anyone else. A row
    already stored on this account is this account's copy, including a
    public calendar that account fetched for itself.
    """
    preset = preset_for_calendar_row(cal)
    if preset is None:
        return True
    if _screenshot_preset(preset):
        return True
    return preset_applies(_with_typed(user_ctx, typed_name), preset)


# Generic K-12 tails, longest first. Stripped only when fold=True.
# Distinguishing suffixes (children's center, preschool, nursery,
# montessori, academy, university, college, day school, prep) stay.
_K12_TAILS = (
    'elementary school',
    'middle school',
    'junior high',
    'high school',
    'public school',
    'charter school',
    'magnet school',
    'elementary',
)
_PROTECTED_TAILS = (
    "children's center",
    'childrens center',
    'children center',
    'preschool',
    'nursery',
    'montessori',
    'academy',
    'university',
    'college',
    'day school',
    'prep',
)


def _legacy_school_key(canon):
    """Today's slug: alias output → hyphen. No unslug, no tail fold."""
    return re.sub(r'[^a-z0-9]+', '-', (canon or '').lower()).strip('-')


def _unslug_words(text):
    """walnut-acres-elementary-school → words, so old rows still fold."""
    return re.sub(r'\s+', ' ', (text or '').replace('-', ' ')).strip()


def _fold_possessives(text):
    """children's → childrens; glue a leftover lone s (paul-s → pauls)."""
    t = re.sub(r"([a-z0-9])['\u2019]s\b", r'\1s', text or '')
    return re.sub(r'\b([a-z0-9]+) s\b', r'\1s', t)


def _strip_trailing_parens(text):
    """Atlanta International School (AIS) → Atlanta International School."""
    return re.sub(r'\s*\([^)]*\)\s*$', '', text or '').strip()


def _tokens_end_with(tokens, phrase):
    parts = (phrase or '').split()
    if not parts or len(tokens) < len(parts):
        return False
    return tokens[-len(parts):] == parts


def _fold_k12_tails(text):
    """Strip generic K-12 tails; keep distinguishing suffixes."""
    t = re.sub(r'\s+', ' ', (text or '').strip().lower())
    if not t:
        return t
    tokens = t.split()
    protected = []
    for phrase in sorted(_PROTECTED_TAILS, key=len, reverse=True):
        if _tokens_end_with(tokens, phrase):
            n = len(phrase.split())
            protected = tokens[-n:]
            tokens = tokens[:-n]
            break
    changed = True
    while changed and tokens:
        changed = False
        for tail in _K12_TAILS:
            parts = tail.split()
            if not _tokens_end_with(tokens, tail):
                continue
            leftover = tokens[:-len(parts)]
            if leftover:
                tokens = leftover
                changed = True
                break
        if changed:
            continue
        if (tokens and tokens[-1] == 'school'
                and len(tokens) >= 3):
            tokens = tokens[:-1]
            changed = True
    tokens = tokens + protected
    t = ' '.join(tokens).strip()
    while t.startswith('the '):
        t = t[4:].strip()
    return t


def _fold_phrase(canon):
    """Unslug + possessives + parens + K-12 tails + leading the."""
    t = _unslug_words((canon or '').lower())
    t = _fold_possessives(t)
    t = _strip_trailing_parens(t)
    t = _fold_k12_tails(t)
    return t


def school_key(raw, fold=True):
    """A label for a school name or domain. Never a lookup across accounts.

    fold=True (default): alias lookup, then strip generic K-12 tails so
    two spellings of the same school match inside ONE account.
    fold=False: today's slug — byte-identical on typed names
    (ECFS → ethical-culture-fieldston-school). No unslug, no tail fold.
    """
    s = (raw or '').strip()
    if not s:
        return ''
    low = re.sub(r'\s+', ' ', s.lower())
    if low.startswith('www.'):
        low = low[4:]
    domain_map = {
        'ecfs.org': 'ethical culture fieldston school',
        'ecfs': 'ethical culture fieldston school',
    }
    if low in domain_map:
        low = domain_map[low]
    try:
        from school_aliases import normalize_school_name
        canon = normalize_school_name(low) or low
    except Exception:
        canon = low
    if not fold:
        return _legacy_school_key(canon)
    folded = _fold_phrase(canon)
    return _legacy_school_key(folded or canon)


def roster_calendar_keys(raw, stored_calendars=None):
    """Canonical + legacy + stored keys/names that fold to the same school."""
    canonical = school_key(raw, fold=True)
    legacy = school_key(raw, fold=False)
    out = []
    seen = set()

    def _add(k):
        k = (k or '').strip()
        if k and k not in seen:
            seen.add(k)
            out.append(k)

    _add(canonical)
    _add(legacy)
    if not canonical:
        return out
    for cal in stored_calendars or []:
        if not isinstance(cal, dict):
            continue
        stored_key = (cal.get('school_key') or '').strip()
        stored_name = (cal.get('school_name') or '').strip()
        folded_stored = school_key(stored_key, fold=True) if stored_key else ''
        folded_name = school_key(stored_name, fold=True) if stored_name else ''
        if folded_stored == canonical or folded_name == canonical:
            _add(stored_key)
            if stored_name:
                _add(school_key(stored_name, fold=False))
                _add(folded_name)
    return out


def _account_id(user_ctx):
    """The one account a calendar read is for.

    A missing context, or the old seeder escape, is not an account.
    Those callers get no row rather than a row another family saved.
    """
    if not isinstance(user_ctx, dict) or user_ctx.get('_any_family'):
        return ''
    return str(user_ctx.get('user_id') or '').strip()


def _call_for_account(method, *args):
    """Call a database method with the account id as the last argument.

    A test double that still takes only the older arguments is used as
    a stand-in, and a row that names a different account is dropped.
    """
    account_id = str(args[-1] or '').strip() if args else ''

    def _keep(row):
        if not isinstance(row, dict):
            return True
        owner = str(row.get('user_id') or '').strip()
        return not owner or owner == account_id

    try:
        result = method(*args)
    except TypeError:
        try:
            result = method(*args[:-1])
        except Exception:
            return None
    except Exception:
        return None
    if isinstance(result, list):
        return [row for row in result if _keep(row)]
    if isinstance(result, dict) and not _keep(result):
        return None
    return result


def _preset_name_is_exact(school, preset):
    """True when the typed name is this school, not a folded lookalike."""
    typed = school_key(school, fold=False)
    if not typed or not isinstance(preset, dict):
        return False
    exact = {
        school_key(preset.get('school_name') or '', fold=False),
        school_key(preset.get('school_key') or '', fold=False),
    }
    exact.discard('')
    return typed in exact


def _official_preset_urls(school, sender_domains, timezone, email):
    """The public page for a preset this account may use. No dates.

    A folded lookalike ("Ethical Culture Fieldston Elementary") is not
    enough. The parent typed this school, or this inbox has mail from
    that school's own site.
    """
    ctx = {
        'sender_domains': set(sender_domains or ()),
        'timezone': timezone or '',
        'email': (email or '').strip().lower(),
    }
    preset = preset_for_school(school, user_ctx=ctx)
    if not preset or _screenshot_preset(preset):
        return []
    url = valid_published_source_url(preset.get('source_url'))
    if not url:
        return []
    if _preset_name_is_exact(school, preset):
        return [url]
    from public_calendar_sources import inbox_has_site
    hosts = list(preset.get('domains') or ())
    host = (urlparse(url).hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    if host:
        hosts.append(host)
    if any(inbox_has_site(sender_domains, item) for item in hosts):
        return [url]
    return []


def public_calendar_source(school_name, school_key='', sender_domains=()):
    """Official public calendar URL for this school, or None.

    The dict is only {'url', 'parser'}. No events, no account, no
    school name. A folded key is not enough. The parent typed this
    school's name, or this account has mail from that school's site.
    """
    from public_calendar_sources import lookup
    return lookup(school_name, school_key, sender_domains=sender_domains)


def find_calendar(db, name, stored=None, user_ctx=None):
    """Resolve a roster string to this account's calendar row.

    Exact canonical, then exact legacy, then walk this account's stored
    rows by folded match. Prefer the row whose key is already canonical
    so edgemont-elementary-school still hits a family who typed Edgemont.

    A row seeded from a GENERIC preset (Eisenhower, Waverly Park) is
    returned only when preset_applies(user_ctx, preset) — the same rule
    preset_for_school uses. No account → no row, ever.
    """
    account_id = _account_id(user_ctx)
    canonical = school_key(name, fold=True)
    legacy = school_key(name, fold=False)
    if not account_id or (not canonical and not legacy):
        return None

    fallback = []

    def _by_key(k):
        """An ACTIVE row wins outright; an inactive one (a lookup that
        found nothing, a page parked for a human) is remembered so a
        district's active year can still stand in for the school."""
        if not k:
            return None
        row = _call_for_account(db.get_school_calendar_by_key, k, account_id)
        if row and not _row_allowed(row, name, user_ctx):
            return None
        if row and (row.get('status') or '') != 'active':
            fallback.append(row)
            return None
        return row

    hit = _by_key(canonical)
    if hit:
        return hit
    if legacy != canonical:
        hit = _by_key(legacy)
        if hit:
            return hit
    # A typed FULL name of a generic preset school ("Eisenhower
    # Elementary Hopkins") keys onto that preset's row, still gated.
    for preset in PRESETS.values():
        if not preset_is_generic(preset):
            continue
        fk = _full_name_key(name, preset)
        if fk and fk == _preset_key(preset):
            hit = _by_key(fk)
            if hit:
                return hit
    # A school in a DISTRICT whose year is on file: the district row
    # stands in, with the same proof preset_for_school demands.
    for preset in PRESETS.values():
        if _district_hit(name, preset, user_ctx):
            hit = _by_key(_preset_key(preset))
            if hit:
                return hit
    if fallback:
        return fallback[0]
    if stored is None:
        stored = _call_for_account(db.list_school_calendars, account_id) or []
    matches = []
    for cal in stored or []:
        if not isinstance(cal, dict):
            continue
        stored_key = cal.get('school_key') or ''
        stored_name = cal.get('school_name') or ''
        if not canonical:
            continue
        if (school_key(stored_key, fold=True) == canonical
                or school_key(stored_name, fold=True) == canonical):
            owner = str(cal.get('user_id') or '').strip()
            if owner and owner != account_id:
                continue
            if not _row_allowed(cal, name, user_ctx):
                continue
            matches.append(cal)
    if not matches:
        return None
    for cal in matches:
        if (cal.get('school_key') or '') == canonical:
            return cal
    return matches[0]


def calendars_for_user(db, user_id):
    """One calendar per child school, unique by calendar id."""
    try:
        children = db.get_user_children(user_id) or []
    except Exception:
        children = []
    try:
        stored = _call_for_account(db.list_school_calendars, user_id) or []
    except Exception:
        stored = []
    out = []
    seen_ids = set()
    ctx = user_context(db, user_id)
    for child in children:
        raw = ((child or {}).get('school') or '').strip()
        if not raw:
            continue
        cal = find_calendar(db, raw, stored=stored, user_ctx=ctx)
        if not cal:
            continue
        cid = cal.get('id')
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        out.append(cal)
    return out


def _calendar_for_write(db, name, canonical_key, user_id=None):
    """Find this account's row to write. Rekey an old slug when free."""
    user_id = str(user_id or '').strip()
    ctx = {'user_id': user_id} if user_id else None
    found = find_calendar(db, name, user_ctx=ctx)
    taken = None
    if canonical_key and user_id:
        taken = _call_for_account(
            db.get_school_calendar_by_key, canonical_key, user_id)
    if not found:
        return taken
    if str(found.get('user_id') or '') not in ('', user_id):
        return taken
    if (found.get('school_key') or '') == canonical_key:
        return found
    if taken and taken.get('id') != found.get('id'):
        return taken
    try:
        ok = db.rekey_school_calendar(found['id'], canonical_key, user_id=user_id)
        if not ok and taken:
            return taken
    except Exception as e:
        print('[school-calendar] rekey skipped: %s' % e)
        return taken or found
    try:
        return db.get_school_calendar(found['id']) or found
    except Exception:
        return found


def decorate_coverage_rows(db, grouped_schools):
    """Per family: covered only when that account has its own dates.

    same_key_as is still a name label for the admin page. It does not
    mean those families share a calendar. calendar_id is set only when
    exactly one family has the school, so the page never points at one
    family's row as if it belonged to everyone.
    """
    today = datetime.now().strftime('%Y-%m-%d')
    end = (datetime.now() + timedelta(days=60)).strftime('%Y-%m-%d')
    kinds = sorted(STRUCTURE_KINDS)
    out = []
    for r in grouped_schools or []:
        school = (r.get('school') if isinstance(r, dict) else '') or ''
        family_count = 0
        if isinstance(r, dict):
            family_count = int(r.get('family_count') or 0)
        key = school_key(school)
        try:
            owners = list(db.user_ids_for_exact_school(school) or []) if school else []
        except Exception:
            owners = []
        ready = []
        for uid in owners:
            cal = find_calendar(db, school, user_ctx=user_context(db, uid))
            count = 0
            if cal and (cal.get('status') or '') == 'active':
                try:
                    count = len(db.get_school_calendar_events(
                        cal['id'], start=today, end=end, kinds=kinds) or [])
                except Exception:
                    count = 0
            if cal and (cal.get('status') or '') == 'active' and count > 0:
                ready.append((cal, count))
        covered = bool(owners) and len(ready) == len(owners)
        event_count = min(count for _, count in ready) if covered else 0
        cal = ready[0][0] if covered and len(owners) == 1 else None
        out.append({
            'school': school,
            'school_key': key,
            'family_count': family_count,
            'calendar_id': cal['id'] if cal else None,
            'status': (cal or {}).get('status'),
            'source': (cal or {}).get('source'),
            'last_fetched_at': (cal or {}).get('last_fetched_at'),
            'last_error': (cal or {}).get('last_error'),
            'event_count_60d': event_count,
            'covered': covered,
            'same_key_as': [],
        })
    by_key = {}
    for item in out:
        by_key.setdefault(item.get('school_key') or '', []).append(
            item.get('school'))
    for item in out:
        k = item.get('school_key') or ''
        item['same_key_as'] = [
            s for s in by_key.get(k, []) if s != item.get('school')]
    return out


# "Holiday" or "break" alone is not a day off when the title is an event
# held that day: "Holiday Marketplace", "LS Holiday Program", "Pop-up
# Holiday Book Shop", "LS Books and Breakfast" (Germantown, Pace and
# Heritage web calendars, 2026-10-20). Those are school days.
_SOFT_OFF_NEEDLES = ('holiday', 'break')
_HELD_EVENT_RE = re.compile(
    r'\b(party|parties|program|programme|concert|assembly|market|'
    r'marketplace|shop|shoppe|store|boutique|bazaar|sale|fair|show|'
    r'performance|sing|sing-along|singalong|celebration|gathering|drive|'
    r'lunch|luncheon|breakfast|brunch|tea|card|cards|craft|crafts|choir|'
    r'chorus|recital|potluck|social|play|pageant|service|mass|liturgy|'
    r'reading|book|books|movie|dance|camp|clinic|workshop|meeting)\b')


def classify(summary):
    t = (summary or '').strip().lower()
    if not t:
        return 'event'
    for kind, needles in _CLASSIFY:
        hits = [n for n in needles if n in t]
        if not hits:
            continue
        if kind == 'no_school' and all(n in _SOFT_OFF_NEEDLES for n in hits):
            soft = [n for n in hits
                    if re.search(r'\b%s\b' % n, t)]
            if not soft or _HELD_EVENT_RE.search(t):
                continue
        return kind
    return 'event'


_URL_RE = re.compile(r'(webcal://[^\s<>"\']+|https?://[^\s<>"\']+)', re.I)


def find_calendar_urls(text):
    """Pull likely calendar URLs from an email body or page.

    Matches webcal / .ics / ical=1 explicitly, plus any http(s) URL
    sitting within 120 characters of 'calendar' or 'subscribe'.
    """
    text = text or ''
    found = []
    seen = set()

    def _add(raw):
        u = _rewrite_webcal((raw or '').rstrip('.,);]\'"'))
        if not u or u in seen:
            return
        seen.add(u)
        found.append(u)

    for m in _URL_RE.finditer(text):
        u = m.group(1)
        if looks_like_ics_url(u) or 'ical' in u.lower():
            _add(u)
    for m in re.finditer(r'(calendar|subscribe)', text, re.I):
        window = text[max(0, m.start() - 120): m.end() + 120]
        for um in _URL_RE.finditer(window):
            _add(um.group(1))
    return found


def find_calendar_page_urls(text):
    """ICS/webcal plus HTML calendar pages, including opaque 'click here'.

    Ramapo-style: the href is a newsletter shell, the inner text is
    'Click here', and 'calendar' sits in the surrounding window.
    """
    text = text or ''
    found = []
    seen = set()

    def _add(raw):
        u = _rewrite_webcal((raw or '').strip().rstrip('.,);]\'"'))
        if not u or u.lower() in seen:
            return
        low = u.lower()
        if low.startswith(('mailto:', 'tel:', 'javascript:')):
            return
        seen.add(low)
        found.append(u)

    for u in find_calendar_urls(text):
        _add(u)
    for href, inner in _PDF_HREF_RE.findall(text):
        inner_txt = re.sub(r'<[^>]+>', ' ', inner or '')
        if _CALENDAR_DOC_HINT.search(href) or _CALENDAR_DOC_HINT.search(inner_txt):
            _add(href)
    for m in _CLICK_HERE_RE.finditer(text):
        window = text[max(0, m.start() - 160): m.end() + 160]
        if not _CALENDAR_DOC_HINT.search(window):
            continue
        for href, _inner in _PDF_HREF_RE.findall(window):
            _add(href)
        for um in _URL_RE.finditer(window):
            _add(um.group(1))
    return found


def looks_like_ics_url(url):
    u = (url or '').lower()
    return any(tok in u for tok in (
        'ical=1', 'outlook-ical', '.ics', 'webcal://', 'calendar_ical',
        '/public/basic.ics',
    ))


def _rewrite_webcal(url):
    u = (url or '').strip()
    if u.lower().startswith('webcal://'):
        return 'https://' + u[9:]
    return u


def _resolve_host(host):
    """All addresses (v4 and v6) for host. Module-level so tests can patch."""
    import net_safety
    return net_safety.resolve_all(host)


def _url_is_fetchable(url, resolve=True):
    """Block SSRF: http(s) only, and every address the host resolves to
    (v4 and v6, including v4-mapped) must be globally routable.

    resolve=False skips the DNS lookup (text and IP-literal checks only);
    used where a URL is merely displayed, never fetched, so a DNS hiccup
    while a letter is built cannot drop a "See calendar" link."""
    import net_safety
    try:
        p = urlparse(url)
        host = (p.hostname or '').lower()
    except Exception:
        return False
    if p.scheme not in ('http', 'https'):
        return False
    if not host or host in ('localhost', '127.0.0.1', '::1', '0.0.0.0'):
        return False
    if host.endswith('.local') or host.endswith('.internal') \
            or host.endswith('.localhost'):
        return False
    try:
        import ipaddress
        ipaddress.ip_address(host)
        return net_safety.ip_is_global(host)
    except ValueError:
        pass
    legacy = net_safety.legacy_ip_literal(host)
    if legacy is not None:
        return net_safety.ip_is_global(legacy)
    if not resolve:
        return True
    try:
        addrs = _resolve_host(host)
    except Exception:
        return False
    if not addrs:
        return False
    return all(net_safety.ip_is_global(a) for a in addrs)


def parse_ics(text):
    """Minimal VEVENT walker. Skip RRULE in v1. No new dependency.

    Reuses ics_parser unfold/property helpers so folding and DATE vs
    datetime match the rest of the product.
    """
    from ics_parser import (
        _unfold_lines, _parse_property_line, _unescape, _parse_ics_value,
    )
    raw = text or ''
    if 'BEGIN:VCALENDAR' not in raw.upper():
        return []
    events = []
    current = None
    skip_until = None
    for line in _unfold_lines(raw):
        line = line.strip()
        if not line:
            continue
        if skip_until:
            if line == skip_until:
                skip_until = None
            continue
        if line.startswith('BEGIN:') and line not in ('BEGIN:VCALENDAR', 'BEGIN:VEVENT'):
            skip_until = 'END:' + line[6:]
            continue
        if line == 'BEGIN:VEVENT':
            current = {}
            continue
        if line == 'END:VEVENT':
            if current is not None:
                events.append(current)
                current = None
            continue
        if current is None:
            continue
        parsed = _parse_property_line(line)
        if not parsed:
            continue
        name, params, value = parsed
        if name == 'SUMMARY':
            current['summary'] = _unescape(value)
        elif name == 'UID':
            current['uid'] = value.strip()
        elif name == 'RRULE':
            current['rrule'] = value
        elif name == 'DTSTART':
            current['dtstart_raw'] = value
            current['dtstart_params'] = params
        elif name == 'DTEND':
            current['dtend_raw'] = value
            current['dtend_params'] = params

    out = []
    for ev in events:
        if ev.get('rrule'):
            continue
        start = _parse_ics_value(ev.get('dtstart_raw') or '', ev.get('dtstart_params') or {})
        if start is None:
            continue
        start_dt, all_day, _is_utc, _tzid = start
        date = start_dt.strftime('%Y-%m-%d')
        end_date = None
        end = _parse_ics_value(ev.get('dtend_raw') or '', ev.get('dtend_params') or {})
        if end is not None:
            end_dt, end_all, _e_utc, _e_tz = end
            if end_all or all_day:
                last = end_dt - timedelta(days=1)
                last_s = last.strftime('%Y-%m-%d')
                if last_s > date:
                    end_date = last_s
            else:
                last_s = end_dt.strftime('%Y-%m-%d')
                if last_s > date:
                    end_date = last_s
        title = (ev.get('summary') or '').strip() or '(untitled)'
        out.append({
            'date': date,
            'end_date': end_date,
            'title': title,
            'kind': classify(title),
            'raw_uid': (ev.get('uid') or '')[:200],
        })
    return out


class FetchResult:
    __slots__ = ('ok', 'events', 'status', 'error', 'content_type', 'body')

    def __init__(self, ok, events=None, status='active', error='',
                 content_type='', body=''):
        self.ok = ok
        self.events = events or []
        self.status = status
        self.error = error
        self.content_type = content_type
        self.body = body or ''


def fetch_ics(url, http_get=None):
    """GET an ICS URL. HTML / login wall → needs_user, never parsed."""
    url = _rewrite_webcal(url)
    if not _url_is_fetchable(url):
        return FetchResult(False, status='error', error='url_refused')
    getter = http_get or _default_http_get
    try:
        body, content_type, err = getter(url)
    except Exception as e:
        return FetchResult(False, status='error', error='fetch:%s' % type(e).__name__)
    if err:
        return FetchResult(
            False, status='error', error=err, content_type=content_type,
            body=body)
    sample = (body or '')[:2000].lstrip('\ufeff').lstrip()
    if 'BEGIN:VCALENDAR' not in sample.upper() and 'BEGIN:VCALENDAR' not in (body or '').upper():
        looks_html = bool(re.search(r'<html|<!doctype html', sample, re.I))
        return FetchResult(
            False,
            status='needs_user' if looks_html else 'error',
            error='html_login_wall' if looks_html else 'not_ics',
            content_type=content_type,
            body=body,
        )
    events = parse_ics(body)
    return FetchResult(
        True, events=events, status='active', content_type=content_type,
        body=body)


FETCH_MAX_REDIRECTS = 5
FETCH_TOTAL_SECONDS = 30.0


def _default_http_get(url, timeout=FETCH_TIMEOUT_SEC):
    """GET with SSRF checks on every hop: redirects are followed by hand
    (max 5), each target re-checked, one wall-clock budget across hops
    and body chunks."""
    import requests
    until = time.monotonic() + FETCH_TOTAL_SECONDS
    current = url
    # One session per fetch so a cookie set before a redirect rides along
    # (allow_redirects=True used to do this for us).
    http = requests.Session()
    for _hop in range(FETCH_MAX_REDIRECTS + 1):
        if not _url_is_fetchable(current):
            return '', '', 'url_refused'
        left = until - time.monotonic()
        if left <= 0:
            return '', '', 'fetch_deadline'
        resp = http.get(
            current,
            timeout=min(timeout, left),
            headers={'User-Agent': 'DailyNest/1.0 (+https://dailynest.io)'},
            allow_redirects=False,
            stream=True,
        )
        try:
            ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip()
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get('Location')
                if not loc:
                    return '', ctype, 'redirect_no_location'
                current = urljoin(current, loc)
                continue
            if resp.status_code >= 400:
                return '', ctype, 'http_%s' % resp.status_code
            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=65536):
                if time.monotonic() > until:
                    return '', ctype, 'fetch_deadline'
                if not chunk:
                    continue
                total += len(chunk)
                if total > FETCH_MAX_BYTES:
                    return '', ctype, 'too_large'
                chunks.append(chunk)
            body = b''.join(chunks).decode('utf-8', 'replace')
            return body, ctype, ''
        finally:
            try:
                resp.close()
            except Exception:
                pass
    return '', '', 'too_many_redirects'


def site_probe_urls(domain):
    d = (domain or '').strip().lower()
    if d.startswith('www.'):
        d = d[4:]
    if not d or '.' not in d:
        return []
    hosts = [d, 'www.' + d]
    paths = [
        '/?ical=1',
        '/events/?ical=1',
        '/calendar/?ical=1',
        '/calendar/ical',
        '/calendar_ical.ics',
        '/calendar.ics',
        '/ical.ics',
    ]
    urls = []
    for known in SCHOOL_ICS_URLS.get(d, ()):
        urls.append(known)
    for host in hosts:
        for path in paths:
            urls.append('https://%s%s' % (host, path))
    out, seen = [], set()
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def probe_domain(domain, http_get=None):
    """First URL that parses as ICS wins. Empty list if none."""
    for url in site_probe_urls(domain):
        result = fetch_ics(url, http_get=http_get)
        if result.ok:
            return url, result
    return None, None


def _iso_today(as_of=None):
    if as_of:
        return str(as_of)[:10]
    return datetime.now().strftime('%Y-%m-%d')


def _add_days(iso, days):
    d = datetime.strptime(iso[:10], '%Y-%m-%d').date()
    return (d + timedelta(days=int(days))).strftime('%Y-%m-%d')


def remember_lines(db, user_id, today_iso, school_label=None):
    """Lines for the Remember block. Structure kinds only, next 60 days."""
    start = today_iso[:10]
    end = _add_days(start, REMEMBER_HORIZON_DAYS)
    try:
        rows = db.get_school_calendar_events_for_user(
            user_id, start=start, end=end, kinds=sorted(STRUCTURE_KINDS)) or []
    except Exception as e:
        print('[school-calendar] remember read failed (non-fatal): %s' % e)
        return []
    if not rows:
        return []
    email = _viewer_email(db, user_id)
    lines = [
        'SCHOOL CALENDAR (published by the school — authoritative for',
        'closures and school-day structure):',
    ]
    copy_counts = _window_copy_counts(rows, email)
    for row in rows:
        if _row_was_copied(row, email, copy_counts):
            continue
        date = (row.get('date') or '')[:10]
        end_d = (row.get('end_date') or '')[:10]
        title = (row.get('title') or '').strip()
        kind = (row.get('kind') or 'event')
        school = (row.get('school_name') or school_label or '').strip()
        if end_d and end_d != date:
            when = '%s–%s' % (date, end_d)
        else:
            when = date
        label = title
        if school and school.lower() not in title.lower():
            label = '%s (%s)' % (title, school)
        lines.append('- %s: %s [%s]' % (when, label, kind))
    if len(lines) <= 2:
        return []
    lines.append(
        'Every no-school / half day / PD day / conference in the next '
        '%s days belongs in Coming Up. One entering that window for the '
        'first time (absent from yesterday\'s briefing) is called out as '
        'new. Never re-date these entries.' % NOTICE_HORIZON_DAYS
    )
    return lines


def refresh_for_user(db, user_id, http_get=None, as_of=None,
                     budget_seconds=60.0):
    """Fetch stale active feeds for this user's schools. Non-fatal.

    Records added/removed/moved rows against the prior stored set
    BEFORE replacing, so Gap D has history to diff. An empty feed
    does not wipe stored dates. Explicit structured web calendars use the
    same source-fact path as their initial discovery and never invoke a model.
    """
    try:
        cals = db.list_school_calendars_for_user(user_id) or []
    except Exception as e:
        print('[school-calendar] list for user failed (non-fatal): %s' % e)
        return {'refreshed': 0, 'skipped': 0, 'errors': 1}
    refreshed = skipped = errors = 0
    clock = datetime.utcnow()
    if as_of:
        try:
            clock = datetime.strptime(str(as_of)[:10], '%Y-%m-%d')
        except ValueError:
            pass
    cutoff = clock - timedelta(days=REFRESH_AFTER_DAYS)
    budget_until = time.monotonic() + float(budget_seconds)
    for cal in cals:
        if time.monotonic() > budget_until:
            # One slow feed must not stall the letter; stored data stays.
            skipped += 1
            print('[school-calendar] refresh budget spent; keeping stored data')
            continue
        if (cal.get('status') or '') != 'active':
            skipped += 1
            continue
        url = (cal.get('feed_url') or '').strip()
        if not url or not _url_is_fetchable(url):
            skipped += 1
            continue
        last = cal.get('last_fetched_at') or ''
        if last:
            try:
                last_dt = datetime.strptime(str(last)[:19], '%Y-%m-%d %H:%M:%S')
            except ValueError:
                try:
                    last_dt = datetime.fromisoformat(str(last)[:19])
                except Exception:
                    last_dt = None
            if last_dt and last_dt > cutoff:
                skipped += 1
                continue
        result = fetch_ics(url, http_get=http_get)
        events = list(result.events or []) if result.ok else []
        if not events and result.body:
            events, _followed = _structured_calendar_rows(
                url, result.body, http_get, as_of or clock.date().isoformat(),
                {'left': 12})
        if not events:
            errors += 1
            try:
                # A miss also stamps last_fetched_at, so a page URL or a
                # dead feed is tried once per REFRESH_AFTER_DAYS, not on
                # every build.
                db.touch_school_calendar(
                    cal['id'], status=cal.get('status') or 'active',
                    last_error=(result.error or 'unreadable_feed')[:200],
                    fetched=True)
            except Exception as e:
                print('[school-calendar] touch failed (non-fatal): %s' % e)
            print('[school-calendar] refresh miss cal=%s err=%s' % (
                cal.get('school_key'), result.error))
            continue
        try:
            _commit_calendar_rows(
                db, cal['id'], events, merge=False,
                detect_removals=True, mark_fetched=True)
            db.touch_school_calendar(
                cal['id'], status='active', last_error='', fetched=True)
            refreshed += 1
            print('[school-calendar] refreshed %s events=%s' % (
                cal.get('school_key'), len(events)))
        except Exception as e:
            errors += 1
            print('[school-calendar] upsert failed (non-fatal): %s' % e)
    return {'refreshed': refreshed, 'skipped': skipped, 'errors': errors}


def apply_dates(db, school_key_raw, school_name, dates, source='web',
                feed_url='', merge=True, user_id=None, source_url='',
                registry_version=None):
    """Upsert one account's calendar and its dated events.

    Records change rows against the prior stored set (added / moved;
    removed only when merge=False) so the digest assurance line can
    report a real delta later. An empty prior set is an initial load
    — no change rows, the first-digest announcement covers it.
    """
    user_id = str(user_id or '').strip()
    if not user_id:
        raise ValueError('a school calendar can only be saved for one account')
    key = school_key(school_key_raw) or school_key(school_name)
    if not key:
        raise ValueError('missing school_key')
    prev = _calendar_for_write(
        db, school_key_raw or school_name, key, user_id=user_id)
    if (calendar_was_fetched({'feed_url': feed_url, 'source_url': source_url})
            and prev and prev.get('id')):
        _strip_shared_copies(db, prev, _viewer_email(db, user_id))
    prev_status = (prev or {}).get('status')
    cal_id = db.upsert_school_calendar(
        school_key=key,
        school_name=school_name or school_key_raw,
        feed_url=feed_url or '',
        source=source if source in VALID_SOURCES else 'web',
        status='active',
        source_url=source_url or '',
        user_id=user_id,
        registry_version=registry_version,
    )
    if prev_status and prev_status != 'active':
        try:
            db.clear_school_calendar_announcements(cal_id)
        except Exception as e:
            print('[school-calendar] announcement reset skipped: %s' % e)
    rows = _normalize_event_rows(dates)
    origin = _origin_for_save(source, feed_url, source_url)
    for row in rows:
        row['event_origin'] = row.get('event_origin') or origin
    _commit_calendar_rows(
        db, cal_id, rows, merge=merge,
        detect_removals=(not merge))
    db.touch_school_calendar(cal_id, status='active', last_error='', fetched=True)
    return db.get_school_calendar_by_key(key, user_id)


def _preset_dates_fully_stored(existing_rows, preset_dates):
    """True when every preset start-date already sits on the calendar.

    A thin year (first day + two conference windows) must not block the
    rest of a published preset. Merge fills the holes; this only skips
    a no-op rewrite.
    """
    have = {(r.get('date') or '')[:10] for r in (existing_rows or [])
            if (r.get('date') or '')[:10]}
    want = {(d.get('date') or '')[:10] for d in (preset_dates or [])
            if isinstance(d, dict) and (d.get('date') or '')[:10]}
    return bool(want) and want.issubset(have)


def _seed_one_preset(db, preset, log_uid='', user_id=None):
    """Copy one published year onto this account. Nothing is shared."""
    user_id = str(user_id or log_uid or '').strip()
    key = (school_key(preset.get('school_key'))
           or school_key(preset.get('school_name')))
    dates = list(preset.get('dates') or [])
    if not user_id or not key or not dates:
        return False
    # A public list of days is not copied. Each account fetches the
    # official page and stores what it read. Only a screenshot stays,
    # and only on the account that sent it.
    if not _screenshot_preset(preset):
        return False
    if _screenshot_preset(preset):
        try:
            email = ((db.get_user(user_id) or {}).get('email') or '').strip().lower()
        except Exception:
            email = ''
        allowed = {(f or '').strip().lower()
                   for f in (preset.get('families') or ())}
        if not email or email not in allowed:
            return False
    try:
        existing = db.get_school_calendar_by_key(key, user_id)
    except Exception:
        existing = None
    if existing and (existing.get('status') or '') == 'active':
        try:
            rows = db.get_school_calendar_events(existing['id']) or []
        except Exception:
            rows = []
        if _preset_dates_fully_stored(rows, dates):
            return False
    apply_dates(
        db, key, preset.get('school_name') or '',
        dates, source='web', merge=True, user_id=user_id)
    extra = (' uid=%s' % log_uid) if log_uid else ''
    print('[school-calendar] seeded preset %s%s' % (key, extra))
    return True


def seed_presets_for_user(db, user_id, children):
    """Store published dates for this family's schools.

    Merges a published year onto a thin calendar (Grace's Avenues first
    day plus two conference windows must still get Labor Day / winter
    break). Does not wipe extra rows the preset does not mention.
    """
    seeded = 0
    seen = set()
    ctx = user_context(db, user_id)
    for child in children or []:
        preset = preset_for_school((child or {}).get('school'), user_ctx=ctx)
        if not preset:
            continue
        key = (school_key(preset.get('school_key'))
               or school_key(preset.get('school_name')))
        if not key or key in seen:
            continue
        seen.add(key)
        try:
            if _seed_one_preset(db, preset, log_uid=user_id, user_id=user_id):
                seeded += 1
        except Exception as e:
            print('[school-calendar] preset seed skipped (non-fatal): %s' % e)
    return seeded


def seed_all_presets(db):
    """Copy published years onto each account that has those schools.

    Safe on boot. An empty user list stores nothing: there is no shared
    preset row for a later family to inherit.
    """
    seeded = 0
    try:
        user_ids = list(db.list_user_ids() or [])
    except Exception as e:
        print('[school-calendar] preset seed skipped (non-fatal): %s' % e)
        return 0
    for user_id in user_ids:
        try:
            children = db.get_user_children(user_id) or []
            seeded += seed_presets_for_user(db, user_id, children) or 0
        except Exception as e:
            print('[school-calendar] preset seed skipped (non-fatal): %s' % e)
    return seeded


def _kid_label(names):
    """One registered kid at this school -> that kid; else Family."""
    names = [n for n in (names or []) if n]
    if len(names) == 1:
        return names[0]
    return 'Family'


def _kids_by_preset_key(children, user_ctx):
    """Preset key -> the registered kids whose typed school resolves to
    it. A district preset never keys on the child's school name, so the
    old `_child_for_school` (key == typed school's key) labelled every
    district day 'Family' even for a one-kid house."""
    out = {}
    for child in children or []:
        preset = preset_for_school((child or {}).get('school'), user_ctx=user_ctx)
        if not preset:
            continue
        key = _preset_key(preset)
        name = ((child or {}).get('name') or '').strip()
        if key and name:
            out.setdefault(key, []).append(name)
    return out


def _child_for_school(children, key):
    names = []
    for child in children or []:
        if school_key((child or {}).get('school')) != school_key(key):
            continue
        name = ((child or {}).get('name') or '').strip()
        if name:
            names.append(name)
    if len(names) == 1:
        return names[0]
    return 'Family'


def _structure_titles_match(existing_title, new_title):
    et = (existing_title or '').strip().lower()
    nt = (new_title or '').strip().lower()
    if not et or not nt:
        return False
    if et in nt or nt in et:
        return True
    stop = {
        'the', 'and', 'for', 'day', 'of', 'school', 'closed', 'ecfs',
        'classes', 'no',
    }
    etoks = set(re.findall(r'[a-z0-9]+', et)) - stop
    ntoks = set(re.findall(r'[a-z0-9]+', nt)) - stop
    if len(etoks & ntoks) >= 2:
        return True
    for needle in _STRUCTURE_DEDUP_NEEDLES:
        if needle in et and needle in nt:
            return True
    return False


_PUBLISHED_CLOSURE_RE = re.compile(
    r'\b(?:no\s+school|school\s+closed|school\s+closure|closed\s+for)\b',
    re.IGNORECASE,
)


def _published_closure_titles_match(existing_title, new_title, school_name=''):
    """Strict title equivalence used only for published-source proof."""
    existing = str(existing_title or '').strip()
    new = str(new_title or '').strip()
    if (not existing or not new
            or not _PUBLISHED_CLOSURE_RE.search(existing)
            or not _PUBLISHED_CLOSURE_RE.search(new)):
        return False

    def identity_tokens(value):
        value = _PUBLISHED_CLOSURE_RE.sub(' ', value.lower())
        known = str(school_name or '').strip().lower()
        if known:
            value = re.sub(r'\b' + re.escape(known) + r'\b', ' ', value)
        return set(re.findall(r'[a-z0-9]+', value)) - {
            'the', 'and', 'for', 'day', 'of', 'school', 'closed', 'closure',
        }

    left = identity_tokens(existing)
    right = identity_tokens(new)
    return bool(left) and left == right


def _is_adult_service_not_school_day(title):
    """Synagogue service / tickets / yizkor — not a published school day."""
    t = title or ''
    if _SCHOOL_DAY_SHAPE_RE.search(t):
        return False
    return bool(_ADULT_SERVICE_SHAPE_RE.search(t))


def _eligible_school_kids(children, title):
    """Use explicit source grade wording; unknown grades keep the information."""
    from grade_utils import _all_grades_in_title, _normalize_grade_token_rescue
    # Bare time ranges (conferences 4-7 pm) are not grade ranges.
    grade_text = re.sub(r'\b\d{1,2}(?::\d{2})?\s*[-–]\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)\b',
                        '', title or '', flags=re.I)
    explicit = re.search(r'\b(?:grades?|graders?|kindergarten|pre[- ]?k|nursery)\b|\bK\s*[-–]\s*\d',
                         grade_text, re.I)
    grades = set(_all_grades_in_title(grade_text)) if explicit else set()
    # The shared extractor returns only pre-K for "Pre-K and Kindergarten".
    if re.search(r'(?<!pre-)(?<!pre )\bkindergarten\b', grade_text, re.I):
        grades.add('kindergarten')
    eligible = []
    for child in children or []:
        raw = child.get('current_grade')
        if raw is None or raw == '':
            raw = child.get('grade')
        grade = _normalize_grade_token_rescue(raw)
        if not grades or not grade or grade in grades:
            eligible.append(child.get('name') or '')
    return [name for name in eligible if name]


_GENERIC_COVER_AUDIENCE = frozenset({'', 'family', 'unknown', 'both'})
_SCHOOL_KEY_STOP = frozenset({
    'school', 'elementary', 'the', 'of', 'at', 'and', 'academy', 'day',
    'middle', 'high', 'junior', 'senior', 'public', 'ps',
})


def _audience_first(audience):
    parts = (audience or '').strip().lower().split()
    if not parts:
        return ''
    return re.sub(r'[^a-z0-9]+', '', parts[0])


def _audience_names(audience):
    """Each kid a label names. The kid-tag rule writes two kids as
    "Jack,Lucie" with no space (and the renderer shows "Jack · Lucie"),
    so a whitespace split read that as ONE unknown kid called
    "jacklucie" and the published closure was added a second time
    (Alix, Resend HTML 2026-09-26: Indigenous Peoples' Day twice)."""
    parts = re.split(r'\s*(?:,|&|\+|/|\u00b7|\band\b)\s*',
                     (audience or '').strip().lower())
    return [first for first in (_audience_first(part) for part in parts)
            if first]


def _audience_covers_eligible(audience, eligible_names):
    """A named kid on this school still covers a school-wide day.

    Saturday 2026-09-12 (Resend HTML): a Jack-labeled Yom Kippur at ECFS
    did not count because Lucie also attends, so the calendar added the
    same closure again. Unknown / Family / blank are the same generic
    bucket the letter already uses. A row naming several kids covers the
    day when any of them attends this school.
    """
    raw = (audience or '').strip()
    if raw.lower() in _GENERIC_COVER_AUDIENCE:
        return True
    wanted = _audience_names(raw)
    if not wanted:
        return True
    eligible = {_audience_first(name) for name in eligible_names or []}
    eligible.discard('')
    return any(name in eligible for name in wanted)


def _calendar_comparison_school_key(calendar_key, school_name=None):
    """Resolve a stored key using only its exact canonical or legacy name."""
    key = school_key(calendar_key)
    if school_name:
        canonical = school_key(school_name)
        legacy = school_key(school_name, fold=False)
        if key == canonical or school_key(calendar_key, fold=False) == legacy:
            # Parenthesized school numbers can disappear during name folding.
            # Keep them in comparisons so PS 267 and PS 268 stay distinct.
            if set(re.findall(r'\d+', legacy)) - set(re.findall(r'\d+', canonical)):
                return legacy
            return canonical
    return key


def _row_names_this_school(ev, calendar_key, published_title=None,
                           eligible_names=None, family_names=None,
                           calendar_name=None):
    """True when this row is about the published calendar's school.

    A dance-studio closure on the same holiday is not the school's day
    (Taryn, Saturday 2026-09-12). Titles may match on the holiday words
    alone; the school has to be this one.
    """
    if not calendar_key:
        return True
    location = (ev.get('location') or '').strip()
    want = _calendar_comparison_school_key(calendar_key, location) or str(calendar_key).strip()
    if not want:
        return True
    existing_key = (ev.get('_school_calendar_key')
                    or ev.get('school_calendar_key') or '')
    if existing_key:
        return _calendar_comparison_school_key(existing_key, location) == want
    if location:
        if calendar_name:
            # A stored short key need not be a slug of its official name.
            # The calendar record supplies that name; require an exact
            # explicit alias match, never a shared first word or tail fold.
            from school_aliases import normalize_school_name
            exact = lambda value: ' '.join(normalize_school_name(value).casefold().split())
            if exact(location) == exact(calendar_name):
                return True
        return _calendar_comparison_school_key(location, location) == want
    title = ev.get('title') or ''
    prefix = title.split(':', 1)[0].strip() if ':' in title else ''
    if prefix and (school_key(prefix) == want
                   or school_key(prefix) == calendar_key):
        return True
    blob = ' '.join(filter(None, [title, location])).lower()
    words = set(re.findall(r'[a-z0-9]+', blob))
    key_words = {w for w in re.findall(r'[a-z0-9]+', want.replace('-', ' '))
                 if w not in _SCHOOL_KEY_STOP}
    if key_words and key_words <= words:
        return True
    # With no school evidence, an audience can preserve the legacy match only
    # when the title is the published title after punctuation and whitespace
    # normalization. Extra organization words are evidence of a different
    # institution even when the writer omitted a colon or location.
    title_norm = ' '.join(re.findall(r'[a-z0-9]+', title.lower()))
    published_norm = ' '.join(re.findall(
        r'[a-z0-9]+', str(published_title or '').lower()))
    if not title_norm or title_norm != published_norm:
        return False
    audience = (ev.get('child') or ev.get('child_name') or '').strip()
    eligible = {_audience_first(name) for name in eligible_names or []}
    eligible.discard('')
    family = {_audience_first(name) for name in family_names or []}
    family.discard('')
    named = _audience_first(audience)
    if audience.lower() not in _GENERIC_COVER_AUDIENCE:
        return len(eligible) == 1 and named in eligible
    if audience.lower() == 'unknown':
        return False
    return bool(eligible) and eligible == family and not prefix


def _existing_covers_published_day(events, date_iso, title, calendar_key=None,
                                  eligible_names=None, family_names=None,
                                  calendar_name=None):
    """Return the matching brief row, or None.

    An adult congregation service on the same date is not a match even
    when it shares a holiday name with the stored closure.
    """
    want = (date_iso or '')[:10]
    if not want:
        return None
    candidates = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        if (ev.get('date') or '')[:10] != want:
            continue
        if calendar_key is not None:
            if not _row_names_this_school(
                    ev, calendar_key, published_title=title,
                    eligible_names=eligible_names,
                    family_names=family_names, calendar_name=calendar_name):
                continue
            audience = (ev.get('child') or ev.get('child_name') or '').strip()
            eligible = set(eligible_names or [])
            if audience.lower() in _GENERIC_COVER_AUDIENCE:
                recorded = ev.get('_school_calendar_children')
                if recorded is None and ev.get('school_calendar_audience'):
                    try:
                        recorded = json.loads(ev['school_calendar_audience'])
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(recorded, list):
                        continue
                if recorded is not None:
                    if set(recorded) != eligible:
                        continue
                # A Family / Unknown row that already names this school
                # covers the published day even when another sibling
                # attends a different school (eligible != whole roster).
            elif not _audience_covers_eligible(audience, eligible):
                continue
        ev_title = ev.get('title')
        if _is_adult_service_not_school_day(ev_title):
            continue
        if _structure_titles_match(ev_title, title):
            candidates.append(ev)
    if not candidates:
        return None
    want_title = (title or '').strip().lower()
    for ev in candidates:
        if (ev.get('title') or '').strip().lower() == want_title:
            return ev
    return candidates[0]


def _published_date_span(row):
    """Inclusive explicit calendar dates, or None for an unreadable span."""
    try:
        start = date_cls.fromisoformat(str(row.get('date') or '')[:10])
        end = date_cls.fromisoformat(str(row.get('end_date') or row.get('date') or '')[:10])
    except (ValueError, TypeError):
        return None
    return (start, end) if start <= end and (end - start).days <= 366 else None


def _published_span_covering_rows(events, calendar_row):
    """Rows proving EVERY date of a published closure span, or no match.

    Keep partial coverage separate: a Monday row does not replace a
    Monday-Tuesday closure. Occasion and audience must agree exactly;
    school identity requires the key or the calendar's explicit name.
    """
    from row_hygiene import row_clock, status_conflict, is_curated

    span = _published_date_span(calendar_row)
    if not span or span[0] == span[1] or is_curated(calendar_row):
        return []
    if (calendar_row.get('_school_calendar_kind') or calendar_row.get('kind')
            or classify(calendar_row.get('title'))) != 'no_school':
        return []
    if str(calendar_row.get('description') or '').strip().casefold() not in ('', 'published school calendar'):
        return []
    key = (calendar_row.get('_school_calendar_key') or calendar_row.get('school_calendar_key')
           or calendar_row.get('school_key'))
    name = calendar_row.get('school_name') or calendar_row.get('location')
    if not key or not name:
        return []

    def audience(row):
        raw = str(row.get('child') or row.get('child_name') or '').strip().casefold()
        return 'family' if raw in _GENERIC_COVER_AUDIENCE else raw

    def occasion(row):
        title = str(row.get('title') or '').casefold()
        prefix, sep, rest = title.partition(':')
        if sep and _row_names_this_school({'location': prefix}, key, calendar_name=name):
            title = rest
        title = re.sub(r'\b(?:no school|schools? closed|no classes|holiday|closed)\b', ' ', title)
        return tuple(re.findall(r'[a-z0-9]+', title))

    wanted = occasion(calendar_row)
    if len(wanted) < 2:
        return []
    required = {span[0] + timedelta(days=offset) for offset in range((span[1] - span[0]).days + 1)}
    covered, matches = set(), []
    for row in events or []:
        if row is calendar_row or not isinstance(row, dict):
            continue
        candidate_span = _published_date_span(row)
        if not candidate_span or not _row_names_this_school(row, key, calendar_name=name):
            continue
        if audience(row) != audience(calendar_row) or occasion(row) != wanted:
            continue
        if (row.get('_school_calendar_kind') or classify(row.get('title'))) != 'no_school':
            continue
        recorded = row.get('_school_calendar_children')
        expected = calendar_row.get('_school_calendar_children')
        if isinstance(recorded, list) and isinstance(expected, list) and set(recorded) != set(expected):
            continue
        clock, other_clock = row_clock(row), row_clock(calendar_row)
        if (clock and other_clock and clock != other_clock) or status_conflict(row.get('title'), calendar_row.get('title')):
            continue
        days = {day for day in required if candidate_span[0] <= day <= candidate_span[1]}
        if days:
            covered.update(days)
            matches.append(row)
    return matches if covered == required else []


def _existing_covers_published_rows(events, row, key, school_name, eligible, family_names):
    """One-day matching or complete, lossless coverage of a closure range."""
    shape = dict(row, location=school_name, _school_calendar_key=key,
                 _school_calendar_children=eligible, child=_kid_label(eligible))
    span = _published_date_span(shape)
    if row.get('end_date') and span is None:
        return []
    if span and span[0] != span[1]:
        return _published_span_covering_rows(events, shape)
    existing = _existing_covers_published_day(
        events, row.get('date'), row.get('title'), calendar_key=key,
        eligible_names=eligible, family_names=family_names, calendar_name=school_name)
    return [existing] if existing is not None else []


def _stamp_published_school_day(ev, kind):
    """Mark a surviving newsletter row as the published calendar day.

    Skip-insert used to leave that row unstamped, so a real closed day
    could not lead the inbox.
    """
    if not isinstance(ev, dict):
        return
    ev['_school_calendar'] = True
    ev['source'] = 'school_calendar'
    if kind:
        ev['_school_calendar_kind'] = kind
    if not (ev.get('source_subject') or '').strip():
        ev['source_subject'] = 'published school calendar'


def stamp_stored_school_days(db, user_id, parsed, today_iso):
    """Mark the letter's own rows that ARE a day this school published.

    A stored calendar never injects a row — the writer keeps editorial
    authority and Remember is how it hears about the year. But a row the
    writer DID write off a published closure arrived carrying no mark of
    where it came from, so every later reader had to guess the answer
    from the wording alone. `oneshot_digest._is_congregation_adult`
    guesses on the title, and a school year that words its closures with
    only the holiday's name ("Yom Kippur", "Rosh Hashanah") reads as an
    adult synagogue service: the row was DELETED, with no Hidden footer
    and no way back. That is the one date the calendar reader exists to
    deliver.

    The preset path has always stamped (`_stamp_published_school_day`,
    used by `merge_published_school_days`); stored calendars are the
    path the fleet flag opens, and they had no equivalent.

    Stamp only. Nothing is added, removed, re-dated or re-titled, and
    the same date-plus-title comparator the preset path uses decides
    what counts as a match — not a second one. Caller gates on
    `enabled_for`, so this is inside the flag.
    """
    parsed = parsed or {}
    if parsed.get('error') or db is None or not user_id:
        return parsed
    start = (today_iso or '')[:10]
    if not start:
        return parsed
    try:
        end = _add_days(start, REMEMBER_HORIZON_DAYS)
        rows = db.get_school_calendar_events_for_user(
            user_id, start=start, end=end,
            kinds=sorted(STRUCTURE_KINDS)) or []
    except Exception as e:
        print('[school-calendar] stamp read failed (non-fatal): %s' % e)
        return parsed
    if not rows:
        return parsed
    email = _viewer_email(db, user_id)
    events = parsed.get('events') or []
    stamped = 0
    copy_counts = _window_copy_counts(rows, email)
    for row in rows:
        row_owner = str(row.get('user_id') or '').strip()
        if row_owner != str(user_id):
            continue
        date = (row.get('date') or '')[:10]
        title = (row.get('title') or '').strip()
        if not date or not title:
            continue
        if _row_was_copied(row, email, copy_counts):
            events = _drop_saved_briefing_copy(events, date, title)
            continue
        existing = _existing_covers_published_day(events, date, title)
        if existing is None:
            continue
        if existing.get('_school_calendar'):
            continue
        _stamp_published_school_day(existing, row.get('kind') or '')
        stamped += 1
    if stamped:
        print('[school-calendar] stamped %s stored day(s) uid=%s as_of=%s' % (
            stamped, user_id, start))
    parsed['events'] = events
    return parsed


def merge_published_school_days(parsed, children, today_iso, user_ctx=None):
    """Add published closures from the roster school name.

    Does not ask the model. Only preset dates. Horizon is the same 60
    days Remember uses. Skips a day the brief already has (first day).
    `user_ctx` (see user_context) is what lets a GENERIC preset apply;
    without it Eisenhower / Waverly Park add nothing and pin no kid.
    """
    parsed = parsed or {}
    if parsed.get('error'):
        return parsed
    start = (today_iso or '')[:10]
    if not start:
        return parsed
    try:
        end = _add_days(start, REMEMBER_HORIZON_DAYS)
    except Exception:
        return parsed

    events = list(parsed.get('events') or [])
    added = 0
    seen_schools = set()
    kids_by_key = _kids_by_preset_key(children, user_ctx)
    for child in children or []:
        school_raw = (child or {}).get('school')
        preset = preset_for_school(school_raw, user_ctx=user_ctx)
        if not preset or not _screenshot_preset(preset):
            continue
        key = (school_key(preset.get('school_key'))
               or school_key(preset.get('school_name')))
        if not key or key in seen_schools:
            continue
        seen_schools.add(key)
        school_name = (preset.get('school_name') or '').strip()
        for row in (preset.get('dates') or ()):
            if not isinstance(row, dict):
                continue
            kind = row.get('kind') or classify(row.get('title'))
            if kind not in STRUCTURE_KINDS:
                continue
            date = (row.get('date') or '')[:10]
            title = (row.get('title') or '').strip()
            if not date or not title:
                continue
            end_d = (row.get('end_date') or date)[:10]
            if end_d < start or date > end:
                continue
            eligible = _eligible_school_kids(
                [c for c in children or [] if c.get('name') in kids_by_key.get(key, [])], title)
            if not eligible:
                continue
            existing_rows = _existing_covers_published_rows(
                events, row, key, school_name, eligible,
                [c.get('name') for c in children or [] if c.get('name')])
            for existing in existing_rows:
                _stamp_published_school_day(existing, kind)
                existing['_school_calendar_key'] = (
                    existing.get('_school_calendar_key')
                    or existing.get('school_calendar_key') or key)
                existing['_school_calendar_children'] = eligible
            if existing_rows:
                continue
            ev = {
                'title': title,
                'date': date,
                'time': '',
                'child': _kid_label(eligible),
                'location': school_name,
                'description': '',  # the See calendar link says it; never print a label
                'source_subject': 'published school calendar',
                'source_email_num': None,
                'gmail_id': '',
                'source': 'school_calendar',
                '_school_calendar': True,
                '_origin': 'published_calendar',
                '_school_calendar_kind': kind,
                '_school_calendar_key': key,
                '_school_calendar_children': eligible,
            }
            owner = _account_id(user_ctx)
            if owner:
                ev['account_id'] = owner
            if row.get('end_date') and str(row.get('end_date'))[:10] != date:
                ev['end_date'] = str(row.get('end_date'))[:10]
            events.append(ev)
            added += 1
    if added:
        print('[school-calendar] merged %s published day(s) as_of=%s' % (
            added, start))
    parsed['events'] = events
    return parsed


def coverage_rows(db):
    """Every distinct children.school on active users + resolved calendar."""
    return db.school_calendar_coverage()


def _normalize_event_rows(dates):
    rows = []
    for d in dates or []:
        if not isinstance(d, dict):
            continue
        date = (d.get('date') or '')[:10]
        title = (d.get('title') or '').strip()
        if not date or not title:
            continue
        kind = d.get('kind') or classify(title)
        if kind not in VALID_KINDS:
            kind = classify(title)
        end_date = d.get('end_date') or None
        if end_date:
            end_date = str(end_date)[:10]
            if end_date == date:
                end_date = None
        rows.append({
            'date': date,
            'end_date': end_date,
            'title': title,
            'kind': kind,
            'raw_uid': (d.get('raw_uid') or '')[:200],
            'event_origin': (d.get('event_origin') or '').strip().lower(),
        })
    return rows


def _event_key(row):
    return ((row.get('date') or '')[:10], (row.get('title') or '').strip().lower())


def _title_key(title):
    return re.sub(r'\s+', ' ', (title or '').strip().lower())


def diff_calendar_events(old_rows, new_rows, detect_removals=True):
    """Compare two event lists. Structure kinds only.

    A same-title different-date pair is `moved` (not added+removed).
    Initial load (empty old_rows) returns [].
    """
    old = [r for r in (old_rows or [])
           if (r.get('kind') or classify(r.get('title'))) in STRUCTURE_KINDS]
    new = [r for r in (new_rows or [])
           if (r.get('kind') or classify(r.get('title'))) in STRUCTURE_KINDS]
    if not old:
        return []
    old_by_uid = {}
    new_by_uid = {}
    for r in old:
        uid = (r.get('raw_uid') or '').strip()
        if uid:
            old_by_uid[uid] = r
    for r in new:
        uid = (r.get('raw_uid') or '').strip()
        if uid:
            new_by_uid[uid] = r
    used_old = set()
    used_new = set()
    changes = []

    def _mark(old_r, new_r, change):
        if old_r is not None:
            used_old.add(id(old_r))
        if new_r is not None:
            used_new.add(id(new_r))
        title = ((new_r or old_r or {}).get('title') or '').strip()
        date = ((new_r or old_r or {}).get('date') or '')[:10]
        old_date = ((old_r or {}).get('date') or '')[:10] or None
        changes.append({
            'date': date,
            'old_date': old_date if change == 'moved' else (
                old_date if change == 'removed' else None),
            'title': title,
            'change': change,
        })

    for uid, old_r in old_by_uid.items():
        new_r = new_by_uid.get(uid)
        if not new_r:
            continue
        if (old_r.get('date') or '')[:10] != (new_r.get('date') or '')[:10]:
            _mark(old_r, new_r, 'moved')
        else:
            used_old.add(id(old_r))
            used_new.add(id(new_r))

    old_left = [r for r in old if id(r) not in used_old]
    new_left = [r for r in new if id(r) not in used_new]
    old_by_title = {}
    for r in old_left:
        old_by_title.setdefault(_title_key(r.get('title')), []).append(r)
    still_new = []
    for r in new_left:
        tk = _title_key(r.get('title'))
        cand = old_by_title.get(tk) or []
        match = None
        for o in cand:
            if (o.get('date') or '')[:10] == (r.get('date') or '')[:10]:
                match = o
                break
        if match is None and cand:
            match = cand[0]
            if (match.get('date') or '')[:10] != (r.get('date') or '')[:10]:
                cand.remove(match)
                _mark(match, r, 'moved')
                continue
        if match is not None:
            cand.remove(match)
            used_old.add(id(match))
            used_new.add(id(r))
        else:
            still_new.append(r)
    for r in still_new:
        _mark(None, r, 'added')
    if detect_removals:
        for r in old:
            if id(r) not in used_old:
                _mark(r, None, 'removed')
    return changes


def _commit_calendar_rows(db, cal_id, rows, merge=True, detect_removals=False,
                          mark_fetched=False):
    rows = _normalize_event_rows(rows)
    if mark_fetched:
        for row in rows:
            row['event_origin'] = 'fetched'
    old = []
    try:
        old = db.get_school_calendar_events(cal_id) or []
    except Exception as e:
        print('[school-calendar] prior-rows read skipped: %s' % e)
    changes = diff_calendar_events(old, rows, detect_removals=detect_removals)
    if changes:
        try:
            db.insert_school_calendar_changes(cal_id, changes)
        except Exception as e:
            print('[school-calendar] change-row write skipped: %s' % e)
    db.replace_school_calendar_events(cal_id, rows, merge=merge)
    return changes


# ---------------------------------------------------------------------------
# Gap C — PDF / document ingest (reuses link_fetcher, no second extractor)
# ---------------------------------------------------------------------------

def looks_like_calendar_pdf(filename_or_url, link_text=''):
    """True when a PDF's filename, URL, or link text is a school calendar."""
    name = filename_or_url or ''
    blob = '%s %s' % (name, link_text or '')
    if not re.search(r'\.pdf(\b|\?|$)', name, re.I) and not re.search(
            r'\.pdf(\b|\?|$)', blob, re.I):
        return False
    return bool(_CALENDAR_DOC_HINT.search(blob))


def find_calendar_pdfs(text):
    """Pull likely calendar-PDF URLs and attachment filenames from a body.

    Hits: href/url ending in .pdf AND (filename OR link text) matching
    calendar | school year | important dates | year at a glance.
    Also `[School Calendar.pdf]` markers from gmail_client extraction.
    """
    text = text or ''
    found = []
    seen = set()

    def _add(url, link_text=''):
        u = (url or '').strip().rstrip('.,);]\'"')
        if not u or u.lower() in seen:
            return
        if looks_like_calendar_pdf(u, link_text):
            seen.add(u.lower())
            found.append(u)

    for href, inner in _PDF_HREF_RE.findall(text):
        inner_txt = re.sub(r'<[^>]+>', ' ', inner or '')
        _add(href, inner_txt)
    for m in _PDF_URL_RE.finditer(text):
        _add(m.group(1))
    for m in _PDF_ATTACH_RE.findall(text):
        _add(m)
    # URL sitting near a hint even if the filename is opaque (file.pdf).
    for m in _CALENDAR_DOC_HINT.finditer(text):
        window = text[max(0, m.start() - 160): m.end() + 160]
        for um in _PDF_URL_RE.finditer(window):
            _add(um.group(1), m.group(0))
    return found


def fetch_document_text(url, http_get=None):
    """Fetch a URL and extract text via link_fetcher. Never a second extractor.

    Returns (text, outcome). outcome is link_fetcher's fetch outcome or
    'empty_extract' when bytes arrived but no text came out.
    """
    url = _rewrite_webcal(url)
    if not _url_is_fetchable(url):
        return '', 'url_refused'
    try:
        from link_fetcher import fetch_content, extract_from_blob, _urllib_http_get
    except Exception as e:
        print('[school-calendar] link_fetcher import failed: %s' % e)
        return '', 'import_error'
    getter = http_get or _urllib_http_get
    try:
        ct, data, outcome = fetch_content(url, http_get=getter)
    except Exception as e:
        print('[school-calendar] fetch_content failed: %s' % type(e).__name__)
        return '', 'fetch_error'
    if outcome != 'fetched' or not data:
        return '', outcome or 'fetch_error'
    try:
        text = extract_from_blob(data, ct or '', url) or ''
    except Exception as e:
        print('[school-calendar] extract_from_blob failed: %s' % e)
        return '', 'extract_error'
    if not text.strip():
        return '', 'empty_extract'
    return text, 'ok'


class _StructuredCalendarHTMLParser(HTMLParser):
    """Read explicit provider event records without interpreting prose.

    Finalsite calendars state the date, title, and occurrence id in HTML
    attributes. Those are source facts, not a model judgment. The parser is
    deliberately provider-shaped: an ordinary page never becomes an active
    calendar merely because it contains a date and a link.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.current_date = ''
        self.rows = []
        self.next_month = ''
        self.saw_calendar = False
        self.saw_calendar_date = False
        self.saw_event_title = False
        self._pending = None
        self._pending_tag = 'a'
        self._pending_text = []

    @staticmethod
    def _attrs(attrs):
        return {str(k or '').lower(): (v or '') for k, v in attrs}

    @staticmethod
    def _classes(attrs):
        return set(str(attrs.get('class') or '').split())

    def handle_starttag(self, tag, attrs):
        data = self._attrs(attrs)
        classes = self._classes(data)
        if 'fsCalendar' in classes and data.get('data-calendar-ids'):
            self.saw_calendar = True
        if 'fsCalendarNextMonth' in classes:
            # Finalsite stamps the button with today's day of the month
            # ("2026-11-20" on Oct 20), not the 1st. Requiring "-01" meant
            # the reader never turned the page, so Pace, Germantown and
            # Hopkins were saved with one month and no Thanksgiving,
            # winter or spring break (2026-10-20).
            value = str(data.get('value') or '')[:10]
            if re.match(r'^\d{4}-\d{2}-\d{2}$', value):
                self.next_month = value[:8] + '01'
        if 'fsCalendarDate' in classes:
            try:
                year = int(data.get('data-year'))
                # Finalsite's data-month is zero based.
                month = int(data.get('data-month')) + 1
                day = int(data.get('data-day'))
                self.current_date = date_cls(year, month, day).isoformat()
                self.saw_calendar_date = True
            except (TypeError, ValueError):
                self.current_date = ''
        # Two Finalsite themes: "fsCalendarEventTitle", or "fsCalendarTitle
        # fsCalendarEventLink" (Heritage Prep, Harpeth Hall). A bare
        # fsCalendarEventLink is an image or read-more link, not a title.
        is_title = ('fsCalendarEventTitle' in classes
                    or {'fsCalendarTitle', 'fsCalendarEventLink'} <= classes)
        # A third theme puts the title in a <div class="fsCalendarEventTitle
        # fsCalendarEventLink"> with plain text (Heritage Prep).
        if (self._pending is None and is_title
                and (tag.lower() == 'a'
                     or (tag.lower() == 'div'
                         and 'fsCalendarEventTitle' in classes))):
            self._pending_tag = tag.lower()
            self.saw_event_title = True
            self._pending = {
                'date': self.current_date,
                'title': str(data.get('title') or '').strip(),
                'occur_id': str(data.get('data-occur-id') or '').strip(),
            }
            self._pending_text = []

    def handle_data(self, data):
        if self._pending is not None:
            self._pending_text.append(str(data or ''))

    def handle_endtag(self, tag):
        if self._pending is None or tag.lower() != self._pending_tag:
            return
        title = self._pending['title'] or re.sub(
            r'\s+', ' ', ''.join(self._pending_text)).strip()
        date = self._pending['date']
        occurrence = self._pending['occur_id']
        if date and title:
            self.rows.append({
                'date': date,
                'end_date': None,
                'title': title,
                'kind': classify(title),
                'raw_uid': ('finalsite:' + occurrence) if occurrence else '',
            })
        self._pending = None
        self._pending_text = []


def _structured_calendar_page(html):
    parser = _StructuredCalendarHTMLParser()
    try:
        parser.feed(str(html or ''))
        parser.close()
    except Exception:
        return [], ''
    if not (parser.saw_calendar and parser.saw_calendar_date):
        return [], ''
    if not parser.saw_event_title:
        # A real calendar month with nothing on it (Lake Nokomis,
        # February 2027). No rows, but the next month is still there.
        return [], parser.next_month
    return _normalize_event_rows(parser.rows), parser.next_month


def parse_structured_calendar_html(html):
    """Return every explicitly dated event from a supported calendar page."""
    rows, _next = _structured_calendar_page(html)
    return rows


def _calendar_month_url(url, month):
    parsed = urlparse(url or '')
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query['cal_date'] = month
    return urlunparse(parsed._replace(query=urlencode(query)))


def _structured_calendar_rows(url, first_body, http_get, as_of, budget):
    """Collect one academic year's explicit provider rows with a hard cap."""
    rows, next_month = _structured_calendar_page(first_body)
    if not rows and not next_month:
        return [], []
    followed = []
    seen_pages = {str(url or '').lower().rstrip('/')}
    seen_rows = set()
    combined = []

    def _add(page_rows):
        for row in page_rows:
            key = (row.get('raw_uid') or '', row.get('date') or '',
                   _title_key(row.get('title')))
            if key in seen_rows:
                continue
            seen_rows.add(key)
            combined.append(row)

    _add(rows)
    # This month may be empty (Heritage Prep, October 2026); the year is
    # still there. The empty-month cap below still ends the walk.
    empty_run = 0 if rows else 1
    academic_end = date_cls(
        academic_year_start(as_of).year + 1, 7, 31)
    pages = 1
    while next_month and pages < 12 and budget.get('left', 0) > 0:
        try:
            month_date = datetime.strptime(next_month, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            break
        if month_date > academic_end:
            break
        page_url = _calendar_month_url(url, next_month)
        page_key = page_url.lower().rstrip('/')
        if page_key in seen_pages:
            break
        seen_pages.add(page_key)
        budget['left'] = budget.get('left', 0) - 1
        fetched = fetch_ics(page_url, http_get=http_get)
        page_rows, later = _structured_calendar_page(fetched.body)
        followed.append({
            'url': page_url,
            'kind': 'html_feed' if page_rows else 'miss',
            'dates': page_rows,
            'n_structure': _n_structure(page_rows),
            'outcome': 'html',
            'followed': [],
        })
        if not page_rows:
            # A quiet month or two is not the end of the year (Lake Nokomis
            # lists nothing in February or March 2027); three in a row is.
            empty_run += 1
            if empty_run >= 3 or not later:
                break
        else:
            empty_run = 0
            _add(page_rows)
        next_month = later
        pages += 1
    if not combined:
        return [], []
    return combined, followed


def page_looks_like_published_calendar(text, url=''):
    """True when this page lists closures, not a marketing calendar hub."""
    blob = text or ''
    if not _CLOSURE_HINT.search(blob):
        return False
    path = (urlparse(url or '').path or '')
    if _PUBLISHED_CAL_PATH_RE.search(path) or _PUBLISHED_CAL_PATH_RE.search(url or ''):
        return True
    return bool(_CALENDAR_DOC_HINT.search(blob))


def _n_structure(dates):
    return len([d for d in (dates or []) if d.get('kind') in STRUCTURE_KINDS])


def _absolutize(raw, source_url='', domain=''):
    u = _rewrite_webcal((raw or '').strip())
    if not u:
        return ''
    if u.lower().startswith(('http://', 'https://')):
        return u
    if u.startswith('/') and domain:
        d = domain.lower()
        if d.startswith('www.'):
            d = d[4:]
        return 'https://%s%s' % (d, u)
    if (source_url or '').startswith('http'):
        return urljoin(source_url, u)
    return u


def _empty_follow(url, outcome=''):
    return {
        'url': url,
        'kind': 'miss',
        'dates': [],
        'n_structure': 0,
        'outcome': outcome,
        'followed': [],
    }


# A calendar page that posts its dates as a PICTURE (2026-10-13, Montessori
# Day School of Brooklyn: a Wix page whose only content is a PNG of a
# "Quick Reference Calendar" table). The page text has no dates, so the
# reader saw nothing. Only the nightly web search reads these (every
# result there waits for Alix's Right school tap); the automatic lookup
# and the email-link follow never do. At most two pictures per page.
_CALENDAR_IMAGE_HOSTS = (
    'static.wixstatic.com', 'images.squarespace-cdn.com',
    'static1.squarespace.com',
)
_CALENDAR_IMAGE_SKIP_RE = re.compile(
    r'logo|icon|favicon|sprite|avatar|badge|banner|header|footer|social|'
    r'facebook|instagram|twitter|vimeo|youtube|linkedin', re.I)
MAX_CALENDAR_IMAGES = 2


def _calendar_image_original(url):
    """A Wix media URL without its resize suffix, so the full-size PNG is
    read instead of a 773px AVIF the picture reader cannot open."""
    m = re.match(r'(https://static\.wixstatic\.com/media/[^/]+)/v1/', url or '')
    return m.group(1) if m else url


def find_calendar_images(html, page_url, domain=''):
    """Content pictures on a calendar page: on the school's own site or a
    site builder's image host, never a logo, icon or social badge, never
    an SVG or GIF. Order kept; duplicates dropped."""
    if not html:
        return []
    page_host = (urlparse(page_url or '').hostname or '').lower()
    out, seen = [], set()
    for tag in re.findall(r'<img\b[^>]*>', html, re.I):
        alt = ' '.join(re.findall(r'\balt=["\']([^"\']*)["\']', tag, re.I))
        cands = re.findall(r'\b(?:src|data-src)=["\']([^"\']+)["\']', tag, re.I)
        srcset = re.findall(r'\bsrcset=["\']([^"\']+)["\']', tag, re.I)
        for ss in srcset:
            # Entries are split on a comma FOLLOWED BY SPACE: Wix resize
            # URLs carry bare commas ("w_773,h_958,al_c").
            cands.extend(p.strip().split(' ')[0]
                         for p in re.split(r',\s+', ss) if p.strip())
        for raw in cands:
            u = urljoin(page_url or '', raw.strip())
            if not u.lower().startswith('https://'):
                continue
            u = _calendar_image_original(u)
            host = (urlparse(u).hostname or '').lower()
            path = (urlparse(u).path or '').lower()
            if path.endswith(('.svg', '.gif')):
                continue
            if _CALENDAR_IMAGE_SKIP_RE.search(path) or _CALENDAR_IMAGE_SKIP_RE.search(alt):
                continue
            on_site = bool(page_host) and (
                host == page_host
                or (domain and _domain_hit([host], [domain])))
            if not on_site and host not in _CALENDAR_IMAGE_HOSTS:
                continue
            if u in seen:
                continue
            seen.add(u)
            out.append(u)
    return out


def _read_image_text(url, http_get=None):
    """The words in one picture, read by the same vision reader texted
    photos use. '' on anything wrong; never raises."""
    if not _url_is_fetchable(url):
        return ''
    try:
        from link_fetcher import fetch_content, _urllib_http_get
        ct, data, outcome = fetch_content(url, http_get=http_get or _urllib_http_get)
    except Exception as e:
        print('[school-calendar] image fetch failed: %s' % type(e).__name__)
        return ''
    if outcome != 'fetched' or not data:
        return ''
    ct = (ct or '').split(';')[0].strip().lower()
    if not ct.startswith('image/'):
        return ''
    try:
        import sms_media
        return sms_media.ocr_image(data, ct, caller='school_calendar_image') or ''
    except Exception as e:
        print('[school-calendar] image read failed: %s' % type(e).__name__)
        return ''


def _dates_from_page_images(url, html, domain, school_name, as_of,
                            claude_call, pdf_http_get, budget):
    for img in find_calendar_images(html, url, domain)[:MAX_CALENDAR_IMAGES]:
        if budget.get('left', 0) <= 0:
            break
        budget['left'] = budget.get('left', 0) - 1
        text = _read_image_text(img, http_get=pdf_http_get)
        if not text.strip():
            continue
        dates = extract_dates_from_text(
            text, school_name=school_name, as_of=as_of,
            claude_call=claude_call)
        n = _n_structure(dates)
        if n:
            print('[school-calendar] read %d day(s) off from a calendar '
                  'picture on %s' % (n, url))
            return {
                'url': url,
                'kind': 'html_dates',
                'dates': dates,
                'n_structure': n,
                'outcome': 'image',
                'image_url': img,
                'followed': [],
            }
    return None


def follow_calendar_url(url, http_get=None, pdf_http_get=None, claude_call=None,
                        school_name='', as_of=None, depth=0, max_depth=1,
                        domain='', _seen=None, _budget=None, read_images=False):
    """ICS or explicit provider events, then one linked page.

    A provider calendar whose markup explicitly states event dates, titles,
    and occurrence ids is an active source. Prose HTML and calendar PDFs stay
    preview-only. Caps fetches so a sweep cannot crawl a site.
    """
    url = _rewrite_webcal((url or '').strip())
    empty = _empty_follow(url)
    if not url or not _url_is_fetchable(url):
        empty['outcome'] = 'url_refused'
        return empty
    seen = _seen if _seen is not None else set()
    budget = _budget if _budget is not None else {'left': 12}
    key = url.lower().rstrip('/')
    if key in seen:
        empty['outcome'] = 'dup'
        return empty
    if budget.get('left', 0) <= 0:
        empty['outcome'] = 'budget'
        return empty
    seen.add(key)
    budget['left'] = budget.get('left', 0) - 1

    ics = fetch_ics(url, http_get=http_get)
    if ics.ok:
        n = _n_structure(ics.events)
        return {
            'url': url,
            'kind': 'feed' if n else 'ics_no_closures',
            'dates': ics.events or [],
            'n_structure': n,
            'outcome': 'ics',
            'followed': [],
        }

    structured, structured_followed = _structured_calendar_rows(
        url, ics.body, http_get, as_of, budget)
    if structured:
        return {
            'url': url,
            'kind': 'html_feed',
            'dates': structured,
            'n_structure': _n_structure(structured),
            'outcome': 'html',
            'followed': structured_followed,
        }

    text, outcome = fetch_document_text(url, http_get=pdf_http_get)
    if outcome != 'ok' or not (text or '').strip():
        empty['outcome'] = outcome or 'fetch_error'
        return empty

    path_l = (urlparse(url).path or '').lower()
    is_pdf = path_l.endswith('.pdf') or '.pdf?' in url.lower()
    if is_pdf:
        dates = extract_dates_from_text(
            text, school_name=school_name, as_of=as_of,
            claude_call=claude_call)
        n = _n_structure(dates)
        return {
            'url': url,
            'kind': 'pdf' if n else 'pdf_unparsed',
            'dates': dates,
            'n_structure': n,
            'outcome': 'pdf',
            'followed': [],
        }

    nested_hits = []
    if depth < max_depth:
        nested_urls = find_calendar_page_urls(text) + find_calendar_pdfs(text)
        seen_nested = set()
        for raw in nested_urls:
            abs_u = _absolutize(raw, url, domain=domain)
            if not abs_u or abs_u.lower().rstrip('/') == key:
                continue
            if abs_u.lower() in seen_nested:
                continue
            seen_nested.add(abs_u.lower())
            if school_name and not _school_link_associated(abs_u, text, school_name, domain):
                continue
            child = follow_calendar_url(
                abs_u, http_get=http_get, pdf_http_get=pdf_http_get,
                claude_call=claude_call, school_name=school_name,
                as_of=as_of, depth=depth + 1, max_depth=max_depth,
                domain=domain, _seen=seen, _budget=budget)
            nested_hits.append(child)
            if (child.get('kind') in ('feed', 'html_feed')
                    and child.get('dates')):
                won = dict(child)
                won['via'] = url
                won['followed'] = nested_hits
                return won

    if page_looks_like_published_calendar(text, url):
        dates = extract_dates_from_text(
            text, school_name=school_name, as_of=as_of,
            claude_call=claude_call)
        n = _n_structure(dates)
        if n:
            return {
                'url': url,
                'kind': 'html_dates',
                'dates': dates,
                'n_structure': n,
                'outcome': 'html',
                'followed': nested_hits,
            }

    dated = [h for h in nested_hits
             if h.get('n_structure') and h.get('kind') in ('pdf', 'html_dates')]
    if dated:
        best = dict(max(dated, key=lambda h: h.get('n_structure') or 0))
        best['via'] = url
        best['followed'] = nested_hits
        return best

    if read_images and depth == 0:
        pictured = _dates_from_page_images(
            url, ics.body or '', domain, school_name, as_of,
            claude_call, pdf_http_get, budget)
        if pictured:
            pictured['followed'] = nested_hits
            return pictured

    empty['outcome'] = 'html_no_dates'
    empty['followed'] = nested_hits
    return empty


def academic_year_start(as_of=None):
    """August 1 of the school year in progress. Aug–Jul window."""
    if as_of is None:
        d = datetime.now().date()
    elif isinstance(as_of, date_cls) and not isinstance(as_of, datetime):
        d = as_of
    else:
        d = datetime.strptime(str(as_of)[:10], '%Y-%m-%d').date()
    year = d.year if d.month >= 8 else d.year - 1
    return date_cls(year, 8, 1)


def resolve_academic_date(year, month, day, as_of=None):
    """Turn a maybe-yearless date into ISO, or None if it cannot be resolved.

    Ambiguous year → school year in progress (Aug–Jul). A date that
    cannot be made into a real calendar day is dropped, never guessed.
    """
    try:
        month = int(month)
        day = int(day)
    except (TypeError, ValueError):
        return None
    if month < 1 or month > 12 or day < 1 or day > 31:
        return None
    if year:
        try:
            year = int(year)
        except (TypeError, ValueError):
            year = None
    if not year:
        start = academic_year_start(as_of)
        year = start.year if month >= 8 else start.year + 1
    try:
        return date_cls(int(year), month, day).strftime('%Y-%m-%d')
    except ValueError:
        return None


def _parse_dates_payload(raw):
    """Accept {dates:[...]} or a bare list. Drop unparseable input."""
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict):
        dates = raw.get('dates')
        if isinstance(dates, list):
            return [x for x in dates if isinstance(x, dict)]
    return []


def _coerce_extracted_row(item, as_of=None):
    """Resolve one model row. Unresolvable dates are dropped, not guessed."""
    if not isinstance(item, dict):
        return None
    title = (item.get('title') or '').strip()
    if not title:
        return None
    date = (item.get('date') or '').strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}$', date):
        iso = date
    else:
        month = item.get('month')
        day = item.get('day')
        year = item.get('year')
        if not month or not day:
            # "September 10" / "Sept 10" in the date field
            m = re.search(
                r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|'
                r'jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|'
                r'oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
                r'[.\s\-]+(\d{1,2})(?:[,\s]+(\d{4}))?',
                date, re.I)
            months = {
                'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
                'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12,
            }
            if m:
                month = months[m.group(1)[:3].lower()]
                day = m.group(2)
                year = m.group(3)
            else:
                return None
        iso = resolve_academic_date(year, month, day, as_of=as_of)
        if not iso:
            return None
    end_iso = None
    end_raw = (item.get('end_date') or '').strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}$', end_raw):
        end_iso = end_raw
    kind = item.get('kind') or classify(title)
    if kind not in VALID_KINDS:
        kind = classify(title)
    return {
        'date': iso,
        'end_date': end_iso,
        'title': title,
        'kind': kind,
        'raw_uid': (item.get('raw_uid') or '')[:200],
    }


def _squash_document_text(text):
    """PDF text with each word on its own line (Wix PDFs: The Brownstone
    School, 2026-10-20) becomes ordinary lines again. The model read that
    shape as single days and dropped every range: Thanksgiving, winter,
    mid-winter and both spring breaks."""
    out = []
    for line in str(text or '').split('\n'):
        line = re.sub(r'[ \t\u00a0]+', ' ', line).strip()
        if line:
            out.append(line)
    if out and sum(len(x.split()) for x in out) <= 1.5 * len(out):
        return re.sub(r'\s+', ' ', ' '.join(out))
    return '\n'.join(out)


def _claude_extract_dates(text, school_name='', as_of=None, claude_call=None):
    """One Claude call → apply_dates shape. Inject claude_call in tests."""
    today = _iso_today(as_of)
    start = academic_year_start(as_of)
    prompt = (
        'Extract school-calendar structure dates from this document. '
        'JSON only, no prose. Shape: {"dates":[{"date":"YYYY-MM-DD",'
        '"end_date":"YYYY-MM-DD or omit","title":"...","kind":'
        '"no_school|half_day|pd_day|conference|first_last_day|event|break"}]}. '
        'Only closures, half days, PD days, conferences, first/last day of '
        'school. Skip sports, concerts, PTA, coffee with the principal. '
        'If a date has no year, still emit YYYY-MM-DD using the school year '
        'in progress (starts August %s). A day range ("25-27 '
        'Wednesday-Friday", "Dec 18 - Jan 1", "18-1 Friday-Friday" under '
        'December) is ONE row with date = first day and end_date = last '
        'day; a range that runs into the next month ends in that month. '
        'A row the document marks "School Open" or "classes in session" '
        'is not a closure: skip it. If you cannot tell the day, skip '
        'the row. Never guess.\n\nSchool: %s\nToday: %s\n\nDocument:\n%s'
        % (start.year, school_name or '(unknown)', today,
           _squash_document_text(text)[:50000])
    )

    return _claude_extract_dates_with(prompt, claude_call, as_of)


def default_extract_call(user_text, timeout=60.0):
    """The one model call the calendar reader makes (JSON only)."""
    import yaml
    model = 'claude-sonnet-4-6'
    try:
        with open('config.yaml') as f:
            model = (yaml.safe_load(f) or {}).get('claude', {}).get(
                'model') or model
    except Exception:
        pass
    client = llm_client.make_client(timeout=timeout, max_retries=0)
    resp = client.messages.create(
        model=model,
        max_tokens=4000,
        messages=[{'role': 'user', 'content': user_text}],
    )
    return llm_client.response_text(resp)


def _claude_extract_dates_with(prompt, claude_call, as_of):
    caller = claude_call or default_extract_call
    try:
        raw_text = caller(prompt)
    except Exception as e:
        print('[school-calendar] extract call failed: %s' % type(e).__name__)
        return []
    t = (raw_text or '').strip()
    if t.startswith('```'):
        t = re.sub(r'^```[a-zA-Z]*\n?', '', t)
        t = re.sub(r'\n?```$', '', t).strip()
    parsed = None
    try:
        parsed = json.loads(t)
    except Exception:
        m = re.search(r'\{.*\}', t, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except Exception:
                parsed = None
        if parsed is None:
            m = re.search(r'\[.*\]', t, re.DOTALL)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                except Exception:
                    parsed = None
    rows = []
    for item in _parse_dates_payload(parsed):
        coerced = _coerce_extracted_row(item, as_of=as_of)
        if coerced:
            rows.append(coerced)
    return rows


def extract_dates_from_text(text, school_name='', as_of=None, claude_call=None):
    """PDF/document text → [{date, end_date, title, kind}]. Fail-open to []."""
    if not (text or '').strip():
        return []
    return _claude_extract_dates(
        text, school_name=school_name, as_of=as_of, claude_call=claude_call)


def ingest_document(db, school_key_raw, text, school_name='', source='pdf',
                    apply=False, feed_url='', as_of=None, claude_call=None,
                    user_id=None):
    """Extract dates from already-extracted document text.

    apply=False (default) previews only — discover never auto-applies a
    PDF. apply=True stores via apply_dates with source='pdf' when at
    least one structure kind is present.
    """
    dates = extract_dates_from_text(
        text, school_name=school_name or school_key_raw,
        as_of=as_of, claude_call=claude_call)
    structure = [d for d in dates if d.get('kind') in STRUCTURE_KINDS]
    cal = None
    if apply and structure and str(user_id or '').strip():
        cal = apply_dates(
            db, school_key_raw, school_name or school_key_raw, dates,
            source=source if source in VALID_SOURCES else 'pdf',
            feed_url=feed_url, user_id=user_id)
    return {
        'dates': dates,
        'n': len(dates),
        'n_structure': len(structure),
        'calendar': cal,
        'applied': bool(cal),
    }


def ingest_pdf_bytes(db, school_key_raw, raw_bytes, url='', school_name='',
                     apply=False, as_of=None, claude_call=None, user_id=None):
    """Bytes → link_fetcher.extract_from_blob → ingest_document."""
    from link_fetcher import extract_from_blob
    text = extract_from_blob(raw_bytes or b'', 'application/pdf', url or '')
    return ingest_document(
        db, school_key_raw, text, school_name=school_name,
        source='pdf', apply=apply, feed_url=url, as_of=as_of,
        claude_call=claude_call, user_id=user_id)


def guess_domain(school_name, key=None):
    """Best-effort public domain for a school. Empty if we do not know."""
    k = key or school_key(school_name)
    if k in SCHOOL_DOMAINS:
        return SCHOOL_DOMAINS[k]
    want = school_key(k) if k else ''
    if want:
        for map_key, domain in SCHOOL_DOMAINS.items():
            if school_key(map_key) == want:
                return domain
    # already a domain?
    raw = (school_name or '').strip().lower()
    if raw.count('.') == 1 and ' ' not in raw and not raw.startswith('www.'):
        return raw
    if raw.startswith('www.') and ' ' not in raw:
        return raw[4:]
    return ''


_GENERIC_SCHOOL_WORDS = frozenset({
    'school', 'schools', 'elementary', 'middle', 'high', 'academy', 'the',
    'public', 'district', 'day', 'community', 'charter', 'primary', 'upper',
    'lower', 'prep', 'preparatory', 'country', 'city', 'county', 'unified',
    'independent', 'international', 'saint', 'st', 'college', 'junior',
})
_PERSONAL_MAIL_DOMAINS = frozenset({
    'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'icloud.com',
    'aol.com', 'me.com', 'live.com', 'msn.com', 'comcast.net',
})


def inbox_school_domain(sender_domains, school_name):
    """Return one school-associated domain, never a school-shaped guess.

    Curated mappings establish identity; otherwise all distinctive name
    words must appear together in the host. Multiple matching sites are
    ambiguous and return empty instead of choosing by length.
    """
    known = {guess_domain(school_name)} - {''}
    for preset in PRESETS.values():
        if _typed_matches_preset(school_name, preset) or _district_hit(
                school_name, preset, None):
            known.update(preset.get('domains') or ())
    words = [w for w in re.findall(r'[a-z0-9]+', (school_name or '').lower())
             if w not in _GENERIC_SCHOOL_WORDS]
    distinctive = ''.join(words)
    candidates = set()
    for raw in sender_domains or ():
        d = (raw or '').strip().lower().strip('.')
        if not d or '.' not in d or d in _PERSONAL_MAIL_DOMAINS:
            continue
        parts = d.split('.')
        while len(parts) > 2 and parts[0] in (
                'www', 'mail', 'email', 'news', 'info', 'mg', 'em', 'notify',
                'notifications', 'noreply', 'no-reply', 'marketing', 'go'):
            parts = parts[1:]
        d = '.'.join(parts)
        mapped = next((k for k in sorted(known) if _domain_hit([d], [k])), '')
        compact_host = re.sub(r'[^a-z0-9]', '', '.'.join(parts[:-1]))
        if mapped:
            candidates.add(mapped)
        elif len(distinctive) >= 5 and distinctive in compact_host:
            candidates.add(d)
    return next(iter(candidates)) if len(candidates) == 1 else ''


def _school_link_associated(url, text, school, domain):
    """Proof belongs to the link, not an unrelated school name in the email."""
    host = (urlparse(_rewrite_webcal(url)).hostname or '').lower()
    if domain and _domain_hit([host], [domain]):
        return True
    if inbox_school_domain([host], school):
        return True
    # Hosted calendars are usable when the actual anchor names this school.
    name = ' '.join(re.findall(r'[a-z0-9]+', school.lower()))
    if not name:
        return False
    for href, label in re.findall(
            r'<a\b[^>]*href=[\"\']([^\"\']+)[\"\'][^>]*>(.*?)</a>',
            text or '', re.I | re.S):
        if _rewrite_webcal(href) != _rewrite_webcal(url):
            continue
        label = ' '.join(re.findall(r'[a-z0-9]+', re.sub(r'<[^>]+>', ' ', label).lower()))
        if (' ' + name + ' ') in (' ' + label + ' '):
            return True
    return False


def calendar_page_urls(domain):
    d = (domain or '').strip().lower()
    if d.startswith('www.'):
        d = d[4:]
    if not d or '.' not in d:
        return []
    hosts = [d, 'www.' + d]
    paths = [
        '/calendar',
        '/calendars',
        '/school-calendar',
        '/academic-calendar',
        '/academics/calendar',
        '/family-portal/calendar',
        '/ecfs-short-calendar',
    ]
    urls = []
    for host in hosts[:1]:  # apex first; www as fallback only on miss
        for path in paths:
            urls.append('https://%s%s' % (host, path))
    for path in paths[:3]:
        urls.append('https://www.%s%s' % (d, path))
    # unique, preserve order
    out, seen = [], set()
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out[:8]


def _page_text_via_link_fetcher(url, http_get=None):
    text, outcome = fetch_document_text(url, http_get=http_get)
    return text, outcome


def _follow_kwargs(http_get, pdf_http_get, claude_call, school, as_of, domain,
                   read_images=False):
    return dict(
        http_get=http_get, pdf_http_get=pdf_http_get,
        claude_call=claude_call, school_name=school, as_of=as_of,
        domain=domain, max_depth=1, read_images=read_images,
    )


def _hit_summary(hit):
    return {
        'url': hit.get('url'),
        'kind': hit.get('kind'),
        'n_structure': hit.get('n_structure') or 0,
        'n': len(hit.get('dates') or []),
        'outcome': hit.get('outcome'),
        'origin': hit.get('origin'),
        'from': hit.get('from'),
        'via': hit.get('via'),
        'preview': (hit.get('dates') or [])[:10],
    }


MIN_TRUSTED_STRUCTURE = 3
MAX_TRUSTED_ROWS = 80


def clean_page_dates(dates):
    """Model-read rows from a page, made safe to store.

    A synagogue service that shares a holiday name is not a closure
    (`_is_adult_service_not_school_day`) and is dropped. A bare holiday
    name ("Yom Kippur") on an explicit no-school row
    gains " - school closed", so downstream never mistakes it for an
    adult service and the parent reads what it means. Structure kinds
    only; the rest (events, breaks the classifier could not place) pass
    through untouched for the trust floor to weigh.
    """
    out = []
    for row in dates or []:
        if not isinstance(row, dict):
            continue
        title = (row.get('title') or '').strip()
        kind = row.get('kind') or classify(title)
        if kind in STRUCTURE_KINDS:
            if _is_adult_service_not_school_day(title):
                continue
            if (kind == 'no_school'
                    and title and not _SCHOOL_DAY_SHAPE_RE.search(title)):
                title = title + ' - school closed'
        item = dict(row)
        item['title'] = title
        item['kind'] = kind
        out.append(item)
    return out


def page_dates_trustworthy(dates, as_of=None):
    """May model-read dates from a page or PDF be stored without a human?

    At least MIN_TRUSTED_STRUCTURE closures / half days / conferences /
    first-last days; every date inside the school year in progress
    (Aug 1 to the next Jul 31); no more than MAX_TRUSTED_ROWS rows (an
    events feed misread as a calendar); no row twice. Anything less is
    parked for a person exactly as before.
    """
    rows = [d for d in (dates or []) if isinstance(d, dict)]
    if not rows or len(rows) > MAX_TRUSTED_ROWS:
        return False
    structure = [d for d in rows if d.get('kind') in STRUCTURE_KINDS]
    if len(structure) < MIN_TRUSTED_STRUCTURE:
        return False
    start = academic_year_start(as_of)
    end = date_cls(start.year + 1, 7, 31)
    seen = set()
    for d in rows:
        iso = (d.get('date') or '')[:10]
        try:
            day = datetime.strptime(iso, '%Y-%m-%d').date()
        except ValueError:
            return False
        if day < start or day > end:
            return False
        end_iso = (d.get('end_date') or '')[:10]
        if end_iso:
            try:
                end_day = datetime.strptime(end_iso, '%Y-%m-%d').date()
            except ValueError:
                return False
            if end_day < day or end_day > end:
                return False
        sig = (iso, (d.get('title') or '').strip().lower())
        if sig in seen:
            return False
        seen.add(sig)
    return True


class _Deadline:
    """Remaining transport budget and late-result rejection.

    Production discovery additionally runs in a killable process, which
    bounds blocked DNS, streaming reads, PDF extraction, and SDK calls.
    """

    def __init__(self, seconds, http_get=None, pdf_http_get=None,
                 claude_call=None, clock=None):
        self._clock = clock or time.monotonic
        self.until = self._clock() + max(0.001, float(seconds or 0.001))
        self._http = http_get
        self._pdf = pdf_http_get
        self._claude = claude_call
        self.hit = False

    def expired(self):
        if self._clock() >= self.until:
            self.hit = True
            return True
        return False

    def remaining(self):
        return max(0.0, self.until - self._clock())

    def http_get(self, url):
        if self.expired():
            return '', '', 'lookup_deadline'
        result = (self._http(url) if self._http else
                  _default_http_get(url, timeout=min(FETCH_TIMEOUT_SEC, self.remaining())))
        return ('', '', 'lookup_deadline') if self.expired() else result

    def pdf_http_get(self, url):
        if self.expired():
            raise TimeoutError('lookup_deadline')
        if self._pdf is not None:
            result = self._pdf(url)
        else:
            # fetch_content owns redirect validation. Buffer this one response
            # inside the isolated worker so no socket escapes its lifetime.
            import io
            import requests
            from link_fetcher import MAX_BYTES
            with requests.get(url, timeout=min(FETCH_TIMEOUT_SEC, self.remaining()),
                              allow_redirects=False, stream=True) as response:
                chunks, total = [], 0
                for chunk in response.iter_content(chunk_size=65536):
                    if self.expired():
                        raise TimeoutError('lookup_deadline')
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ValueError('calendar_document_too_large')
                    chunks.append(chunk)
                result = (response.status_code, dict(response.headers),
                          io.BytesIO(b''.join(chunks)))
        if self.expired():
            result[2].close()
            raise TimeoutError('lookup_deadline')
        return result

    def claude_call(self, prompt):
        if self.expired():
            return ''
        result = (self._claude(prompt) if self._claude else
                  default_extract_call(prompt, timeout=min(60.0, self.remaining())))
        return '' if self.expired() else result


def _run_discovery_process(payload, seconds, command=None):
    """Kill and reap stalled discovery; its process has no database handle."""
    import subprocess
    import sys
    command = command or [sys.executable, '-c',
                          'from school_calendar import _discovery_worker; _discovery_worker()']
    try:
        completed = subprocess.run(
            command, input=json.dumps(payload), text=True, capture_output=True,
            timeout=max(0.001, seconds), check=True,
            cwd=os.path.dirname(os.path.abspath(__file__)))
    except subprocess.TimeoutExpired as exc:
        # subprocess.run kills and waits before raising, so there is no work
        # continuing behind the letter after this timeout.
        raise TimeoutError('lookup_deadline') from exc
    return json.loads(completed.stdout)


def _discovery_worker():
    """JSON-only, read-only entry point for the bounded lookup process."""
    import contextlib
    import sys
    payload = json.load(sys.stdin)
    deadline = _Deadline(payload.pop('budget_seconds'))
    with contextlib.redirect_stdout(sys.stderr):
        result = discover_school(
            None, execute=False, include_candidate=True,
            http_get=deadline.http_get, pdf_http_get=deadline.pdf_http_get,
            claude_call=deadline.claude_call, **payload)
    if deadline.expired():
        result = {'outcome': 'lookup_deadline', 'stored': False}
    print(json.dumps(result))


def _parse_stamp(raw):
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw)[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        try:
            return datetime.fromisoformat(str(raw)[:19])
        except Exception:
            return None


def _tried_recently(cal, clock):
    last = _parse_stamp((cal or {}).get('last_fetched_at'))
    if not last:
        return False
    return last > clock - timedelta(days=REFRESH_AFTER_DAYS)


def _calendar_has_events(db, cal):
    try:
        return bool(db.get_school_calendar_events(cal['id']) or [])
    except Exception:
        return False


def _notify_calendar_found(notify, user_email, school, result):
    """Send an explicit preview of a stored calendar when requested.

    The scheduled discovery is a successful background operation with no
    founder action, so its default ``notify=None`` path stays quiet. Tests,
    previews, and manual callers can still inject ``notify`` explicitly.
    """
    try:
        winner = result.get('winner') or {}
        cal = result.get('calendar') or {}
        dates = (result.get('_candidate') or {}).get('dates') or winner.get('preview') or []
        total = winner.get('n') or len(dates)
        lines = [
            'DailyNest found and stored a published school calendar.',
            '',
            'Family: %s' % (user_email or '?'),
            'School as typed: %s' % school,
            'Stored as: %s (%s)' % (cal.get('school_name') or school,
                                    cal.get('school_key') or ''),
            'Source: %s' % (winner.get('url') or ''),
            'Read as: %s (%s dates, %s of them closures/conferences)' % (
                winner.get('kind') or result.get('outcome'),
                total, winner.get('n_structure') or 0),
            '',
            'Dates stored:',
        ]
        for d in dates:
            when = (d.get('date') or '')[:10]
            if d.get('end_date') and d.get('end_date') != d.get('date'):
                when += ' to ' + str(d.get('end_date'))[:10]
            lines.append('- %s: %s [%s]' % (when, d.get('title') or '',
                                            d.get('kind') or ''))
        if total > len(dates):
            lines.append('- ... and %s more' % (total - len(dates)))
        lines.append('')
        lines.append("These dates ride the family's letters as 'See calendar' rows. "
                     'If the page was the wrong school, review the work record.')
        subject = 'School calendar found: %s (%s dates)' % (school, total)
        sender = notify
        if sender is None:
            return
        sender(subject, '\n'.join(lines))
    except Exception as e:
        print('[school-calendar] found-note skipped (non-fatal): %s' % e)


# A school mails its calendar: a PDF attached to a welcome letter, an
# "important dates" email, a ParentSquare post (Alix, 2026-10-20: "We
# should be looking through school emails first. We built the public
# calendar search tool in the event that the customer doesn't have school
# dates in their email"). The live lookup reads that mail BEFORE the
# school's website, and the website is the fallback.
SCHOOL_MAIL_MAX = 8
SCHOOL_MAIL_SECONDS = 25.0
_SCHOOL_MAIL_WORDS = (
    'calendar OR "no school" OR "days off" OR "important dates" OR '
    '"year at a glance" OR "school year" OR "early dismissal"')


def _school_words(school):
    return [w for w in re.findall(r'[a-z0-9]+', (school or '').lower())
            if len(w) > 1 and w not in _GENERIC_SCHOOL_WORDS]


def school_mail_query(school, domain, as_of=None):
    """Gmail search for this school's own calendar mail this school year."""
    start = academic_year_start(as_of) - timedelta(days=45)
    query = 'after:%s (%s) -category:promotions -category:social' % (
        start.strftime('%Y/%m/%d'), _SCHOOL_MAIL_WORDS)
    if domain:
        return query + ' from:' + domain
    words = _school_words(school)
    if not words:
        return ''
    return query + ' "%s"' % ' '.join(words)


def fetch_school_mail(user_id, school, domain, as_of=None, gmail=None,
                      max_messages=SCHOOL_MAIL_MAX,
                      seconds=SCHOOL_MAIL_SECONDS):
    """Up to `max_messages` of this family's own school calendar mail, as
    {'id', 'sender', 'subject', 'body'} (attachment text included).
    Read only, bounded by count and clock. Any failure is []."""
    query = school_mail_query(school, domain, as_of=as_of)
    if not query or not user_id:
        return []
    try:
        from gmail_client import GmailClient, _execute_read
        if gmail is None:
            from auth import get_user_credentials
            creds = get_user_credentials(user_id)
            if not creds:
                return []
            gmail = GmailClient(credentials=creds)
            try:
                gmail._mailbox_user_id = str(user_id)
            except Exception:
                pass
        listed = _execute_read(gmail.service.users().messages().list(
            userId='me', q=query, maxResults=int(max_messages)))
    except Exception as e:
        print('[school-calendar] school mail search skipped: %s' % type(e).__name__)
        return []
    started = time.monotonic()
    out = []
    for msg in (listed or {}).get('messages') or []:
        if time.monotonic() - started > seconds:
            break
        try:
            d = gmail._get_email_details(msg['id']) or {}
        except Exception:
            continue
        body = d.get('body') or ''
        if not body:
            continue
        out.append({'id': str(d.get('id') or msg['id']),
                    'sender': d.get('sender') or '',
                    'subject': d.get('subject') or '',
                    'body': body[:60000]})
    return out


def _mail_is_this_school(mail, school, domain):
    """The school sent it: its own domain, or a platform post whose From
    name carries every distinctive word of the school's name ("Lincoln
    Elementary via ParentSquare"). A school named in the body is not
    proof: another school's newsletter names it too."""
    sender = (mail or {}).get('sender') or ''
    host = _sender_domain(sender)
    if domain and host and _domain_hit([host], [domain]):
        return True
    if host and inbox_school_domain([host], school):
        return True
    words = _school_words(school)
    if not words:
        return False
    display = sender.split('<')[0].lower()
    display_words = set(re.findall(r'[a-z0-9]+', display))
    return all(w in display_words for w in words)


def _school_mail_hits(school_mail, school, domain, as_of, claude_call):
    """A calendar the school mailed this family, read like a calendar PDF."""
    hits = []
    for mail in (school_mail or [])[:SCHOOL_MAIL_MAX]:
        if not isinstance(mail, dict) or not _mail_is_this_school(mail, school, domain):
            continue
        text = '%s\n%s' % (mail.get('subject') or '', mail.get('body') or '')
        if not page_looks_like_published_calendar(text, ''):
            continue
        dates = extract_dates_from_text(
            text, school_name=school, as_of=as_of, claude_call=claude_call)
        n = _n_structure(dates)
        if not n:
            continue
        hits.append({'url': '', 'kind': 'pdf', 'dates': dates,
                     'n_structure': n, 'outcome': 'school_mail',
                     'origin': 'email', 'from': 'mail:%s' % (mail.get('id') or ''),
                     'followed': []})
    return hits


def proven_lookup_domain(school, domain, sender_domains):
    """A guessed listed-school site is not used unless this account proved it.

    Typing that school's own name is proof. Mail from that site is proof.
    A longer lookalike name, with no mail from the site, is not.
    """
    from public_calendar_sources import guessed_host_needs_proof, inbox_has_site
    domain = (domain or '').strip()
    if domain.lower().startswith('www.'):
        domain = domain[4:]
    if not domain:
        return ''
    if (guessed_host_needs_proof(school, domain)
            and not inbox_has_site(sender_domains, domain)):
        return ''
    return domain


def ensure_calendars_for_user(db, user_id, user_email, children, as_of=None,
                              http_get=None, pdf_http_get=None,
                              claude_call=None, notify=None,
                              budget_seconds=None, clock=None,
                              school_mail_fetch=None):
    """Look for a published year for every registered school that has
    none on file. Runs on a live build (a first letter above all).

    Per school: skip when an ACTIVE calendar with dates already resolves
    (preset, district, an earlier lookup); skip when a lookup was tried
    inside REFRESH_AFTER_DAYS; otherwise `discover_school` with
    apply_pages=True under one wall-clock budget for the whole family.
    A lookup that finds nothing leaves a marker row (status='error',
    last_error='lookup_<outcome>') so the same site is not crawled again
    tomorrow. Never raises.
    """
    summary = {'looked': 0, 'stored': 0, 'skipped': 0, 'outcomes': {},
               'budget_hit': False, 'enabled': True}
    try:
        if not (school_calendar_lookup_enabled() and enabled_for(user_email)):
            summary['enabled'] = False
            return summary
        now = datetime.utcnow()
        ctx = user_context(db, user_id)
        try:
            stored = _call_for_account(db.list_school_calendars, user_id) or []
        except Exception:
            stored = []
        deadline = _Deadline(
            budget_seconds if budget_seconds is not None else lookup_budget_seconds(),
            http_get=http_get, pdf_http_get=pdf_http_get,
            claude_call=claude_call, clock=clock)
        seen = set()
        for child in children or []:
            school = ((child or {}).get('school') or '').strip()
            key = school_key(school)
            if not school or not key or key in seen:
                continue
            seen.add(key)
            cal = find_calendar(db, school, stored=stored, user_ctx=ctx)
            email = (ctx.get('email') or user_email or '').strip().lower()
            needs_fetch = bool(cal and _needs_own_fetch(db, cal, email))
            if needs_fetch:
                _strip_shared_copies(db, cal, email)
            if (cal and (cal.get('status') or '') == 'active'
                    and _calendar_has_events(db, cal)
                    and not _needs_own_fetch(db, cal, email)):
                summary['skipped'] += 1
                continue
            if cal and _tried_recently(cal, now) and not needs_fetch:
                summary['skipped'] += 1
                continue
            if deadline.expired():
                summary['budget_hit'] = True
                break
            inbox_domains = sorted(ctx.get('sender_domains') or [])
            guessed = guess_domain(school) or inbox_school_domain(
                ctx.get('sender_domains') or (), school)
            domain = proven_lookup_domain(school, guessed, inbox_domains) or None
            try:
                if http_get is None and pdf_http_get is None and claude_call is None and clock is None:
                    mail = fetch_school_mail(
                        user_id, school, domain, as_of=as_of,
                        seconds=min(SCHOOL_MAIL_SECONDS,
                                    max(0.0, deadline.remaining() / 3.0)))
                    payload = dict(school=school, domain=domain,
                                   sender_domains=inbox_domains,
                                   family_timezone=ctx.get('timezone') or '',
                                   family_email=ctx.get('email') or user_email or '',
                                   email_blobs=_email_blobs_for_user(db, user_id),
                                   school_mail=mail,
                                   as_of=as_of, budget_seconds=deadline.remaining())
                    result = _run_discovery_process(payload, deadline.remaining())
                else:
                    # Dependency-injected offline runs retain their deterministic
                    # clock, but use the identical read-only/apply boundary.
                    result = discover_school(
                        db, school, domain=domain, user_id=user_id,
                        sender_domains=inbox_domains,
                        family_timezone=ctx.get('timezone') or '',
                        family_email=ctx.get('email') or user_email or '',
                        school_mail=(school_mail_fetch(user_id, school, domain)
                                     if school_mail_fetch else None),
                        execute=False, include_candidate=True,
                        http_get=deadline.http_get, pdf_http_get=deadline.pdf_http_get,
                        claude_call=deadline.claude_call, as_of=as_of)
                if deadline.expired() or result.get('outcome') == 'lookup_deadline':
                    deadline.hit = True
                    result = {'outcome': 'lookup_deadline', 'stored': False}
                else:
                    if isinstance(result, dict):
                        result['user_id'] = str(user_id or '')
                    _apply_discovery_candidate(db, result, apply_pages=True, as_of=as_of)
            except TimeoutError:
                deadline.hit = True
                result = {'outcome': 'lookup_deadline', 'stored': False}
            except Exception as e:
                result = {'outcome': 'error', 'stored': False,
                          'error': '%s: %s' % (type(e).__name__, e)}
            summary['looked'] += 1
            outcome = result.get('outcome') or 'error'
            summary['outcomes'][key] = outcome
            if deadline.hit:
                summary['budget_hit'] = True
            if result.get('stored'):
                summary['stored'] += 1
                _notify_calendar_found(notify, user_email, school, result)
            else:
                try:
                    row = result.get('calendar')
                    if row and row.get('id'):
                        db.touch_school_calendar(row['id'], fetched=True)
                    else:
                        cal_id = db.upsert_school_calendar(
                            school_key=key, school_name=school,
                            feed_url='', source='web', status='error',
                            user_id=user_id)
                        db.touch_school_calendar(
                            cal_id, status='error',
                            last_error=('lookup_%s' % outcome)[:200],
                            fetched=True)
                except Exception as e:
                    print('[school-calendar] lookup marker skipped: %s' % e)
            print('[school-calendar] lookup uid=%s school=%s outcome=%s '
                  'stored=%s budget_hit=%s' % (
                      user_id, key, outcome, bool(result.get('stored')),
                      deadline.hit))
    except Exception as e:
        print('[school-calendar] lookup skipped (non-fatal): %s' % e)
    return summary


def merge_stored_school_days(db, user_id, parsed, children, today_iso):
    """Put the family's STORED published days in the letter as rows.

    The Remember block only tells the writer about them; a writer that
    drops one drops it silently. This is deterministic: every structure
    day in the next REMEMBER_HORIZON_DAYS that the letter does not
    already carry becomes a row with the calendar's own link, exactly
    the shape the preset merge uses. A day the letter already has is
    stamped, not doubled. Caller gates on `enabled_for`.
    """
    parsed = parsed or {}
    if parsed.get('error'):
        return parsed
    start = (today_iso or '')[:10]
    if not start or db is None or not user_id:
        return parsed
    try:
        end = _add_days(start, REMEMBER_HORIZON_DAYS)
        rows = db.get_school_calendar_events_for_user(
            user_id, start=start, end=end, kinds=sorted(STRUCTURE_KINDS)) or []
    except Exception as e:
        print('[school-calendar] stored-day read failed (non-fatal): %s' % e)
        return parsed
    if not rows:
        return parsed
    kids_by_key = {}
    ctx = {}
    try:
        ctx = user_context(db, user_id)
        if not isinstance(ctx, dict) or not ctx.get('user_id'):
            ctx = {'user_id': str(user_id)}
        stored = _call_for_account(db.list_school_calendars, user_id) or []
        for child in children or []:
            school = ((child or {}).get('school') or '').strip()
            name = ((child or {}).get('name') or '').strip()
            if not school or not name:
                continue
            cal = find_calendar(db, school, stored=stored, user_ctx=ctx)
            if cal:
                kids_by_key.setdefault(cal.get('school_key') or '', []).append(child)
    except Exception as e:
        print('[school-calendar] stored-day kid map skipped: %s' % e)
    events = list(parsed.get('events') or [])
    added = stamped = 0
    email = (ctx.get('email') or _viewer_email(db, user_id) or '').strip().lower()
    copy_counts = _window_copy_counts(rows, email)
    for row in rows:
        row_owner = str(row.get('user_id') or '').strip()
        if row_owner != str(user_id):
            continue
        date = (row.get('date') or '')[:10]
        title = (row.get('title') or '').strip()
        kind = row.get('kind') or classify(title)
        if not date or not title or kind not in STRUCTURE_KINDS:
            continue
        if _row_was_copied(row, email, copy_counts):
            events = _drop_saved_briefing_copy(events, date, title)
            continue
        end_d = (row.get('end_date') or date)[:10]
        if end_d < start or date > end:
            continue
        key = row.get('school_key') or ''
        eligible = _eligible_school_kids(kids_by_key.get(key), title)
        if not eligible:
            continue
        existing_rows = _existing_covers_published_rows(
            events, row, key, row.get('school_name') or '', eligible,
            [c.get('name') for c in children or [] if c.get('name')])
        for existing in existing_rows:
            _stamp_published_school_day(existing, kind)
            from account_boundary import note_source_owner
            note_source_owner(existing, row_owner)
            existing['_school_calendar_key'] = (
                existing.get('_school_calendar_key')
                or existing.get('school_calendar_key') or key)
            existing['_school_calendar_children'] = eligible
            if (not existing.get('gmail_id') and not existing.get('source_email_id')
                    and str(existing.get('source_subject') or '').strip().lower()
                        == 'published school calendar'):
                # Pending-event storage retains the canonical source subject but
                # not calendar metadata. Recover its link from this school row.
                source_url = str(row.get('source_url') or '').strip()
                if source_url.startswith(('http://', 'https://')):
                    existing['source_url'] = source_url
                existing['source'] = 'school_calendar'
                existing['location'] = row.get('school_name') or ''
            stamped += 1
        if existing_rows:
            continue
        school_name = (row.get('school_name') or '').strip()
        ev = {
            'title': title,
            'date': date,
            'time': '',
            'child': _kid_label(eligible),
            'location': school_name,
            'description': '',  # the See calendar link says it; never print a label
            'source_subject': 'published school calendar',
            'source_email_num': None,
            'gmail_id': '',
            'source': 'school_calendar',
            'account_id': row_owner,
            'user_id': row_owner,
            'owner_id': row_owner,
            '_school_calendar': True,
            '_origin': 'published_calendar',
            '_school_calendar_kind': kind,
            '_school_calendar_key': key,
            '_school_calendar_children': eligible,
        }
        url = str(row.get('source_url') or '').strip()
        if url.startswith(('http://', 'https://')):
            ev['source_url'] = url
        if row.get('end_date') and str(row.get('end_date'))[:10] != date:
            ev['end_date'] = str(row.get('end_date'))[:10]
        events.append(ev)
        added += 1
    if added or stamped:
        print('[school-calendar] stored days: added=%s stamped=%s uid=%s as_of=%s' % (
            added, stamped, user_id, start))
    parsed['events'] = events
    return parsed


def discover_school(db, school, domain=None, user_id=None, days=90,
                    execute=False, http_get=None, claude_call=None,
                    scan_pdfs=True, as_of=None, pdf_http_get=None,
                    apply_pages=False, email_blobs=None, include_candidate=False,
                    extra_pages=None, read_images=False, sender_domains=None,
                    family_timezone='', family_email='', school_mail=None):
    """The family's own school mail first: calendar links in it, then a
    calendar the school mailed (`school_mail`, 2026-10-20). Only then the
    school's website: site-probe ICS, the public list, pages, PDFs.

    execute=True stores an ICS that has structure kinds as active
    (source=email_link when the winning URL came from mail). A PDF or
    published-dates HTML page becomes needs_user, never auto-applied,
    unless apply_pages=True (the live lookup, 2026-09-09) AND its dates
    pass `page_dates_trustworthy`; then it is stored active with the
    page as its link, and the caller tells the founder.

    `extra_pages` (2026-09-27, school_calendar_search.py): URLs a caller
    has already proven belong to this school (a nightly web-search
    result) and wants followed FIRST, ahead of the guessed
    SCHOOL_CALENDAR_PAGES / calendar_page_urls(domain) fallback. Default
    None is an empty list, so every existing caller is byte-identical.

    `read_images` (2026-10-13): a calendar page whose dates are a picture
    is read with the vision reader. Only the nightly web search passes
    True, because every result there waits for Alix's confirmation.
    """
    school = (school or '').strip()
    given_domain = (domain or '').strip()
    domain = (given_domain or guess_domain(school) or '').strip()
    if domain.startswith('http'):
        domain = (urlparse(domain).hostname or domain)
    if domain.lower().startswith('www.'):
        domain = domain[4:]
    # A folded name can guess a listed school's site. A caller that
    # passes that guess still has to prove this account, because the
    # live lookup used to hand the guess in and skip this check.
    if sender_domains is None:
        seen = sender_domains_for_user(db, user_id) if user_id else ()
    else:
        seen = tuple(sender_domains or ())
    if domain:
        from public_calendar_sources import (
            guessed_host_needs_proof, inbox_has_site)
        if guessed_host_needs_proof(school, domain) and not inbox_has_site(seen, domain):
            domain = ''
    key = school_key(school or domain)
    follow_kw = _follow_kwargs(
        http_get, pdf_http_get, claude_call, school, as_of, domain)
    site_kw = dict(follow_kw, read_images=bool(read_images))
    follow_seen = set()
    follow_budget = {'left': 14}
    hits = []
    seen_urls = set()

    def _take(url, origin, source_label='', kw=None):
        abs_url = _absolutize(url, domain=domain)
        if not abs_url:
            return None
        low = abs_url.lower().rstrip('/')
        if low in seen_urls:
            return None
        seen_urls.add(low)
        hit = follow_calendar_url(
            abs_url, _seen=follow_seen, _budget=follow_budget,
            **(kw or follow_kw))
        hit['origin'] = origin
        hit['from'] = source_label
        hits.append(hit)
        return hit

    # (a) Email link scan — ICS/webcal and Ramapo-style click-here HTML.
    email_urls = []
    if email_blobs is not None or user_id:
        blobs = email_blobs if email_blobs is not None else _email_blobs_for_user(
            db, user_id, days=days)
        for source_label, text in blobs:
            for u in find_calendar_page_urls(text) + find_calendar_pdfs(text):
                if _school_link_associated(u, text, school, domain):
                    email_urls.append((source_label, u))
        for source_label, u in email_urls[:8]:
            hit = _take(u, 'email', source_label)
            if (hit and hit.get('kind') in ('feed', 'html_feed')
                    and hit.get('dates')):
                break

    # (a1) The calendar the school mailed this family. Their own school
    # email comes FIRST; the public website is the fallback for a family
    # whose mail does not carry the year (Alix, 2026-10-20).
    email_feed = next(
        (h for h in hits if h.get('kind') in ('feed', 'html_feed')
         and h.get('dates')),
        None)
    mail_winner = None
    if school_mail and not email_feed:
        try:
            mail_hits = _school_mail_hits(
                school_mail, school, domain, as_of, claude_call)
        except Exception as e:
            print('[school-calendar] school mail read skipped: %s' % type(e).__name__)
            mail_hits = []
        hits.extend(mail_hits)
        trusted = [h for h in mail_hits
                   if page_dates_trustworthy(clean_page_dates(h.get('dates')), as_of)]
        if trusted:
            mail_winner = max(trusted, key=lambda h: h.get('n_structure') or 0)

    # (a2) Site-probe ICS. Skip when email already found closures.
    probed_url, probed = (None, None)
    if domain and not email_feed and not mail_winner:
        probed_url, probed = probe_domain(domain, http_get=http_get)
    structure = []
    if probed and probed.ok:
        structure = [e for e in (probed.events or [])
                     if e.get('kind') in STRUCTURE_KINDS]

    # Known concierge pages + /calendar HTML. Skip when a feed already won.
    # The public list is used only when this account named that school,
    # or this account's inbox has mail from that school's own site.
    registry_url = ''
    if scan_pdfs and not email_feed and not structure and not mail_winner:
        pages = []
        try:
            public = public_calendar_source(school, sender_domains=seen)
        except Exception:
            public = None
        if isinstance(public, dict) and set(public) <= {'url', 'parser'}:
            public_url = str(public.get('url') or '').strip()
            parser = str(public.get('parser') or '').strip().lower()
            if (public_url.startswith('https://')
                    and parser in ('html', 'ics', 'pdf')):
                pages.append(public_url)
                registry_url = public_url
        pages.extend(_official_preset_urls(
            school, seen, family_timezone, family_email))
        if domain:
            pages.extend(list(extra_pages or ()))
            pages.extend(SCHOOL_CALENDAR_PAGES.get(domain, ()))
            pages.extend(calendar_page_urls(domain)[:5])
        for page_url in pages:
            hit = _take(page_url, 'site', page_url, kw=site_kw)
            if (hit and hit.get('kind') in ('feed', 'html_feed')
                    and hit.get('dates')):
                break

    feed_hit = next(
        (h for h in hits if h.get('kind') in ('feed', 'html_feed')
         and h.get('dates')),
        None)
    html_hit = max(
        (h for h in hits if h.get('kind') == 'html_dates' and h.get('n_structure')),
        key=lambda h: h.get('n_structure') or 0, default=None)
    pdf_hits = [h for h in hits if h.get('kind') in ('pdf', 'pdf_unparsed')]
    pdf_struct = [h for h in pdf_hits if h.get('n_structure')]

    outcome = 'nothing'
    winner = None
    if email_feed:
        outcome = 'found_feed'
        winner = email_feed
    elif mail_winner:
        outcome = 'found_pdf'
        winner = mail_winner
    elif probed and probed.ok and structure:
        outcome = 'found_feed'
        winner = {
            'url': probed_url, 'kind': 'feed', 'dates': probed.events,
            'n_structure': len(structure), 'origin': 'web',
        }
    elif feed_hit:
        outcome = 'found_feed'
        winner = feed_hit
    elif html_hit:
        outcome = 'found_html'
        winner = html_hit
    elif pdf_struct:
        outcome = 'found_pdf'
        winner = max(pdf_struct, key=lambda h: h.get('n_structure') or 0)
    elif probed and probed.ok:
        outcome = 'ics_no_closures'
    elif pdf_hits:
        outcome = 'found_pdf_unparsed'

    result = {
        'school': school or domain,
        'school_key': key,
        'domain': domain,
        'outcome': outcome,
        'site_probe_url': probed_url,
        'site_probe_ok': bool(probed and probed.ok),
        'site_probe_n': len(probed.events) if probed and probed.ok else 0,
        'site_probe_n_structure': len(structure),
        'site_probe_preview': (probed.events[:8] if probed and probed.ok else []),
        'email_links': [_hit_summary(h) for h in hits if h.get('origin') == 'email'],
        'followed': [_hit_summary(h) for h in hits],
        'pdfs': [_hit_summary(h) for h in pdf_hits],
        'winner': _hit_summary(winner) if winner else None,
        'execute': execute,
        'user_id': str(user_id or '').strip(),
        'registry_url': registry_url,
        'stored': False,
        'reason': '',
        'calendar': None,
        '_candidate': winner,
    }
    if execute:
        _apply_discovery_candidate(db, result, apply_pages=apply_pages, as_of=as_of)
    if not include_candidate:
        result.pop('_candidate', None)
    return result


def _same_public_url(left, right):
    return ((left or '').strip().rstrip('/').lower()
            == (right or '').strip().rstrip('/').lower())


def _registry_save(result, winner):
    """Version and official URL when this fetch used the public list."""
    official = str((result or {}).get('registry_url') or '').strip()
    fetched = str((winner or {}).get('url') or '').strip()
    if not official or not _same_public_url(official, fetched):
        return '', None
    from public_calendar_sources import REGISTRY_VERSION
    return official, REGISTRY_VERSION


def _apply_discovery_candidate(db, result, apply_pages=False, as_of=None):
    school, domain, key = result['school'], result['domain'], result['school_key']
    outcome, winner = result['outcome'], result.get('_candidate')
    user_id = str(result.get('user_id') or '').strip()
    stored = False
    cal = None
    reason = ''
    if not user_id:
        result.update(stored=False, calendar=None, reason='no_account',
                      _candidate=winner,
                      winner=_hit_summary(winner) if winner else None)
        return result
    if outcome == 'found_feed' and winner:
        source = 'email_link' if winner.get('origin') == 'email' else 'web'
        official, version = _registry_save(result, winner)
        cal = apply_dates(
            db, school or domain, school or domain,
            winner.get('dates') or [], source=source,
            feed_url=winner.get('url') or '', user_id=user_id,
            source_url=official, registry_version=version)
        stored = True
    elif (apply_pages and outcome in ('found_pdf', 'found_html')
            and winner and page_dates_trustworthy(
                clean_page_dates(winner.get('dates')), as_of)):
        src = 'pdf' if outcome == 'found_pdf' else (
            'email_link' if winner.get('origin') == 'email' else 'web')
        cleaned = clean_page_dates(winner.get('dates'))
        official, version = _registry_save(result, winner)
        cal = apply_dates(
            db, school or domain, school or domain,
            cleaned, source=src, feed_url=winner.get('url') or '',
            user_id=user_id, source_url=official, registry_version=version)
        winner = dict(winner, dates=cleaned, n_structure=_n_structure(cleaned))
        stored = True
        reason = 'applied_page'
    elif outcome in ('found_pdf', 'found_html') and winner:
        src = 'pdf' if outcome == 'found_pdf' else (
            'email_link' if winner.get('origin') == 'email' else 'web')
        official, version = _registry_save(result, winner)
        _calendar_for_write(db, school or domain, key, user_id=user_id)
        cal_id = db.upsert_school_calendar(
            school_key=key,
            school_name=school or domain or key,
            feed_url=winner.get('url') or '',
            source=src if src in VALID_SOURCES else 'web',
            status='needs_user',
            source_url=official,
            user_id=user_id,
            registry_version=version,
        )
        db.touch_school_calendar(
            cal_id, status='needs_user',
            last_error='%s_preview_n_structure=%s' % (
                outcome, winner.get('n_structure')))
        cal = db.get_school_calendar_by_key(key, user_id)
        reason = 'needs_user'
    else:
        reason = (
            'no_structure_kinds' if result.get('site_probe_ok') else 'no_ics')

    result.update(stored=stored, calendar=cal, reason=reason, _candidate=winner,
                  winner=_hit_summary(winner) if winner else None)
    return result


def _email_blobs_for_user(db, user_id, days=90):
    """(label, text) pairs from census_bodies + processed_emails subjects."""
    blobs = []
    try:
        bodies = db.get_census_bodies(user_id) or {}
        if isinstance(bodies, dict):
            rows = list(bodies.values()) if bodies and not isinstance(
                next(iter(bodies.values()), None), str) else []
            if bodies and isinstance(next(iter(bodies.values()), None), dict):
                rows = list(bodies.values())
            elif bodies and isinstance(next(iter(bodies.values()), None), str):
                rows = [{'body': v, 'subject': k} for k, v in bodies.items()]
        else:
            rows = list(bodies)
        for row in rows:
            if not isinstance(row, dict):
                continue
            subj = row.get('subject') or ''
            body = row.get('body') or ''
            sender = row.get('sender') or ''
            blobs.append(('census:%s' % (row.get('gmail_id') or ''),
                          '%s %s %s' % (subj, sender, body)))
    except Exception as e:
        print('[school-calendar] census scan skipped: %s' % e)
    try:
        cutoff = db_portable.utc_stamp(days=max(1, min(int(days or 90), 365)))
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """SELECT subject, sender FROM processed_emails
                    WHERE user_id = ?
                      AND processed_at >= ?
                    ORDER BY processed_at DESC LIMIT 400""",
                (user_id, cutoff))
            for subj, sender in cur.fetchall():
                blobs.append(('processed', '%s %s' % (subj or '', sender or '')))
    except Exception as e:
        print('[school-calendar] processed_emails scan skipped: %s' % e)
    return blobs


def sweep_uncovered(db, execute=False, limit=40, http_get=None,
                    claude_call=None, as_of=None, pdf_http_get=None):
    """Run discovery for every uncovered school. Dry default.

    Per-school outcome: found_feed / found_pdf / nothing (needs a human).
    execute=1 stores ICS-with-structure as active; PDF stays needs_user.
    """
    rows = coverage_rows(db)
    uncovered = [r for r in rows if not r.get('covered')]
    results = []
    cap = max(1, min(int(limit or 40), 80))
    for row in uncovered:
        if len(results) >= cap:
            break
        school = row.get('school') or ''
        guessed = guess_domain(school, row.get('school_key'))
        try:
            owners = list(db.user_ids_for_exact_school(school) or [])
        except Exception:
            owners = []
        if not owners:
            results.append({
                'school': school,
                'school_key': row.get('school_key'),
                'outcome': 'no_account',
                'family_count': row.get('family_count'),
            })
            continue
        for user_id in owners:
            if len(results) >= cap:
                break
            try:
                ctx = user_context(db, user_id)
                seen = sorted(ctx.get('sender_domains') or [])
                domain = proven_lookup_domain(school, guessed, seen) or None
                result = discover_school(
                    db, school, domain=domain,
                    user_id=user_id, sender_domains=seen,
                    family_timezone=ctx.get('timezone') or '',
                    family_email=ctx.get('email') or '',
                    execute=execute, http_get=http_get,
                    claude_call=claude_call, as_of=as_of,
                    pdf_http_get=pdf_http_get)
            except Exception as e:
                result = {
                    'school': school,
                    'school_key': row.get('school_key'),
                    'outcome': 'error',
                    'error': '%s: %s' % (type(e).__name__, e),
                }
            result['family_count'] = 1
            result['user_id'] = user_id
            results.append(result)
            print('[school-calendar] sweep %s uid=%s → %s' % (
                result.get('school_key'), user_id, result.get('outcome')))
    apply_outcomes = ('found_pdf', 'found_html')
    human_outcomes = ('nothing', 'ics_no_closures', 'error', 'found_pdf_unparsed')
    return {
        'n_uncovered': len(uncovered),
        'n_swept': len(results),
        'execute': execute,
        'by_outcome': _count_outcomes(results),
        'schools': results,
        'needs_apply': [r for r in results
                        if r.get('outcome') in apply_outcomes],
        'needs_human': [r for r in results
                        if r.get('outcome') in human_outcomes],
    }


def _count_outcomes(results):
    out = {}
    for r in results:
        k = r.get('outcome') or 'unknown'
        out[k] = out.get(k, 0) + 1
    return out


# ---------------------------------------------------------------------------
# Gap D — once-only assurance line, then change notices
# ---------------------------------------------------------------------------

def _school_possessive(name):
    n = (name or '').strip()
    n = re.sub(r'^The\s+', '', n, flags=re.I)
    n = re.sub(r'\s+School$', '', n, flags=re.I)
    if not n:
        return "the school's"
    if n.endswith('s'):
        return n + "'"
    return n + "'s"


def _mon_day(iso):
    try:
        d = datetime.strptime(str(iso)[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return str(iso or '')[:10]
    return d.strftime('%b ') + str(d.day)


def _weekday_mon_day(iso):
    try:
        d = datetime.strptime(str(iso)[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return str(iso or '')[:10]
    return d.strftime('%a %b ') + str(d.day)


_SMALL_COUNT = {
    2: 'Two', 3: 'Three', 4: 'Four', 5: 'Five',
    6: 'Six', 7: 'Seven', 8: 'Eight', 9: 'Nine', 10: 'Ten',
}


# A "day off" is a day the child does not go to school. The first day of
# school is the opposite of one, and a half day is still a school day with
# an early pickup. Counting every STRUCTURE_KIND as a day off told a parent
# with a first day and a half day in range that she had "Two days off" —
# a false statement in the one line whose whole job is to be trusted.
DAY_OFF_KINDS = frozenset({'no_school', 'pd_day'})
OTHER_NOTICE_KINDS = frozenset(STRUCTURE_KINDS) - DAY_OFF_KINDS


def _count_word(n, capitalize=False):
    # _SMALL_COUNT starts at 2 (it was only ever used for plurals), so 1
    # would render as a digit mid-sentence.
    word = 'One' if int(n) == 1 else _SMALL_COUNT.get(int(n), str(n))
    return word if capitalize else word[0].lower() + word[1:]


def _days_off_phrase(n, n_other=0):
    """Say only what is true. `n` is real days off; `n_other` is the
    half days / conferences / first-and-last days that are worth knowing
    but are NOT days off."""
    horizon = NOTICE_HORIZON_DAYS
    if n <= 0 and n_other <= 0:
        return 'no days off in the next %s days.' % horizon
    if n <= 0:
        if n_other == 1:
            return 'no days off in the next %s days, but one date to know is below.' % horizon
        return 'no days off in the next %s days, but %s dates to know are below.' % (
            horizon, _count_word(n_other))
    if n == 1:
        head = 'One day off in the next %s days' % horizon
        if n_other <= 0:
            return head + ' is below.'
        return '%s, plus %s more date%s to know, %s below.' % (
            head, _count_word(n_other), '' if n_other == 1 else 's',
            'is' if n_other == 1 else 'are')
    head = '%s days off in the next %s days' % (_count_word(n, True), horizon)
    if n_other <= 0:
        return head + ' are below.'
    return '%s, plus %s more date%s to know, are below.' % (
        head, _count_word(n_other), '' if n_other == 1 else 's')


def announcement_copy(school_name, n_days_off, n_other=0):
    phrase = _days_off_phrase(n_days_off, n_other)
    phrase = phrase[0].upper() + phrase[1:]
    return "We've got %s calendar. %s" % (
        _school_possessive(school_name), phrase)


def change_copy(school_name, change_row):
    kind = (change_row.get('change') or '').strip()
    title = (change_row.get('title') or 'closure').strip()
    date = (change_row.get('date') or '')[:10]
    old_date = (change_row.get('old_date') or '')[:10]
    short_title = re.sub(r'\s+', ' ', title)
    if kind == 'moved' and old_date and date:
        return 'Heads up — the %s %s moved to %s.' % (
            _mon_day(old_date), short_title, _mon_day(date))
    school = re.sub(r'^The\s+', '', (school_name or '').strip(), flags=re.I)
    school = re.sub(r'\s+School$', '', school, flags=re.I) or 'The school'
    if kind == 'removed':
        return '%s removed a closure: %s.' % (
            school, _weekday_mon_day(old_date or date))
    return '%s added a closure: %s.' % (school, _weekday_mon_day(date))


_FIRST_DAY_TITLE = re.compile(r'\bfirst day\b', re.I)


def _is_first_day_title(title):
    return bool(_FIRST_DAY_TITLE.search(title or ''))


def school_has_started(db, calendar_id, today_iso):
    """NOW-only live gate. Preview must not use this.

    True only when a stored first_last_day whose title is a first day
    has date <= today. No first-day row → False (fail closed). Do not
    guess. This is not the forever product rule — it keeps the intro
    out of mail for schools that have not started yet.
    """
    today = (today_iso or '')[:10]
    if not today:
        return False
    try:
        rows = db.get_school_calendar_events(
            calendar_id, end=today, kinds=['first_last_day']) or []
    except Exception:
        return False
    for r in rows:
        if not _is_first_day_title(r.get('title') or ''):
            continue
        d = (r.get('date') or '')[:10]
        if d and d <= today:
            return True
    return False


def _structure_count_30d(db, calendar_id, today_iso):
    """(days_off, other_notable) inside the notice horizon.

    Split, not summed: the copy says "days off", and a first day of
    school or a half day is not one. See DAY_OFF_KINDS.
    """
    start = today_iso[:10]
    end = _add_days(start, NOTICE_HORIZON_DAYS)
    try:
        rows = db.get_school_calendar_events(
            calendar_id, start=start, end=end,
            kinds=sorted(STRUCTURE_KINDS)) or []
    except Exception:
        return 0, 0
    days_off = sum(1 for r in rows if (r.get('kind') or '') in DAY_OFF_KINDS)
    return days_off, len(rows) - days_off


def assurance_lines(db, user_id, today_iso, stamp=False, preview=False):
    """Deterministic copy for the top of the digest. Never model-written.

    Returns a list of plain sentences. Empty when there is no active
    calendar, or when every school is past its one-time announcement
    and no unreported change exists. stamp=True writes announced_at /
    reported_at — live 2.0 send only, never shadows, never previews.

    preview=True (admin oneshot-preview &assurance=1): render the intro
    even when SCHOOL_CALENDAR_ASSURANCE is off and even when school has
    not started. Always stamp=False on that path — stamping spends the
    one-time line forever.
    """
    if preview:
        stamp = False
    try:
        cals = db.list_school_calendars_for_user(user_id) or []
    except Exception as e:
        print('[school-calendar] assurance list failed: %s' % e)
        return []
    lines = []
    for cal in cals:
        if (cal.get('status') or '') != 'active':
            continue
        cal_id = cal.get('id')
        name = (cal.get('school_name') or cal.get('school_key') or '').strip()
        announced = False
        try:
            announced = db.school_calendar_announced(user_id, cal_id)
        except Exception as e:
            print('[school-calendar] announcement read skipped: %s' % e)
        if not announced:
            if not preview:
                if not school_calendar_assurance_enabled():
                    # Hold the intro (and the stamp). Change notices wait
                    # until the first real announcement; that is intentional.
                    continue
                if not school_has_started(db, cal_id, today_iso):
                    continue
            n_off, n_other = _structure_count_30d(db, cal_id, today_iso)
            lines.append(announcement_copy(name, n_off, n_other))
            if stamp:
                try:
                    db.stamp_school_calendar_announcement(user_id, cal_id)
                except Exception as e:
                    print('[school-calendar] announcement stamp skipped: %s' % e)
            continue
        try:
            pending = db.list_unreported_school_calendar_changes(cal_id) or []
        except Exception as e:
            print('[school-calendar] change read skipped: %s' % e)
            pending = []
        if not pending:
            continue
        ids = []
        for ch in pending:
            lines.append(change_copy(name, ch))
            if ch.get('id') is not None:
                ids.append(ch['id'])
        if stamp and ids:
            try:
                db.mark_school_calendar_changes_reported(ids)
            except Exception as e:
                print('[school-calendar] change stamp skipped: %s' % e)
    return lines
