"""Tests for radar_brief (Task R2 — Stage 4 Brief, fast route).

Pure projection renderer: radar items in -> branded HTML email out. TDD —
this file was written before the renderer was implemented. Uses a fixed
`today` everywhere (never the real clock).

Fixed calendar facts used below: 2026-06-10 is a WEDNESDAY, so its week ends
Sunday 2026-06-14. 2026-06-13 is a SATURDAY (week-boundary case).
"""

import uuid
from datetime import date

import pytest

from radar_brief import build_brief


TODAY = date(2026, 6, 10)          # Wednesday
SATURDAY = date(2026, 6, 13)       # week-boundary case


def _item(title, kind='dated', d=None, **kw):
    """Build a radar-item dict in the deserialized DB shape."""
    return {
        'item_id': kw.pop('item_id', uuid.uuid4().hex),
        'kind': kind,
        'title': title,
        'date': d,
        'time': kw.pop('time', None),
        'end_date': kw.pop('end_date', None),
        'kids': kw.pop('kids', ['Jack']),
        'facets': kw.pop('facets', []),
        'status': kw.pop('status', 'active'),
        'status_reason': None,
        'category': kw.pop('category', None),
        'description': kw.pop('description', None),
    }


def _build(items, today=TODAY, **kw):
    return build_brief(items, today, **kw)


# ============ Bucketing ============

class TestBucketing:
    def test_each_section_gets_the_right_dates(self):
        items = [
            _item('Field day', d='2026-06-10'),
            _item('Picture day', d='2026-06-11'),
            _item('Soccer practice', d='2026-06-12'),
            _item('Recital', d='2026-06-14'),          # Sunday = still this week
            _item('Camp first day', d='2026-06-15'),   # Monday = coming up
            _item('Dentist', d='2026-07-02'),
        ]
        out = _build(items)
        counts = out['section_counts']
        assert counts['today'] == 1
        assert counts['tomorrow'] == 1
        assert counts['rest_of_week'] == 2
        assert counts['coming_up'] == 2
        assert counts['on_your_plate'] == 0
        assert counts['hidden'] == 0

    def test_week_boundary_saturday(self):
        # Saturday: tomorrow is Sunday; day-after-tomorrow is past Sunday,
        # so Rest-of-this-week is empty and Monday goes to Coming up.
        items = [
            _item('Sunday brunch', d='2026-06-14'),
            _item('Monday assembly', d='2026-06-15'),
        ]
        out = _build(items, today=SATURDAY)
        counts = out['section_counts']
        assert counts['tomorrow'] == 1
        assert counts['rest_of_week'] == 0
        assert counts['coming_up'] == 1
        assert 'REST OF THIS WEEK' not in out['html']

    def test_coming_up_sorted_by_date(self):
        items = [
            _item('Later thing', d='2026-07-20'),
            _item('Sooner thing', d='2026-06-16'),
            _item('Middle thing', d='2026-06-25'),
        ]
        out = _build(items)
        html = out['html']
        assert html.index('Sooner thing') < html.index('Middle thing') < html.index('Later thing')

    def test_deadline_dated_today_renders_in_today_with_due_label(self):
        out = _build([_item('Sign permission slip', kind='deadline', d='2026-06-10')])
        assert out['section_counts']['today'] == 1
        assert 'DUE WED JUN 10' in out['html']
        assert 'DUE WED JUN 10' in out['text']


# ============ On your plate ============

class TestOnYourPlate:
    def test_dateless_item_lands_on_plate_with_whenever(self):
        out = _build([_item('Order yearbook', kind='dateless')])
        assert out['section_counts']['on_your_plate'] == 1
        assert 'WHENEVER' in out['html']
        assert 'WHENEVER' in out['text']
        assert 'Order yearbook' in out['html']

    def test_overdue_deadline_lands_on_plate_with_overdue_label(self):
        out = _build([_item('Return library books', kind='deadline', d='2026-06-08')])
        assert out['section_counts']['on_your_plate'] == 1
        assert out['section_counts']['today'] == 0
        assert 'OVERDUE · was Jun 8' in out['html']
        assert 'OVERDUE · was Jun 8' in out['text']

    def test_malformed_date_lands_on_plate_never_dropped(self):
        items = [
            _item('Mystery event', kind='dated', d='sometime in June'),
            _item('Mystery deadline', kind='deadline', d='TBD'),
            _item('No date at all', kind='dated', d=None),
        ]
        out = _build(items)
        assert out['section_counts']['on_your_plate'] == 3
        for title in ('Mystery event', 'Mystery deadline', 'No date at all'):
            assert title in out['html']
            assert title in out['text']

    def test_past_dated_event_is_not_resurrected_into_today(self):
        # A past EVENT (not a to-do) is history: it must not show in Today,
        # and it isn't an unfinished to-do so it doesn't go On your plate.
        out = _build([_item('Last week assembly', kind='dated', d='2026-06-03')])
        assert out['section_counts']['today'] == 0
        assert out['section_counts']['on_your_plate'] == 0
        assert 'Last week assembly' not in out['html']


