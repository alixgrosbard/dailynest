"""Calendar boilerplate as a WHOLE item (2026-06-12 rebuild, task 3).

Observed: "Add the June 12 event to your calendar" (2:00 PM, Lucie) rendered
as a standalone TOMORROW item in the NEW preview email. When an item's
ENTIRE title is calendar-invite chrome (title_utils.strip_calendar_boilerplate
leaves < 4 chars):

  * NEW engine (resolver): nest it as a facet onto a same-day same-kid dated
    item when one exists; otherwise dismiss recoverably
    (status_reason='calendar_boilerplate'). Never an active standalone item.
  * OLD engine (render): route the row to the existing recoverable
    render-sanity Hidden path — both action rows and event rows.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from digest_sender import DigestSender
from radar_resolver import resolve_run

FOUNDER = 'alixgrosbard@gmail.com'
BOILER_TITLE = 'Add the June 12 event to your calendar'


@pytest.fixture
def user(temp_db):
    temp_db.create_user(FOUNDER, 'g-cal-boiler', 'Alix Grosbard')
    return temp_db.get_user_by_email(FOUNDER)


# ---------------------------------------------------------------------------
# NEW engine (resolver)
# ---------------------------------------------------------------------------

class TestResolverBoilerplateItem:
    def test_nests_onto_same_day_same_kid_dated_item(self, temp_db, user):
        uid = user['id']
        parsed = {'events': [
            {'title': "Daniel's 4th Birthday Party", 'date': '2026-06-12',
             'time': '14:00', 'child': 'Lucie', 'source_email_id': 'em-d1'},
            {'title': BOILER_TITLE, 'date': '2026-06-12', 'time': '14:00',
             'child': 'Lucie', 'source_email_id': 'em-d1'},
        ]}
        summary = resolve_run(temp_db, uid, FOUNDER, parsed, '2026-06-11')
        assert summary['calendar_boilerplate'] == 1
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(active) == 1
        assert active[0]['title'] == "Daniel's 4th Birthday Party"
        # The chrome line lives on as a facet (provenance; the brief's
        # render-side stripper keeps it out of customer-visible output).
        facet_texts = [f.get('text') for f in (active[0]['facets'] or [])]
        assert BOILER_TITLE in facet_texts

    def test_no_home_is_dismissed_recoverably(self, temp_db, user):
        uid = user['id']
        parsed = {'events': [
            {'title': BOILER_TITLE, 'date': '2026-06-12', 'time': '14:00',
             'child': 'Lucie', 'source_email_id': 'em-d1'},
        ]}
        summary = resolve_run(temp_db, uid, FOUNDER, parsed, '2026-06-11')
        assert summary['calendar_boilerplate'] == 1
        assert temp_db.get_radar_items_for_user(uid, status='active') == []
        all_items = temp_db.get_radar_items_for_user(uid)
        assert len(all_items) == 1
        assert all_items[0]['status'] == 'dismissed'
        assert all_items[0]['status_reason'] == 'calendar_boilerplate'

    def test_never_nests_across_kids(self, temp_db, user):
        uid = user['id']
        parsed = {'events': [
            {'title': "Jack's soccer game", 'date': '2026-06-12',
             'child': 'Jack', 'source_email_id': 'em-j1'},
            {'title': BOILER_TITLE, 'date': '2026-06-12',
             'child': 'Lucie', 'source_email_id': 'em-d1'},
        ]}
        resolve_run(temp_db, uid, FOUNDER, parsed, '2026-06-11')
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(active) == 1
        facet_texts = [f.get('text') for f in (active[0]['facets'] or [])]
        assert BOILER_TITLE not in facet_texts
        dismissed = [i for i in temp_db.get_radar_items_for_user(uid)
                     if i['status'] == 'dismissed']
        assert len(dismissed) == 1
        assert dismissed[0]['status_reason'] == 'calendar_boilerplate'


# ---------------------------------------------------------------------------
# OLD engine (render-sanity hide, recoverable)
# ---------------------------------------------------------------------------

def _sender():
    return DigestSender(None, 'https://dailynest.io', None, user_id=None)


class TestOldEngineRenderHide:
    def test_action_row_with_boilerplate_title_is_hidden(self):
        s = _sender()
        actions = [{'task': BOILER_TITLE, 'deadline': '2026-06-12',
                    'child': 'Lucie', '_action_id': 'a-boiler'}]
        html = s._v2_render_sorted_rows(actions, [])
        assert 'to your calendar' not in html
        # Recoverable: folded into the in-memory hidden list (no db here).
        qc = getattr(s, '_qc_hidden', [])
        assert any((x.get('task') or '') == BOILER_TITLE for x in qc)

    def test_event_row_with_boilerplate_title_is_hidden(self):
        s = _sender()
        events = [{'title': BOILER_TITLE, 'date': '2026-06-12',
                   'time': '14:00', 'child': 'Lucie', 'id': 'e-boiler'}]
        html = s._v2_render_sorted_rows([], events)
        assert 'to your calendar' not in html
        qc = getattr(s, '_qc_hidden', [])
        assert any((x.get('title') or '') == BOILER_TITLE for x in qc)

    def test_real_rows_unaffected(self):
        s = _sender()
        actions = [{'task': "Return Daniel's permission slip",
                    'deadline': '2026-06-12', 'child': 'Lucie',
                    '_action_id': 'a-real'}]
        events = [{'title': "Daniel's 4th Birthday Party",
                   'date': '2026-06-12', 'child': 'Lucie', 'id': 'e-real'}]
        html = s._v2_render_sorted_rows(actions, events)
        assert 'permission slip' in html
        assert 'Birthday Party' in html
        assert not getattr(s, '_qc_hidden', [])
