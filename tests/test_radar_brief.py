"""Tests for radar_brief (Task R2 — Stage 4 Brief, fast route).

Pure projection renderer: radar items in -> branded HTML email out. TDD —
this file was written before the renderer was implemented. Uses a fixed
`today` everywhere (never the real clock).

Fixed calendar facts used below: 2026-06-10 is a WEDNESDAY, so its week ends
Sunday 2026-06-14. 2026-06-13 is a SATURDAY (week-boundary case).
"""

import uuid
from datetime import date, datetime, timedelta

import pytest

from radar_brief import build_brief


TODAY = date(2026, 6, 10)          # Wednesday
SATURDAY = date(2026, 6, 13)       # week-boundary case
EVENING = datetime(2026, 6, 10, 21, 15)   # the failed founder send: 9:15 PM
MORNING = datetime(2026, 6, 10, 7, 0)
AFTERNOON = datetime(2026, 6, 10, 13, 30)


def _item(title, kind='dated', d=None, **kw):
    """Build a radar-item dict in the deserialized DB shape. Leftover kwargs
    (e.g. the transient `_source_gmail_id`) ride through onto the dict."""
    it = {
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
    it.update(kw)
    return it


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


# ============ Facet brevity (founder feedback 2026-06-12: "Contexts are too long") ============

# The real shapes from the founder's June-12 NEW email: full tuition-policy
# sentences and the Magnus dropoff/pickup instruction copied verbatim into
# detail lines, each running 150-200 chars.
LONG_TUITION_FACET = (
    'Take no action if you wish to keep the Tuition Refund Plan coverage; '
    'the premium will be added to your fall tuition statement and the '
    'coverage continues automatically for the 2026-27 school year')
LONG_MAGNUS_FACET = (
    "Magnus's session runs Monday through Thursday next week with drop-off "
    'at the 92nd Street entrance no earlier than 8:45 AM and pickup '
    'promptly at 3:30 PM from the same door')


class TestFacetBrevity:
    """Detail/facet lines truncate at ~110 chars on a word boundary; at most
    3 detail lines render per item, with a plain '+N more details' line when
    more exist (plain text only — the row already has its own See email)."""

    def _facets(self, *texts):
        return [{'text': t} for t in texts]

    def test_long_facet_truncated_at_word_boundary(self):
        from radar_brief import FACET_CHAR_LIMIT
        from title_utils import truncate_at_word
        out = _build([_item('Tuition Refund Plan decision', kind='deadline',
                            d='2026-06-14',
                            facets=self._facets(LONG_TUITION_FACET))])
        expected = truncate_at_word(LONG_TUITION_FACET, FACET_CHAR_LIMIT)
        assert len(expected) <= FACET_CHAR_LIMIT
        assert expected.endswith('…')
        assert expected in out['html']
        assert expected in out['text']
        assert LONG_TUITION_FACET not in out['html']
        assert LONG_TUITION_FACET not in out['text']
        # never a dangling mid-word fragment: the tail words after the cut
        # must be gone entirely
        assert 'school year' not in out['html']

    def test_magnus_shape_truncated(self):
        from radar_brief import FACET_CHAR_LIMIT
        out = _build([_item('Magnus chess camp', d='2026-06-15',
                            facets=self._facets(LONG_MAGNUS_FACET))])
        assert LONG_MAGNUS_FACET not in out['html']
        assert "Magnus's session runs Monday through Thursday" in out['html']
        assert 'promptly at 3:30 PM' not in out['html']

    def test_short_facets_untouched(self):
        out = _build([_item('Soccer tournament', d='2026-06-12',
                            facets=self._facets('Wear team jersey',
                                                'No siblings'))])
        assert 'Wear team jersey' in out['html']
        assert 'No siblings' in out['html']
        assert 'more details' not in out['html']
        assert 'more details' not in out['text']

    def test_max_three_facets_then_more_line(self):
        facets = self._facets('Bring a towel', 'Wear the camp shirt',
                              'Pack a nut-free snack', 'Label the water bottle',
                              'Sunscreen before drop-off')
        out = _build([_item('Camp first day', d='2026-06-15', facets=facets)])
        for kept in ('Bring a towel', 'Wear the camp shirt',
                     'Pack a nut-free snack'):
            assert kept in out['html']
            assert kept in out['text']
        for cut in ('Label the water bottle', 'Sunscreen before drop-off'):
            assert cut not in out['html']
            assert cut not in out['text']
        assert '+2 more details' in out['html']
        assert '+2 more details' in out['text']

    def test_exactly_three_facets_no_more_line(self):
        facets = self._facets('Bring a towel', 'Wear the camp shirt',
                              'Pack a nut-free snack')
        out = _build([_item('Camp first day', d='2026-06-15', facets=facets)])
        assert 'more details' not in out['html']
        assert 'more details' not in out['text']

    def test_singular_more_detail(self):
        facets = self._facets('Bring a towel', 'Wear the camp shirt',
                              'Pack a nut-free snack', 'Label the water bottle')
        out = _build([_item('Camp first day', d='2026-06-15', facets=facets)])
        assert '+1 more detail' in out['html']
        assert '+1 more details' not in out['html']

    def test_more_line_is_plain_text_not_a_link(self):
        """The row carries its own See email link; the +N line stays plain."""
        facets = self._facets('Bring a towel', 'Wear the camp shirt',
                              'Pack a nut-free snack', 'Label the water bottle',
                              'Sunscreen before drop-off')
        item = _item('Camp first day', d='2026-06-15', facets=facets)
        item['_source_gmail_id'] = 'gid-camp'
        out = _build([item], user_id='user-1')
        assert '+2 more details' in out['html']
        # plain text: not wrapped in an anchor
        more_chunk = out['html'].split('+2 more details')[1][:40]
        assert '</a>' not in more_chunk
        before_chunk = out['html'].split('+2 more details')[0][-200:]
        assert '<a ' not in before_chunk
        # the row's own See email affordance still renders exactly once
        assert out['html'].count('See email') == 1

    def test_long_tuition_and_magnus_together_stay_capped(self):
        """The founder's real shape: one row carrying several long details
        renders 3 word-bounded short lines + the more-line, nothing else."""
        from radar_brief import FACET_CHAR_LIMIT
        facets = self._facets(
            LONG_TUITION_FACET, LONG_MAGNUS_FACET,
            'Alternatively, mail a check to the business office before the '
            'deadline if you prefer to pay the premium by mail this year',
            'Review your tuition insurance statement and watch the TRP video')
        out = _build([_item('Tuition Refund Plan decision', kind='deadline',
                            d='2026-06-14', facets=facets)])
        assert '+1 more detail' in out['html']
        # every rendered facet line fits the budget (blue sub-line bodies)
        import re as _re
        for m in _re.finditer(r'line-height:1\.45;">([^<]+)</div>',
                              out['html']):
            assert len(m.group(1)) <= FACET_CHAR_LIMIT + 10, m.group(1)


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


# ===== Facet dedup vs rendered items (Failure-3 fix, belt-and-suspenders) =====

class TestFacetDedupAgainstRenderedItems:
    """The brief never renders a facet whose text duplicates the title of
    another rendered item (or its own) — the renderer-side guard for facets
    already persisted before the resolver-side shape guard existed."""

    BUS = ("Be at 79th St and Riverside Dr (NE Corner) at 8:00 AM "
           "for Lucie's bus pickup")

    def test_facet_duplicating_another_rendered_item_skipped(self):
        a = _item(self.BUS, kind='deadline', d='2026-06-12')
        b = _item("Lucie's Mini-Day early dismissal", d='2026-06-12',
                  facets=[{'text': self.BUS}, {'text': 'wear sneakers'}])
        out = _build([a, b])
        # The instruction renders exactly ONCE (as its own row), never again
        # as a nested sub-line of the sibling.
        assert out['html'].count("for Lucie's bus pickup") == 1
        assert out['text'].count("for Lucie's bus pickup") == 1
        # Innocent facets still render.
        assert 'wear sneakers' in out['html']
        assert 'wear sneakers' in out['text']

    def test_facet_near_containing_another_title_skipped(self):
        a = _item(self.BUS, kind='deadline', d='2026-06-12')
        b = _item("Lucie's Mini-Day early dismissal", d='2026-06-12',
                  facets=[{'text': 'Reminder: ' + self.BUS}])
        out = _build([a, b])
        assert out['html'].count("for Lucie's bus pickup") == 1

    def test_facet_equal_to_own_title_skipped(self):
        i = _item('Field day celebration time', d='2026-06-12',
                  facets=[{'text': 'Field day celebration time'},
                          {'text': 'bring water'}])
        out = _build([i])
        assert out['html'].count('Field day celebration time') == 1
        assert 'bring water' in out['html']

    def test_short_title_containment_is_not_a_false_positive(self):
        # 'gear' (short) must not nuke the 'wear Knicks gear' facet.
        a = _item('Gear', d='2026-06-12')
        b = _item('Soccer tournament', d='2026-06-12',
                  facets=[{'text': 'wear Knicks gear'}])
        out = _build([a, b])
        assert 'wear Knicks gear' in out['html']
        assert 'wear Knicks gear' in out['text']

    def test_facets_unaffected_when_no_duplicate(self):
        out = _build([_item('Soccer tournament', d='2026-06-12',
                            facets=[{'text': 'Wear team jersey'},
                                    {'text': 'No siblings'}])])
        assert 'Wear team jersey' in out['html']
        assert 'No siblings' in out['html']


# ============ Time-of-day awareness (Failure-2 fix, 2026-06-10) ============

class TestGreeting:
    """The 9:15 PM founder send said 'Good morning'. Greeting follows the
    caller-passed user-tz `now`; default None keeps the old behavior."""

    def test_evening_greeting_at_915_pm(self):
        out = _build([_item('A', d='2026-06-10')], now=EVENING,
                     user_first_name='Alix')
        assert 'Good evening, Alix.' in out['html']
        assert 'Good evening' in out['text']
        assert 'Good morning' not in out['html']
        assert 'Good morning' not in out['text']

    def test_afternoon_greeting(self):
        out = _build([_item('A', d='2026-06-10')], now=AFTERNOON)
        assert 'Good afternoon' in out['html']

    def test_morning_greeting(self):
        out = _build([_item('A', d='2026-06-10')], now=MORNING)
        assert 'Good morning' in out['html']

    def test_default_no_now_keeps_morning(self):
        out = _build([_item('A', d='2026-06-10')])
        assert 'Good morning' in out['html']

    def test_subject_unchanged_by_now(self):
        out = _build([], now=EVENING)
        assert out['subject'] == 'NEW · Wednesday preview · Jun 10'


class TestEarlierToday:
    """Timed Today items whose time has passed (>=1h grace) move to a muted
    'Earlier today' section at the BOTTOM — never silently dropped, never
    leading the email."""

    def _bus_day(self):
        # The real failed-send shape: bus rows long past at 9:15 PM, one
        # future-timed row, one untimed row.
        return [
            _item('Bus pickup at 79th St and Riverside',
                  d='2026-06-10', time='8:00 AM'),
            _item("Lucie's Mini-Day early move", d='2026-06-10', time='14:50'),
            _item('Evening recital', d='2026-06-10', time='22:00'),
            _item('Untimed today thing', d='2026-06-10'),
        ]

    def test_elapsed_items_are_dropped_not_shelved(self):
        # The digest is forward-looking: nothing in the past shows. Elapsed
        # timed-today items leave Today and are DROPPED (no "Earlier today").
        out = _build(self._bus_day(), now=EVENING)
        assert out['section_counts']['today'] == 2          # recital + untimed
        assert out['section_counts']['elapsed_dropped'] == 2
        assert 'EARLIER TODAY' not in out['html']
        assert 'EARLIER TODAY' not in out['text']
        # The elapsed items render NOWHERE.
        for t in ('Bus pickup at 79th St', "Lucie's Mini-Day early move"):
            assert t not in out['html']
            assert t not in out['text']
        # The still-upcoming + untimed today items stay.
        for t in ('Evening recital', 'Untimed today thing'):
            assert t in out['html']

    def test_future_timed_today_item_stays_in_today(self):
        out = _build([_item('Evening recital', d='2026-06-10', time='22:00')],
                     now=EVENING)
        assert out['section_counts']['today'] == 1
        assert out['section_counts']['elapsed_dropped'] == 0

    def test_one_hour_grace(self):
        items = [
            _item('Just finished pickup at school', d='2026-06-10',
                  time='8:45 PM'),       # 30 min ago at 9:15 -> stays (grace)
            _item('Long done thing', d='2026-06-10', time='7:45 PM'),
        ]                                 # 90 min ago -> dropped
        out = _build(items, now=EVENING)
        assert out['section_counts']['today'] == 1
        assert out['section_counts']['elapsed_dropped'] == 1
        assert 'Long done thing' not in out['text']
        assert 'Just finished pickup at school' in out['text']

    def test_morning_send_unchanged(self):
        out = _build(self._bus_day(), now=MORNING)
        assert out['section_counts']['today'] == 4
        assert out['section_counts']['elapsed_dropped'] == 0

    def test_no_now_means_nothing_dropped(self):
        out = _build(self._bus_day())
        assert out['section_counts']['today'] == 4
        assert out['section_counts'].get('elapsed_dropped', 0) == 0

    def test_untimed_today_item_never_moves(self):
        out = _build([_item('Untimed today thing', d='2026-06-10')],
                     now=EVENING)
        assert out['section_counts']['today'] == 1
        assert out['section_counts']['elapsed_dropped'] == 0

    def test_no_em_dash_in_evening_brief(self):
        out = _build(self._bus_day(), now=EVENING, user_first_name='Alix')
        for body in (out['html'], out['text'], out['subject']):
            assert '—' not in body
            assert '&mdash;' not in body


# ====== Same-day transport grouping (Failure-4 fix, 2026-06-10) ======

class TestTransportGrouping:
    """>=2 same-day transport-shaped Today rows render as ONE compact
    'Today's pickups & drop-offs' group row with time-ordered sub-lines.
    Presentation-layer only: deterministic, Today section only, no cross-day,
    never drops an item."""

    def _transport_day(self):
        return [
            _item('Bus pickup at 79th St and Riverside for Lucie',
                  d='2026-06-10', time='8:00 AM', kids=['Lucie']),
            _item("Be at the NE Corner of 79th and Riverside for Lucie's "
                  'Mini-Day drop-off', kind='deadline', d='2026-06-10',
                  time='2:50 PM', kids=['Lucie']),
            _item('Pickup at gymnastics', d='2026-06-10', time='4:55 PM'),
        ]

    def test_three_transport_items_become_one_group_row(self):
        out = _build(self._transport_day()
                     + [_item('Field day', d='2026-06-10')])
        html = out['html']
        assert html.count("Today&#x27;s pickups") == 1 or \
            html.count("Today's pickups") == 1
        # All three present, ordered by time (8:00 AM, 2:50 PM, 4:55 PM).
        i1 = html.index('Bus pickup at 79th St')
        i2 = html.index('Mini-Day drop-off')
        i3 = html.index('Pickup at gymnastics')
        assert i1 < i2 < i3
        for t in ('8:00 AM', '2:50 PM', '4:55 PM'):
            assert t in html
        # Non-transport row unaffected.
        assert 'Field day' in html
        # Text mirror carries the group too.
        assert "Today's pickups" in out['text']
        for title in ('Bus pickup at 79th St', 'Mini-Day drop-off',
                      'Pickup at gymnastics'):
            assert title in out['text']

    def test_never_drops_any_transport_item(self):
        out = _build(self._transport_day())
        assert out['section_counts']['today'] == 3   # counts are item counts
        for title in ('Bus pickup at 79th St', 'Mini-Day drop-off',
                      'Pickup at gymnastics'):
            assert title in out['html']
            assert title in out['text']

    def test_single_transport_item_renders_normally(self):
        out = _build([self._transport_day()[0]])
        assert "Today's pickups" not in out['text']
        assert 'Bus pickup at 79th St' in out['html']
        assert 'WED JUN 10 · 8:00 AM' in out['html']

    def test_transport_on_other_days_never_grouped(self):
        items = [
            _item('Bus pickup at 79th St', d='2026-06-11', time='8:00 AM'),
            _item('Mini-Day drop-off at school', d='2026-06-11',
                  time='2:50 PM'),
        ]
        out = _build(items)
        assert "Today's pickups" not in out['text']
        assert out['section_counts']['tomorrow'] == 2
        assert 'Bus pickup at 79th St' in out['html']
        assert 'Mini-Day drop-off at school' in out['html']

    def test_non_transport_today_rows_unaffected(self):
        out = _build([_item('Field day', d='2026-06-10'),
                      _item('Picture day', d='2026-06-10')])
        assert "Today's pickups" not in out['text']
        assert 'Field day' in out['html']
        assert 'Picture day' in out['html']

    def test_elapsed_transport_is_dropped_not_grouped(self):
        # 9:15 PM: all three transport rows are long past -> dropped (forward-
        # looking digest), so nothing is left to group.
        out = _build(self._transport_day(), now=EVENING)
        assert out['section_counts']['elapsed_dropped'] == 3
        assert "Today's pickups" not in out['text']

    def test_untimed_transport_sub_line_sorts_last(self):
        items = self._transport_day()[:2] + [
            _item('Drop-off forms at the front office', d='2026-06-10')]
        out = _build(items)
        assert "Today's pickups" in out['text']
        html = out['html']
        assert html.index('Bus pickup at 79th St') \
            < html.index('Mini-Day drop-off') \
            < html.index('Drop-off forms')

    def test_no_em_dash_in_grouped_brief(self):
        out = _build(self._transport_day(), user_first_name='Alix')
        for body in (out['html'], out['text'], out['subject']):
            assert '—' not in body
            assert '&mdash;' not in body

    # -- Pre-ship fix (2026-06-10): grouping must never drop a member's
    # -- description, facets, or See-email link.

    def test_grouped_member_keeps_description_facets_and_see_email(self):
        items = self._transport_day()
        items[0]['description'] = ('Bus leaves promptly from the side '
                                   'entrance; arrive five minutes early')
        items[0]['facets'] = [{'text': 'Bring the blue booster seat'}]
        items[0]['_source_gmail_id'] = 'gid42'
        out = _build(items, user_id='user-1')
        html = out['html']
        assert "Today's pickups" in out['text']      # still grouped
        assert 'Bus leaves promptly' in html
        assert 'Bring the blue booster seat' in html
        assert 'See email' in html
        assert '/email/gid42?u=user-1&amp;t=' in html or \
            '/email/gid42?u=user-1&t=' in html
        # Text mirror carries all three too.
        assert 'Bus leaves promptly' in out['text']
        assert 'Bring the blue booster seat' in out['text']
        assert '/email/gid42' in out['text']

    def test_grouped_member_description_truncates_like_normal_rows(self):
        long_desc = ('arrive early and check in at the desk and sign the '
                     'clipboard before walking around to the side gate ' * 8)
        items = self._transport_day()
        items[0]['description'] = long_desc
        out = _build(items)
        assert ' '.join(long_desc.split()) not in out['html']   # never verbatim
        assert 'arrive early and check in at the desk' in out['html']
        assert '...' in out['html']

    def test_cornerstone_ceremony_is_a_normal_row_not_transport(self):
        # 'Be at ... corner' alone is NOT transport — the old bare regex
        # alternative swallowed this ceremony row into the group.
        items = self._transport_day()[:2] + [
            _item('Be at the corner stone ceremony for the new gym',
                  d='2026-06-10', time='10:00 AM')]
        out = _build(items)
        # The two real transport rows still group...
        assert "Today's pickups" in out['text']
        # ...but the ceremony renders as a normal standalone row with the
        # full coral eyebrow (group sub-lines carry 'time · title' instead).
        assert 'Be at the corner stone ceremony' in out['html']
        assert 'WED JUN 10 · 10:00 AM' in out['html']

    def test_transport_regex_requires_explicit_transport_token(self):
        from radar_brief import _is_transport_row
        assert not _is_transport_row(
            {'item': {'title':
                      'Be at the corner stone ceremony for the new gym'}})
        # 'Be at X for ... bus pickup' still matches via the token.
        assert _is_transport_row(
            {'item': {'title': "Be at the NE Corner of 79th and Riverside "
                               "for Lucie's bus pickup"}})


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


# ====== Byte budget rebalance (R4 fix 3, 2026-06-11) ======

class TestBudgetRebalance:
    """The June-11 preview showed 'COMING UP +59 more further out' — every
    single Coming-up item trimmed — while On your plate ran ~30 unbounded
    WHENEVER rows of camp boilerplate. Rebalance: Coming up gets a protected
    minimum of 8 (the nearest 8 always render), On your plate is hard-capped
    at 12 rows with a '+N more on your plate' signpost (active items rotate
    in as others complete — never lost), and budget trimming goes far-future
    Coming up first, then plate overflow, never Today/Tomorrow/Rest-of-week."""

    FAT = ('A long descriptive sentence about logistics and what to pack '
           'and when to arrive and which entrance to use for this outing ')

    def _plate(self, n, fat=False):
        return [_item(f'Plate task number {i:02d}', kind='dateless',
                      description=(self.FAT if fat else None),
                      facets=([{'text': 'Bring a snack and a water bottle '
                                        'plus a full change of clothes'}]
                              if fat else []))
                for i in range(n)]

    def _coming(self, n, fat=True):
        items = []
        # All within the 60-day display horizon (TODAY=2026-06-10) so this
        # fixture exercises BUDGET trimming in isolation, not the horizon drop.
        base = date(2026, 6, 15)
        for i in range(n):
            day = base + timedelta(days=(i % 50))   # 0..49d out; share days for big n
            items.append(_item(f'Future outing number {i:02d}',
                               d=day.isoformat(),
                               description=(self.FAT if fat else None),
                               facets=[{'text': 'Bring a snack and a water '
                                                'bottle for the trip'}]))
        return items

    def test_plate_hard_capped_at_12_with_signpost(self):
        # Cap applies even when comfortably under the byte budget.
        out = _build(self._plate(15))
        shown = sum(1 for i in range(15)
                    if f'Plate task number {i:02d}' in out['html'])
        assert shown == 12
        assert '+3 more on your plate' in out['html']
        assert '+3 more on your plate' in out['text']
        assert 'rotate in' in out['html']
        # Counts stay full item counts — nothing under-reported.
        assert out['section_counts']['on_your_plate'] == 15

    def test_plate_under_cap_has_no_signpost(self):
        out = _build(self._plate(5))
        assert 'more on your plate' not in out['html']
        for i in range(5):
            assert f'Plate task number {i:02d}' in out['html']

    def test_plate_priority_deadline_first_nearest_deadline(self):
        # Overdue (deadline-carrying) rows render before dateless ones, and
        # the most recently missed deadline leads.
        items = [
            _item('Dateless chore', kind='dateless'),
            _item('Old overdue form', kind='deadline', d='2026-06-01'),
            _item('Fresh overdue form', kind='deadline', d='2026-06-08'),
        ]
        out = _build(items)
        html = out['html']
        assert html.index('Fresh overdue form') < html.index('Old overdue form')
        assert html.index('Old overdue form') < html.index('Dateless chore')

    def test_plate_cap_keeps_deadline_rows_over_dateless(self):
        items = self._plate(12) + [
            _item('Overdue permission slip', kind='deadline', d='2026-06-05')]
        out = _build(items)
        assert 'Overdue permission slip' in out['html']
        assert '+1 more on your plate' in out['html']

    def test_coming_up_protected_minimum_of_8(self, monkeypatch):
        # Squeeze the cap so the old behavior would trim Coming up to zero:
        # the nearest 8 must still render, with the signpost for the rest.
        import radar_brief
        monkeypatch.setattr(radar_brief, 'BYTE_CAP', 12000)
        out = _build(self._coming(40) + [_item('Today thing', d='2026-06-10')])
        for i in range(8):
            assert f'Future outing number {i:02d}' in out['html'], \
                f'protected coming-up row {i} was trimmed'
        assert out['trimmed'] == 32
        assert '+32 more further out' in out['html']
        assert 'Today thing' in out['html']

    def test_budget_trims_coming_up_before_plate(self, monkeypatch):
        import radar_brief
        monkeypatch.setattr(radar_brief, 'BYTE_CAP', 30000)
        out = _build(self._coming(60) + self._plate(12, fat=True))
        assert out['bytes'] <= 30000
        # Plate survived intact (12 rows) because coming-up absorbed the trim.
        for i in range(12):
            assert f'Plate task number {i:02d}' in out['html']
        assert out['trimmed'] > 0

    def test_budget_then_trims_plate_overflow_never_today(self, monkeypatch):
        import radar_brief
        monkeypatch.setattr(radar_brief, 'BYTE_CAP', 18000)
        out = _build(self._coming(40) + self._plate(20, fat=True)
                     + [_item('Protected today row', d='2026-06-10'),
                        _item('Protected tomorrow row', d='2026-06-11')])
        assert out['bytes'] <= 18000
        # Coming up held its protected 8; plate got trimmed under its cap.
        for i in range(8):
            assert f'Future outing number {i:02d}' in out['html']
        plate_shown = sum(1 for i in range(20)
                          if f'Plate task number {i:02d}' in out['html'])
        assert plate_shown < 12
        assert f'+{20 - plate_shown} more on your plate' in out['html']
        # Protected sections are never touched.
        assert 'Protected today row' in out['html']
        assert 'Protected tomorrow row' in out['html']

    def test_oversized_fixture_meets_budget_with_floors(self):
        # The observed shape: ~30 WHENEVER camp-boilerplate rows + a big
        # Coming-up tail, at the real 70KB cap.
        out = _build(self._coming(150) + self._plate(30, fat=True)
                     + [_item('Protected today row', d='2026-06-10')])
        assert out['bytes'] <= 70000
        for i in range(8):
            assert f'Future outing number {i:02d}' in out['html']
        plate_shown = sum(1 for i in range(30)
                          if f'Plate task number {i:02d}' in out['html'])
        assert plate_shown <= 12
        assert f'+{30 - plate_shown} more on your plate' in out['html']
        assert 'Protected today row' in out['html']
        assert 'rotate in' in out['html']

    def test_no_em_dash_in_signposts(self):
        out = _build(self._plate(15))
        assert '—' not in out['html']
        assert '—' not in out['text']


# ====== Item text hygiene (R4 fix 2, 2026-06-11) ======

class TestItemTextHygiene:
    """The June-11 preview rendered 'Jack -- Basketball Lesson at Russell's
    Building' (kid prefix + double hyphen) and an em-dash inside item text.
    The brief's no-em-dash rule must cover ITEM text (titles, descriptions,
    facets), not just template copy; kid prefixes are render noise when the
    kid already has a pill on the row; HTML entities unescape exactly once."""

    def test_kid_prefix_stripped_when_kid_is_pinned(self):
        out = _build([_item("Jack -- Basketball Lesson at Russell's Building",
                            d='2026-06-10', kids=['Jack'])])
        assert "Basketball Lesson at Russell's Building" in out['html']
        assert 'Jack --' not in out['html']
        assert 'Jack --' not in out['text']
        # The kid pill still renders.
        assert '>Jack<' in out['html']

    @pytest.mark.parametrize('sep', [' — ', ' – ', ': '])
    def test_kid_prefix_stripped_for_other_separators(self, sep):
        out = _build([_item(f'Jack{sep}Basketball Lesson',
                            d='2026-06-10', kids=['Jack'])])
        assert 'Basketball Lesson' in out['html']
        assert f'Jack{sep}Basketball' not in out['html']

    def test_non_kid_word_prefix_is_kept(self):
        # 'Note:' leads the title but is not a kid on the row — never strip.
        out = _build([_item('Note: bring an extra snack',
                            d='2026-06-10', kids=['Jack'])])
        assert 'Note: bring an extra snack' in out['html']

    def test_other_kids_name_is_not_stripped(self):
        # The leading word matches no kid PILL on this row: the name stays
        # (the ' -- ' still softens to a comma per the dash house rule).
        out = _build([_item('Russell -- Basketball Lesson',
                            d='2026-06-10', kids=['Jack'])])
        assert 'Russell, Basketball Lesson' in out['text']

    def test_em_dash_in_title_softened(self):
        out = _build([_item('Note: siblings cannot be accommodated — do not '
                            'bring siblings', d='2026-06-10')])
        assert '—' not in out['html']
        assert '—' not in out['text']
        assert 'accommodated, do not bring siblings' in out['html']

    def test_double_hyphen_in_title_softened(self):
        out = _build([_item('Wear sneakers -- no sandals', d='2026-06-10')])
        assert 'Wear sneakers, no sandals' in out['html']

    def test_em_dash_in_description_and_facets_softened(self):
        out = _build([_item('Field day', d='2026-06-10',
                            description='Wear sunscreen — hats required',
                            facets=[{'text': 'Bring water — label the bottle'}])])
        for body in (out['html'], out['text']):
            assert '—' not in body
        assert 'Wear sunscreen, hats required' in out['html']
        assert 'Bring water, label the bottle' in out['html']

    def test_digit_guarded_dash_ranges(self):
        # Em-dash between digits is a range: becomes a plain hyphen, never a
        # comma. Bare en-dash ranges are left alone.
        out = _build([_item('Pickup window 3—5 PM', d='2026-06-10'),
                      _item('Open house 3–5 PM', d='2026-06-10')])
        assert 'Pickup window 3-5 PM' in out['html']
        assert 'Open house 3–5 PM' in out['html']
        assert '—' not in out['html']

    def test_entities_unescaped_once(self):
        out = _build([_item('Benny&#x27;s party', d='2026-06-10',
                            description='RSVP &amp; bring a gift')])
        assert "Benny's party" in out['html']
        assert '&amp;#x27;' not in out['html']        # never double-escaped
        assert "Benny's party" in out['text']
        assert 'RSVP & bring a gift' in out['text']

    def test_mdash_entity_in_item_text_softened(self):
        out = _build([_item('Recital &mdash; arrive early', d='2026-06-10')])
        assert '—' not in out['html']
        assert 'Recital, arrive early' in out['html']

    def test_elapsed_today_row_is_dropped_entirely(self):
        # A timed-today item already past renders nowhere (forward-looking).
        out = _build([_item('Jack -- Morning drop-off — gate B',
                            d='2026-06-10', time='8:00 AM', kids=['Jack'])],
                     now=EVENING)
        assert out['section_counts']['elapsed_dropped'] == 1
        assert 'Morning drop-off' not in out['html']
        assert out['section_counts']['today'] == 0


# ============ House rules ============

class TestHouseRules:
    def test_no_em_dash_anywhere(self):
        # Regression class: em-dashes read as AI to this audience. Scan a
        # maximally rich brief: every section, facets, hidden line, trim line.
        # ITEM text carries em-dashes on purpose (R4 fix 2): the rule covers
        # extracted text end-to-end, not just template copy.
        items = [
            _item('Today event — big one', d='2026-06-10', time='14:00',
                  category='school',
                  description='Something happening today — details attached.',
                  facets=[{'text': 'Wear team jersey — blue'}]),
            _item('Tomorrow event', d='2026-06-11'),
            _item('Weekend event — outdoors', d='2026-06-13'),
            _item('Far event', d='2026-07-04'),
            _item('Overdue task — sign forms', kind='deadline', d='2026-06-08'),
            _item('Dateless task', kind='dateless',
                  description='Whenever you can — no rush'),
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
                                   'bytes', 'trimmed', 'rendered_items'}
        assert isinstance(out['section_counts'], dict)
        assert isinstance(out['rendered_items'], list)
        assert out['bytes'] == len(out['html'].encode('utf-8'))


# ============ Camp-notes collapse (founder preview, 2026-06-11) ============

class TestCampNotesCollapse:
    """Defect B from the founder's June-11 .eml review: generic camp-policy
    boilerplate ('Administer any medication to your camper...') ranked equal
    with real to-dos and drowned On your plate. Dateless note-shaped camp
    lines from one camp-ish source collapse into ONE 'Camp notes: N
    reminders' row (each note an indented full-text sub-line), sorted LAST
    on the shelf, counting toward the plate cap as 1. Real dated/deadline
    camp items never collapse."""

    NOTE_MEDS = ("Administer any medication to your camper according to "
                 "doctor's instructions")
    NOTE_DELAYS = ("Anticipate and plan for potential delays in morning "
                   "pick-up")
    NOTE_OFFICE = ("Call the camp office if you have further questions "
                   "regarding the horseback riding program")

    def _notes(self, src='gm-camp-pkt'):
        return [
            _item(self.NOTE_MEDS, kind='dateless', _source_gmail_id=src),
            _item(self.NOTE_DELAYS, kind='dateless', _source_gmail_id=src),
            _item(self.NOTE_OFFICE, kind='dateless', _source_gmail_id=src),
        ]

    def test_three_real_notes_collapse_to_one_row(self):
        out = _build(self._notes())
        html = out['html']
        assert 'Camp notes: 3 reminders' in html
        # Every note's FULL text survives as a sub-line.
        for note in (self.NOTE_MEDS, self.NOTE_DELAYS, self.NOTE_OFFICE):
            assert note in html.replace('&#x27;', "'")
        assert 'Camp notes: 3 reminders' in out['text']

    def test_collapsed_row_sorts_last_on_the_shelf(self):
        items = self._notes() + [
            _item('Order the class yearbook', kind='dateless')]
        out = _build(items)
        html = out['html']
        assert html.index('Order the class yearbook') < \
            html.index('Camp notes: 3 reminders')

    def test_real_dateless_todo_stays_loose(self):
        # Leads with a one-time action verb, camp context or not: never
        # swept into the notes row.
        items = self._notes() + [
            _item('Pay the camp balance before the first session',
                  kind='dateless', _source_gmail_id='gm-camp-pkt')]
        out = _build(items)
        html = out['html']
        assert 'Camp notes: 3 reminders' in html
        assert 'Pay the camp balance before the first session' in html
        # The real to-do renders BEFORE the collapsed notes row.
        assert html.index('Pay the camp balance') < html.index('Camp notes:')

    def test_dated_camp_item_never_collapses(self):
        items = self._notes() + [
            _item(self.NOTE_MEDS, kind='dated', d='2026-06-12',
                  _source_gmail_id='gm-camp-pkt')]
        out = _build(items)
        assert out['section_counts']['rest_of_week'] == 1
        assert 'Camp notes: 3 reminders' in out['html']

    def test_overdue_deadline_camp_item_never_collapses(self):
        items = self._notes() + [
            _item('Review and return the camp medical form', kind='deadline',
                  d='2026-06-08', _source_gmail_id='gm-camp-pkt')]
        out = _build(items)
        html = out['html']
        assert 'OVERDUE · was Jun 8' in html
        assert 'Camp notes: 3 reminders' in html

    def test_single_note_stays_loose(self):
        out = _build([_item(self.NOTE_MEDS, kind='dateless',
                            _source_gmail_id='gm-camp-pkt')])
        assert 'Camp notes' not in out['html']
        assert self.NOTE_MEDS in out['html'].replace('&#x27;', "'")

    def test_notes_from_different_sources_never_group_without_camp_name(self):
        # The delays note carries NO camp token of its own: it only rides
        # along when it shares the SOURCE with a camp-anchored note.
        items = [
            _item(self.NOTE_MEDS, kind='dateless', _source_gmail_id='gm-1'),
            _item(self.NOTE_DELAYS, kind='dateless', _source_gmail_id='gm-2'),
        ]
        out = _build(items)
        assert 'Camp notes' not in out['html']

    def test_named_camp_appears_in_the_label(self):
        items = [
            _item('Administer sunscreen to your camper at Camp Ramaquois '
                  'every morning', kind='dateless', _source_gmail_id='gm-9'),
            _item('Call the Camp Ramaquois office with any questions',
                  kind='dateless', _source_gmail_id='gm-9'),
        ]
        out = _build(items)
        assert 'Camp notes (Camp Ramaquois): 2 reminders' in out['html']

    def test_group_counts_as_one_toward_plate_cap(self):
        # 11 loose dateless rows + 3 camp notes = 14 items but 12 rows:
        # exactly at the cap, so NO rotate-in signpost.
        items = [_item(f'Loose task number {i} to do', kind='dateless')
                 for i in range(11)] + self._notes()
        out = _build(items)
        assert 'more on your plate' not in out['html']
        assert 'Camp notes: 3 reminders' in out['html']

    def test_members_keep_see_email_links(self, monkeypatch):
        import radar_brief as rb
        monkeypatch.setattr(
            rb, '_signed_source_url',
            lambda item, user_id, base_url:
                f"https://x/{item.get('_source_gmail_id')}"
            if item.get('_source_gmail_id') else '')
        out = _build(self._notes(), user_id='u-1')
        assert out['html'].count('https://x/gm-camp-pkt') == 3

    def test_no_em_dash_in_collapsed_brief(self):
        out = _build(self._notes())
        assert '—' not in out['html'] and '—' not in out['text']


# ============ Brief title quality (founder preview, 2026-06-11) ============

class TestBriefTitleQuality:
    """Defect D: the brief's titles get the same quality pass production
    shipped on 2026-06-11 (digest_sender 6b8d01c) — reusing the pure
    logistics_grouping helpers, never forking the logic. (1) imperative-RSVP
    event titles lead with the party; (2) generic 'Event at <location>'
    titles promote via the description's honoree; (3) emojis stripped from
    every brief title."""

    DALTON_TITLE = ('Event at The Dalton School - Physical Education Center, '
                    '200 E 87th St')
    DALTON_DESC = ("This is Benny's 7th Birthday Party, running 10:30am-12pm "
                   'at the Physical Education Center.')
    RSVP_TITLE = ("RSVP for Daniel's 4th Birthday Party if you haven't "
                  'done so yet')

    def test_dalton_row_reads_as_the_party(self):
        out = _build([_item(self.DALTON_TITLE, d='2026-06-14', kids=[],
                            description=self.DALTON_DESC)])
        html = out['html'].replace('&#x27;', "'")
        assert "Benny's 7th Birthday Party" in html
        assert 'Event at The Dalton School' not in html
        # The venue survives as a sub-line — never lost.
        assert ('At The Dalton School - Physical Education Center, '
                '200 E 87th St') in html

    def test_rsvp_event_title_promotes_to_party_with_nag_facet(self):
        out = _build([_item(self.RSVP_TITLE, d='2026-06-11')])
        html = out['html'].replace('&#x27;', "'")
        assert "Daniel's 4th Birthday Party" in html
        assert "if you haven't done so yet" not in html
        assert "RSVP if you haven't yet" in html
        assert "RSVP if you haven't yet" in out['text'].replace('’', "'")

    def test_rsvp_todo_keeps_task_phrasing(self):
        out = _build([_item(self.RSVP_TITLE, kind='deadline', d='2026-06-11')])
        html = out['html'].replace('&#x27;', "'")
        assert self.RSVP_TITLE in html
        assert "RSVP if you haven't yet" not in html

    def test_nag_facet_not_duplicated_when_already_present(self):
        out = _build([_item(self.RSVP_TITLE, d='2026-06-11',
                            facets=[{'text': "RSVP if you haven't yet"}])])
        html = out['html'].replace('&#x27;', "'")
        assert html.count("RSVP if you haven't yet") == 1

    def test_plain_party_title_untouched(self):
        out = _build([_item("Daniel's 4th Birthday Party", d='2026-06-11')])
        html = out['html'].replace('&#x27;', "'")
        assert "Daniel's 4th Birthday Party" in html
        assert "RSVP if you haven't yet" not in html

    def test_rsvp_without_honoree_party_untouched(self):
        out = _build([_item('RSVP for the field trip by Friday',
                            d='2026-06-12')])
        assert 'RSVP for the field trip by Friday' in out['html']

    def test_generic_title_without_party_description_untouched(self):
        out = _build([_item(self.DALTON_TITLE, d='2026-06-14', kids=[],
                            description='Doors open at 10am.')])
        assert 'Event at The Dalton School' in out['html']

    def test_emoji_stripped_from_titles(self):
        out = _build([
            _item('Classes for 9 Months & Up This Summer! \U0001F60E',
                  d='2026-06-20'),
            _item('Field Day ☀️ is Friday', d='2026-06-12'),
        ])
        for body in (out['html'], out['text']):
            assert '\U0001F60E' not in body
            assert '☀' not in body and '️' not in body
        assert 'Field Day is Friday' in out['html']
        assert 'Classes for 9 Months &amp; Up This Summer!' in out['html']

    def test_emoji_stripped_on_plate_and_deadline_rows(self):
        out = _build([
            _item('Sign the form \U0001F4DD today', kind='deadline',
                  d='2026-06-12'),
            _item('Order spirit wear \U0001F389', kind='dateless'),
        ])
        assert '\U0001F4DD' not in out['html']
        assert '\U0001F389' not in out['html']
        assert 'Sign the form today' in out['html']


class TestDisplayHorizon:
    """Items beyond DISPLAY_HORIZON_DAYS (60) don't render — matches the live
    digest's ~61d cap, so a clean June digest never shows September rows. The
    item stays ACTIVE in the store (horizon is presentation-only)."""

    def test_far_future_items_leave_the_main_sections(self):
        items = [
            _item('Near', d='2026-06-20'),                       # +10  coming up
            _item('Edge in', d='2026-08-09'),                    # +60  coming up
            _item('Camp Walden starts', d='2026-08-25'),         # +76  Later shelf
            _item('Fall deadline', d='2026-09-12', kind='deadline'),  # Later shelf
        ]
        out = _build(items)
        assert out['section_counts']['coming_up'] == 2
        assert out['section_counts']['later'] == 2
        assert 'Edge in' in out['html']

    def test_confirmed_far_future_event_is_NAMED_not_a_bare_integer(self):
        # The UX rule: a registered late-summer camp must never be hidden behind
        # a count. It renders NAMED on the muted Later shelf.
        items = [
            _item('Near', d='2026-06-20'),
            _item('Camp Walden starts', d='2026-08-25'),
        ]
        out = _build(items)
        assert 'LATER' in out['html']
        assert 'Camp Walden starts' in out['html']    # named, not "+1 more"
        assert 'Camp Walden starts' in out['text']

    def test_later_shelf_caps_and_signposts_the_tail(self):
        # nearest LATER_CAP named; the rest fold to "+N more further out".
        items = [_item(f'Far camp {i:02d}', d=f'2026-09-{(i % 28) + 1:02d}')
                 for i in range(10)]
        out = _build(items)
        assert out['section_counts']['later'] == 10
        assert 'more further out' in out['html']        # tail signposted
        # the nearest few are named
        assert 'Far camp 00' in out['html']

    def test_horizon_does_not_touch_dateless_plate(self):
        # Dateless items have no date to compare to the horizon — never dropped.
        items = [_item('Standing todo', kind='dateless')]
        out = _build(items)
        assert out['section_counts']['on_your_plate'] == 1


class TestRenderedItemsProjection:
    """build_brief exposes the NAMED rows the user actually receives, for the
    rendered-vs-rendered scoreboard (not the raw store)."""

    def test_rendered_items_reflect_what_renders(self):
        items = [
            _item('Soccer today', d='2026-06-10'),
            _item('Camp Walden starts', d='2026-08-25'),       # Later shelf (named)
            _item('Standing todo', kind='dateless'),            # on_your_plate
            _item('Bus pickup', d='2026-06-10', time='8:00 AM'),  # elapsed -> dropped
        ]
        out = _build(items, now=EVENING)
        titles = {r['title'] for r in out['rendered_items']}
        assert 'Soccer today' in titles
        assert 'Camp Walden starts' in titles      # named Later row is rendered
        assert 'Standing todo' in titles
        assert 'Bus pickup' not in titles          # elapsed -> not rendered
        # every projected row carries the diff shape
        for r in out['rendered_items']:
            assert set(r) >= {'kid', 'title', 'section', 'kind', 'date'}

    def test_rendered_items_exclude_byte_trimmed_tail(self):
        import radar_brief
        old = radar_brief.BYTE_CAP
        radar_brief.BYTE_CAP = 9000
        try:
            items = [_item(f'Outing {i:02d}', d=f'2026-07-{(i % 28) + 1:02d}',
                           description='x' * 200) for i in range(40)]
            out = _build(items)
            # fewer rendered rows than total items (tail byte-trimmed); the
            # trimmed tail is NOT in rendered_items.
            assert len(out['rendered_items']) < 40
        finally:
            radar_brief.BYTE_CAP = old


class TestSectionOrdering:
    def test_later_shelf_ranks_above_on_your_plate(self):
        # A confirmed DATED commitment (camp in Aug) outranks undated to-dos.
        items = [
            _item('Standing permission slip', kind='dateless'),
            _item('Camp Walden starts', d='2026-08-25'),
        ]
        out = _build(items)
        html = out['html']
        assert 'LATER' in html and 'ON YOUR PLATE' in html
        assert html.index('LATER') < html.index('ON YOUR PLATE')
        # text mirror too
        txt = out['text']
        assert txt.index('LATER') < txt.index('ON YOUR PLATE')