# ============ Status filtering ============

class TestStatusFiltering:
    @pytest.mark.parametrize('status', ['dismissed', 'done', 'hidden'])
    def test_non_active_items_never_render_as_rows(self, status):
        out = _build([
            _item('Visible thing', d='2026-06-10'),
            _item('Invisible thing', d='2026-06-10', status=status),
        ])
        assert 'Visible thing' in out['html']
        assert 'Invisible thing' not in out['html']
        assert 'Invisible thing' not in out['text']

    def test_hidden_count_line(self):
        out = _build([
            _item('A', d='2026-06-10'),
            _item('H1', d='2026-06-10', status='hidden'),
            _item('H2', kind='dateless', status='hidden'),
        ])
        assert out['section_counts']['hidden'] == 2
        assert '2 items hidden' in out['html']
        assert '2 items hidden' in out['text']

    def test_hidden_line_singular(self):
        out = _build([
            _item('A', d='2026-06-10'),
            _item('H1', d='2026-06-10', status='hidden'),
        ])
        assert '1 item hidden' in out['html']

    def test_hidden_line_omitted_when_zero(self):
        out = _build([_item('A', d='2026-06-10')])
        assert 'hidden' not in out['html'].lower()


# ============ Row rendering ============

class TestRowRendering:
    def test_date_time_eyebrow(self):
        out = _build([_item('Swim meet', d='2026-06-11', time='14:00')])
        assert 'THU JUN 11 · 2:00 PM' in out['html']
        assert 'THU JUN 11 · 2:00 PM' in out['text']

    def test_twelve_hour_time_passthrough(self):
        out = _build([_item('Swim meet', d='2026-06-11', time='9:30 AM')])
        assert 'THU JUN 11 · 9:30 AM' in out['html']

    def test_facets_render_in_html_and_text(self):
        facets = [
            {'text': 'Wear team jersey'},
            {'text': 'No siblings'},
            {'text': 'Arrive 10:30', 'obs_id': 'obs-1'},
        ]
        out = _build([_item('Soccer tournament', d='2026-06-12', facets=facets)])
        for f in ('Wear team jersey', 'No siblings', 'Arrive 10:30'):
            assert f in out['html']
            assert f in out['text']

    def test_garbage_facets_skipped_without_crashing(self):
        facets = [{'text': 'Real facet'}, 'not-a-dict', {'no_text_key': 1}, None]
        out = _build([_item('Soccer tournament', d='2026-06-12', facets=facets)])
        assert 'Real facet' in out['html']

    def test_multi_kid_pills_all_render(self):
        out = _build([_item('Family picnic', d='2026-06-12', kids=['Jack', 'Lyla', 'Benny'])])
        for kid in ('Jack', 'Lyla', 'Benny'):
            assert kid in out['html']
            assert kid in out['text']

    def test_category_pill_mapped(self):
        out = _build([_item('Nurse visit', d='2026-06-12', category='medical')])
        assert 'MEDICAL' in out['html']
        assert '#C0392B' in out['html']  # BRAND.md MEDICAL text color

    def test_unmapped_category_gets_no_pill(self):
        out = _build([_item('Schedule change', d='2026-06-12', category='schedule_change')])
        assert 'SCHEDULE_CHANGE' not in out['html']

    def test_description_truncated_at_word_boundary(self):
        desc = ('Bring a labeled water bottle and sunscreen because the kids will be '
                'outside on the field for the entire morning session and the afternoon '
                'rotation includes the obstacle course plus the water balloon toss finale')
        out = _build([_item('Field day', d='2026-06-10', description=desc)])
        assert 'Bring a labeled water bottle' in out['html']
        assert desc not in out['html']  # full text must not appear
        # truncation ends with ellipsis marker and never mid-word
        assert '...' in out['html']
        # the words right after the cut point must not appear
        assert 'finale' not in out['html']

    def test_short_description_untouched(self):
        out = _build([_item('Field day', d='2026-06-10', description='Wear sneakers.')])
        assert 'Wear sneakers.' in out['html']
        assert '...' not in out['text'].split('Wear sneakers.')[1].split('\n')[0]

    def test_html_escapes_user_content(self):
        out = _build([_item('Bake sale <b>fundraiser</b>', d='2026-06-10',
                            description='Cookies & brownies')])
        assert '<b>fundraiser</b>' not in out['html']
        assert '&lt;b&gt;fundraiser&lt;/b&gt;' in out['html']
        assert 'Cookies &amp; brownies' in out['html']


# ============ Sections / chrome ============

