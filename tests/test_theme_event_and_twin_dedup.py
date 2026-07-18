"""Founder anchors 2026-07-18 (jpkafenbaum digest):

1. Twin dedup (live): one teacher Remini message emitted BOTH an action
   ("Send Julian to camp with a white t-shirt for tie-dye activity") AND a
   bring row ("White t-shirt for tie-dye activity") — two near-identical
   digest rows. Drop the bring when its content tokens are a subset of a
   same-email action's.

2. Theme-event synthesis (THEME_EVENT_SYNTHESIS, default OFF): "shouldn't it
   say the event 'Tie-Dye Day' with 'send Julian in a white t-shirt' as the
   context??" — mint the theme event from the dated gear task and nest the
   task under it via related_event_title. CONTENT-keyed, not sender-keyed,
   so instructions arriving via Remini/ClassDojo are covered — every prior
   fix keyed on the camp's own sender and missed exactly this.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from claude_parser import (
    dedup_bring_action_twins,
    synthesize_theme_events,
    _theme_title,
)


JP_ACTION = {'task': 'Send Julian to camp with a white t-shirt for tie-dye '
                     'activity',
             'deadline': '2026-07-21', 'child': 'Julian',
             'gmail_id': 'g-remini-1'}
JP_BRING = {'item': 'White t-shirt for tie-dye activity',
            'date_needed': '2026-07-21', 'child': 'Julian',
            'gmail_id': 'g-remini-1'}


class TestTwinDedup:
    def test_jp_anchor_bring_twin_dropped(self):
        parsed = {'action_items': [dict(JP_ACTION)],
                  'items_to_bring': [dict(JP_BRING)]}
        assert dedup_bring_action_twins(parsed) == 1
        assert parsed['items_to_bring'] == []

    def test_different_email_twin_kept(self):
        parsed = {'action_items': [dict(JP_ACTION)],
                  'items_to_bring': [dict(JP_BRING, gmail_id='g-other')]}
        assert dedup_bring_action_twins(parsed) == 0
        assert len(parsed['items_to_bring']) == 1

    def test_distinct_bring_kept(self):
        parsed = {'action_items': [dict(JP_ACTION)],
                  'items_to_bring': [{'item': 'Sunscreen and a towel',
                                      'gmail_id': 'g-remini-1'}]}
        assert dedup_bring_action_twins(parsed) == 0
        assert len(parsed['items_to_bring']) == 1

    def test_short_generic_bring_never_matched(self):
        # <2 content tokens after stopword strip -> never dropped (precision).
        parsed = {'action_items': [dict(JP_ACTION)],
                  'items_to_bring': [{'item': 'Bring a shirt',
                                      'gmail_id': 'g-remini-1'}]}
        assert dedup_bring_action_twins(parsed) == 0


class TestThemeTitle:
    def test_tie_dye(self):
        assert _theme_title('tie-dye') == 'Tie-Dye Day'

    def test_camp_olympics_keeps_name(self):
        assert _theme_title('Camp Olympics') == 'Camp Olympics'

    def test_spirit_day_no_double_day(self):
        assert _theme_title('spirit day') == 'Spirit Day'


class TestThemeSynthesis:
    def test_jp_anchor_mints_tie_dye_event_and_links_task(self):
        parsed = {'action_items': [dict(JP_ACTION)], 'events': []}
        assert synthesize_theme_events(parsed) == 1
        ev = parsed['events'][0]
        assert ev['title'] == 'Tie-Dye Day'
        assert ev['date'] == '2026-07-21'
        assert ev['child'] == 'Julian'
        assert ev['description'] == JP_ACTION['task']
        assert ev['_synthesized_theme_event'] is True
        assert parsed['action_items'][0]['related_event_title'] == 'Tie-Dye Day'

    def test_existing_theme_event_not_duplicated(self):
        parsed = {'action_items': [dict(JP_ACTION)],
                  'events': [{'title': 'Mohawk Tie-Dye Day',
                              'date': '2026-07-21', 'child': 'Julian'}]}
        assert synthesize_theme_events(parsed) == 0
        assert len(parsed['events']) == 1
        # Task still nests under the existing event.
        assert parsed['action_items'][0]['related_event_title'] == \
            'Mohawk Tie-Dye Day'

    def test_undated_task_never_mints(self):
        parsed = {'action_items': [dict(JP_ACTION, deadline='')], 'events': []}
        assert synthesize_theme_events(parsed) == 0

    def test_no_gear_verb_never_mints(self):
        # "Tie-dye photos are up!" names the theme but asks nothing.
        parsed = {'action_items': [{'task': 'Tie-dye photos are posted',
                                    'deadline': '2026-07-21'}], 'events': []}
        assert synthesize_theme_events(parsed) == 0

    def test_plain_task_never_mints(self):
        parsed = {'action_items': [{'task': 'Return the library book',
                                    'deadline': '2026-07-21'}], 'events': []}
        assert synthesize_theme_events(parsed) == 0

    def test_bring_row_mints_but_gets_no_link_field(self):
        parsed = {'items_to_bring': [dict(JP_BRING,
                                          item='Bring a white t-shirt for '
                                               'tie-dye')],
                  'events': []}
        assert synthesize_theme_events(parsed) == 1
        assert 'related_event_title' not in parsed['items_to_bring'][0]


class TestActionRowCalendar:
    def test_dated_action_row_has_calendar_link(self):
        # Founder bug report 2026-07-18: dated to-do rows had no + Calendar
        # while sibling event rows did.
        import datetime, pytz
        from digest_sender import DigestSender
        s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
        s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
            datetime.datetime(2026, 7, 18, 7, 0))
        html = s._v2_render_action_row(
            {'task': 'Send Julian to camp with a white t-shirt',
             'child': 'Julian', 'deadline': '2026-07-21',
             '_action_id': '', 'gmail_id': ''})
        assert '+ Calendar' in html
        assert 'calendar.google.com' in html

    def test_undated_action_row_has_no_calendar_link(self):
        import datetime, pytz
        from digest_sender import DigestSender
        s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
        s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
            datetime.datetime(2026, 7, 18, 7, 0))
        html = s._v2_render_action_row(
            {'task': 'Email the coach back', 'child': 'Julian',
             'deadline': '', '_action_id': '', 'gmail_id': ''})
        assert '+ Calendar' not in html


class TestRenderTimeThemeAttach:
    """The STORED-row half of the tie-dye duplicate (founder, second
    report): parse-time synthesis can't reach rows already in the store, so
    the render-time attach nests a dated gear/theme task under a same-day
    event carrying the same theme token."""

    def _s(self):
        import datetime, pytz
        from digest_sender import DigestSender
        s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
        s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
            datetime.datetime(2026, 7, 18, 7, 0))
        return s

    def test_jp_anchor_task_nests_under_theme_event(self):
        s = self._s()
        actions = [{'task': 'Bring a white t-shirt for tie-dyeing at camp '
                            'or school',
                    'deadline': '2026-07-21', 'child': 'Julian'}]
        events = [{'title': 'Tie-Dye Day at Camp Central',
                   'date': '2026-07-21', 'child': 'Julian'}]
        remaining, evs = s._v2_attach_theme_actions_to_events(actions, events)
        assert remaining == []
        assert len(evs[0]['_attached_actions']) == 1

    def test_different_date_not_attached(self):
        s = self._s()
        actions = [{'task': 'Bring a white t-shirt for tie-dye',
                    'deadline': '2026-07-22', 'child': 'Julian'}]
        events = [{'title': 'Tie-Dye Day', 'date': '2026-07-21',
                   'child': 'Julian'}]
        remaining, _ = s._v2_attach_theme_actions_to_events(actions, events)
        assert len(remaining) == 1

    def test_different_kid_not_attached(self):
        s = self._s()
        actions = [{'task': 'Bring a white t-shirt for tie-dye',
                    'deadline': '2026-07-21', 'child': 'Mason'}]
        events = [{'title': 'Tie-Dye Day', 'date': '2026-07-21',
                   'child': 'Julian'}]
        remaining, _ = s._v2_attach_theme_actions_to_events(actions, events)
        assert len(remaining) == 1

    def test_non_theme_task_untouched(self):
        s = self._s()
        actions = [{'task': 'Return navy-blue Native water shoes to camp',
                    'deadline': '2026-07-21', 'child': 'Julian'}]
        events = [{'title': 'Tie-Dye Day', 'date': '2026-07-21',
                   'child': 'Julian'}]
        remaining, _ = s._v2_attach_theme_actions_to_events(actions, events)
        assert len(remaining) == 1

    def test_multi_kid_event_accepts_member_kid(self):
        s = self._s()
        actions = [{'task': 'Wear green for Camp Olympics',
                    'deadline': '2026-07-21', 'child': 'Mason'}]
        events = [{'title': 'Camp Olympics', 'date': '2026-07-21',
                   'child': 'Mason,Julian'}]
        remaining, evs = s._v2_attach_theme_actions_to_events(actions, events)
        assert remaining == []
        assert len(evs[0]['_attached_actions']) == 1


class TestNewLayoutActionRowCalendar:
    def test_new_variant_dated_row_gets_calendar(self):
        # Founder bug 2026-07-18, reported TWICE: the first fix landed only
        # in the legacy affordance block; the fleet runs the new layout.
        import datetime, pytz
        from digest_sender import DigestSender
        s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
        s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
            datetime.datetime(2026, 7, 18, 7, 0))
        s._render_variant = 'new'
        html = s._v2_render_action_row(
            {'task': 'Send Julian to camp with a white t-shirt',
             'child': 'Julian', 'deadline': '2026-07-21',
             '_action_id': '', 'gmail_id': ''})
        assert '+ Calendar' in html
        assert 'calendar.google.com' in html
