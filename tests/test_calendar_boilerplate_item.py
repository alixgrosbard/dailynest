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

from digest_sender import DigestSender

BOILER_TITLE = 'Add the June 12 event to your calendar'


# ---------------------------------------------------------------------------
# Render-sanity hide (recoverable): a row whose ENTIRE title is calendar-invite
# chrome is routed to the recoverable Hidden path, never rendered standalone.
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