class TestSectionsAndChrome:
    def test_empty_sections_omitted_entirely(self):
        out = _build([_item('Only today thing', d='2026-06-10')])
        html = out['html']
        assert 'TODAY' in html
        assert 'TOMORROW' not in html
        assert 'REST OF THIS WEEK' not in html
        assert 'COMING UP' not in html
        assert 'ON YOUR PLATE' not in html

    def test_notice_card_present(self):
        out = _build([_item('A', d='2026-06-10')])
        assert 'preview of the new DailyNest engine' in out['html']
        assert 'Your regular digest arrived separately' in out['html']
        assert 'preview of the new DailyNest engine' in out['text']

    def test_brand_shell(self):
        out = _build([_item('A', d='2026-06-10')], user_first_name='Alix')
        html = out['html']
        assert '#FDF8F3' in html                      # cream page bg
        assert 'Fraunces' in html and 'Nunito' in html
        assert '>Daily</span>' in html and '>Nest</span>' in html  # two-tone wordmark
        assert 'Alix' in html

    def test_empty_radar_still_builds(self):
        out = _build([])
        assert out['subject'].startswith('NEW · ')
        assert out['section_counts']['today'] == 0
        assert out['trimmed'] == 0


# ============ Subject ============

class TestSubject:
    def test_subject_format(self):
        out = _build([], today=TODAY)
        assert out['subject'] == 'NEW · Wednesday preview · Jun 10'

    def test_subject_unique_per_day(self):
        a = _build([], today=date(2026, 6, 10))
        b = _build([], today=date(2026, 6, 11))
        assert a['subject'] != b['subject']
        assert b['subject'] == 'NEW · Thursday preview · Jun 11'

    def test_today_accepts_iso_string(self):
        out = _build([_item('A', d='2026-06-10')], today='2026-06-10')
        assert out['subject'] == 'NEW · Wednesday preview · Jun 10'
        assert out['section_counts']['today'] == 1


# ============ Byte cap ============

class TestByteCap:
    def _bulk(self):
        long_desc = ('A long descriptive sentence about logistics and what to pack and '
                     'when to arrive and which entrance to use for this particular outing ')
        items = [_item('Protected today row', d='2026-06-10', description=long_desc)]
        # enough far-future rows to blow well past 70KB (months stay 7..12)
        for i in range(400):
            mm = 7 + (i % 6)
            dd = (i // 6) % 28 + 1
            items.append(_item(f'Future outing number {i}',
                               d=f'2026-{mm:02d}-{dd:02d}',
                               description=long_desc,
                               facets=[{'text': 'Bring a snack and a water bottle'}]))
        return items

    def test_trims_only_coming_up_and_reports(self):
        out = _build(self._bulk())
        assert out['bytes'] <= 70000
        assert out['bytes'] == len(out['html'].encode('utf-8'))
        assert out['trimmed'] > 0
        assert f"+{out['trimmed']} more further out" in out['html']
        assert f"+{out['trimmed']} more further out" in out['text']
        # protected sections intact
        assert 'Protected today row' in out['html']
        # furthest dates trimmed first: the earliest coming-up row survives
        assert 'Future outing number 0' in out['html']

    def test_no_trim_when_under_cap(self):
        out = _build([_item('A', d='2026-06-10'), _item('B', d='2026-07-01')])
        assert out['trimmed'] == 0
        assert 'more further out' not in out['html']


# ============ House rules ============

class TestHouseRules:
    def test_no_em_dash_anywhere(self):
        # Regression class: em-dashes read as AI to this audience. Scan a
        # maximally rich brief: every section, facets, hidden line, trim line.
        items = [
            _item('Today event', d='2026-06-10', time='14:00', category='school',
                  description='Something happening today with details attached.',
                  facets=[{'text': 'Wear team jersey'}]),
            _item('Tomorrow event', d='2026-06-11'),
            _item('Weekend event', d='2026-06-13'),
            _item('Far event', d='2026-07-04'),
            _item('Overdue task', kind='deadline', d='2026-06-08'),
            _item('Dateless task', kind='dateless'),
            _item('Hidden one', d='2026-06-10', status='hidden'),
        ]
        out = _build(items, user_first_name='Alix', kid_names=['Jack', 'Lyla'])
        for body in (out['html'], out['text'], out['subject']):
            assert '—' not in body, 'em-dash character found'
            assert '&mdash;' not in body, '&mdash; entity found'
            assert '&#8212;' not in body, 'numeric em-dash entity found'

    def test_deterministic_output(self):
        items = [
            _item('B event', d='2026-06-10', item_id='id-b'),
            _item('A event', d='2026-06-10', item_id='id-a'),
            _item('Task', kind='dateless', item_id='id-c'),
        ]
        out1 = _build(list(items), user_first_name='Alix')
        out2 = _build(list(reversed(items)), user_first_name='Alix')
        assert out1 == out2

    def test_return_shape(self):
        out = _build([_item('A', d='2026-06-10')])
        assert set(out.keys()) == {'subject', 'html', 'text', 'section_counts',
                                   'bytes', 'trimmed'}
        assert isinstance(out['section_counts'], dict)
        assert out['bytes'] == len(out['html'].encode('utf-8'))
