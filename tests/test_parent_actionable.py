"""TODO_SURFACE — parent_actionable field, strict undated render filter, and the
render-side action-restates-event dedupe.

Founder direction (2026-07-01): the "Ongoing" (undated to-do) surface must show
only the to-dos the PARENT must act on (register/pay/RSVP/submit a form/set up a
portal), and hide the noise (FYIs, notes, shopping, and tasks whose actor is
someone else). The parser now tags each action_item parent_actionable=1/0; the
renderer shows ONLY ==1 (STRICT: NULL/0 hidden) when todo_surface_enabled is on.

All render assertions go through the canonical _generate_html_v2 path.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from digest_sender import DigestSender


# --------------------------------------------------------------------------- #
# Piece 2 — column migration + round-trip through add_action_item / reads
# --------------------------------------------------------------------------- #

class TestColumnRoundTrip:
    def test_actionable_one_persists(self, temp_db):
        iid = temp_db.add_action_item(str(uuid.uuid4()), 'Pay Ramapo balance', 'u1',
                                      parent_actionable=1)
        assert temp_db.get_action_item(iid)['parent_actionable'] == 1

    def test_actionable_zero_persists(self, temp_db):
        iid = temp_db.add_action_item(str(uuid.uuid4()), 'View the thank-you card', 'u1',
                                      parent_actionable=0)
        assert temp_db.get_action_item(iid)['parent_actionable'] == 0

    def test_default_is_null(self, temp_db):
        # Existing callers that never pass the kwarg must still work; column NULL.
        iid = temp_db.add_action_item(str(uuid.uuid4()), 'Legacy task', 'u1')
        assert temp_db.get_action_item(iid)['parent_actionable'] is None

    def test_string_values_normalized(self, temp_db):
        # Parser JSON could arrive as "1"/"0"; both must coerce to ints.
        one = temp_db.add_action_item(str(uuid.uuid4()), 'Register Jack', 'u1',
                                      parent_actionable='1')
        zero = temp_db.add_action_item(str(uuid.uuid4()), 'Browse Knicks merch', 'u1',
                                       parent_actionable='0')
        assert temp_db.get_action_item(one)['parent_actionable'] == 1
        assert temp_db.get_action_item(zero)['parent_actionable'] == 0

    def test_garbage_value_becomes_null(self, temp_db):
        iid = temp_db.add_action_item(str(uuid.uuid4()), 'Weird', 'u1',
                                      parent_actionable='maybe')
        assert temp_db.get_action_item(iid)['parent_actionable'] is None

    def test_read_path_carries_column(self, temp_db):
        # get_open_action_items (SELECT *) must surface the flag on undated rows.
        iid = temp_db.add_action_item(str(uuid.uuid4()), 'Set up Ramapo portal', 'u1',
                                      parent_actionable=1)
        rows = temp_db.get_open_action_items('u1')
        match = [r for r in rows if r.get('item_id') == iid]
        assert match and match[0].get('parent_actionable') == 1


# --------------------------------------------------------------------------- #
# Piece 3 — strict undated render filter through the canonical render
# --------------------------------------------------------------------------- #

def _make_sender_with_user(tmp_path, email='alixgrosbard@gmail.com'):
    from database import Database
    db = Database(db_path=str(tmp_path / 't.db'))
    uid = db.create_user(email, 'g-' + email, 'Test')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._cached_user_email = email
    return s


def _undated_parsed(actions):
    return {
        'events': [], 'action_items': actions, 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [], 'class_life': [],
    }


class TestStrictUndatedFilter:
    def test_gate_on_shows_only_actionable_one(self, tmp_path, monkeypatch):
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path)          # founder -> gate ON
        parsed = _undated_parsed([
            {'task': 'Pay outstanding Ramapo camp balance', 'deadline': '',
             'child': 'Jack', 'parent_actionable': 1, 'source_email_id': 'e1'},
            {'task': 'View the TADA class video', 'deadline': '',
             'child': 'Lucie', 'parent_actionable': 0, 'source_email_id': 'e2'},
            {'task': 'Save Arielle Cooper contact', 'deadline': '',
             'child': 'Jack', 'parent_actionable': None, 'source_email_id': 'e3'},
        ])
        html = s._generate_html_v2(parsed, email_count=3)
        assert 'Pay outstanding Ramapo camp balance' in html      # ==1 shows
        assert 'TADA class video' not in html                     # ==0 hidden
        assert 'Arielle Cooper' not in html                       # NULL hidden

    def test_gate_off_discards_byte_identical(self, tmp_path, monkeypatch):
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path, email='someone@example.com')  # gate OFF
        actions = [
            {'task': 'Pay outstanding Ramapo camp balance', 'deadline': '',
             'child': 'Jack', 'parent_actionable': 1, 'source_email_id': 'e1'},
            {'task': 'View the TADA class video', 'deadline': '',
             'child': 'Lucie', 'parent_actionable': 0, 'source_email_id': 'e2'},
        ]
        html_with = s._generate_html_v2(_undated_parsed(list(actions)), email_count=2)
        html_without = s._generate_html_v2(_undated_parsed([]), email_count=2)
        # Discarded exactly as before: undated actions were the only actions, so
        # the render must be byte-identical to rendering with no actions at all.
        assert html_with == html_without
        assert 'Pay outstanding Ramapo camp balance' not in html_with

    def test_env_kill_switch_off_value_wins_for_founder(self, tmp_path, monkeypatch):
        monkeypatch.setenv('TODO_SURFACE', '0')
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path)          # founder but flag forced OFF
        html = s._generate_html_v2(_undated_parsed([
            {'task': 'Pay outstanding Ramapo camp balance', 'deadline': '',
             'child': 'Jack', 'parent_actionable': 1, 'source_email_id': 'e1'},
        ]), email_count=1)
        assert 'Pay outstanding Ramapo camp balance' not in html


# --------------------------------------------------------------------------- #
# Piece 4 — _v2_suppress_action_restating_event (render-only dedupe)
# --------------------------------------------------------------------------- #

def _sender():
    return DigestSender(None, 'https://dailynest.io', None, user_id=None)


class TestSuppressActionRestatingEvent:
    def _rwb_event(self, child='Jack/Lucie'):
        return {'title': 'Red, White & Blue Day (Theme Day)',
                'date': '2026-07-02', 'child': child}

    def test_rwb_anchor_suppressed(self):
        s = _sender()
        actions = [{'task': 'Red, white, and blue themed outfit',
                    'deadline': '2026-07-02', 'child': 'Lucie'}]
        out = s._v2_suppress_action_restating_event(actions, [self._rwb_event()])
        assert out == []                               # to-do dropped, event wins

    def test_bake_sale_false_positive_guarded(self):
        s = _sender()
        # The action adds a real ask ($5) the event doesn't -> must survive.
        actions = [{'task': 'Bring $5 for the bake sale',
                    'deadline': '2026-07-02', 'child': 'Jack'}]
        events = [{'title': 'Bake Sale', 'date': '2026-07-02', 'child': 'Jack'}]
        out = s._v2_suppress_action_restating_event(actions, events)
        assert len(out) == 1

    def test_different_date_not_suppressed(self):
        s = _sender()
        actions = [{'task': 'Red, white, and blue themed outfit',
                    'deadline': '2026-07-03', 'child': 'Lucie'}]
        out = s._v2_suppress_action_restating_event(actions, [self._rwb_event()])
        assert len(out) == 1

    def test_different_kid_not_suppressed(self):
        s = _sender()
        actions = [{'task': 'Red, white, and blue themed outfit',
                    'deadline': '2026-07-02', 'child': 'Sophia'}]
        event = self._rwb_event(child='Jack')          # no kid overlap with Sophia
        out = s._v2_suppress_action_restating_event(actions, [event])
        assert len(out) == 1

    def test_generic_event_kid_allows_overlap(self):
        s = _sender()
        actions = [{'task': 'Red, white, and blue themed outfit',
                    'deadline': '2026-07-02', 'child': 'Lucie'}]
        event = self._rwb_event(child='Both')          # generic -> overlap ok
        out = s._v2_suppress_action_restating_event(actions, [event])
        assert out == []

    def test_low_signal_action_not_suppressed(self):
        s = _sender()
        # Single significant token ("outfit"/"day" stripped) -> too little to judge.
        actions = [{'task': 'Blue outfit', 'deadline': '2026-07-02', 'child': 'Lucie'}]
        out = s._v2_suppress_action_restating_event(actions, [self._rwb_event()])
        assert len(out) == 1

    def test_money_residual_kept_even_at_high_overlap(self):
        # Red-team break: 0.83 overlap but '$30' is a salient residual the
        # event lacks -> the fee must not be silently dropped.
        s = _sender()
        actions = [{'task': 'Fifth grade moving up ceremony $30',
                    'deadline': '2026-07-02', 'child': 'Jack'}]
        events = [{'title': 'Fifth Grade Moving Up Ceremony',
                   'date': '2026-07-02', 'child': 'Jack'}]
        out = s._v2_suppress_action_restating_event(actions, events)
        assert len(out) == 1                           # '$30' preserved

    def test_time_residual_kept_even_at_high_overlap(self):
        s = _sender()
        actions = [{'task': 'Fifth grade moving up ceremony 9am',
                    'deadline': '2026-07-02', 'child': 'Jack'}]
        events = [{'title': 'Fifth Grade Moving Up Ceremony',
                   'date': '2026-07-02', 'child': 'Jack'}]
        out = s._v2_suppress_action_restating_event(actions, events)
        assert len(out) == 1                           # '9am' preserved

    def test_salient_token_detector(self):
        f = DigestSender._restate_is_salient_token
        assert f('$30') and f('$5')
        assert f('30') and f('9am') and f('3:00pm') and f('15:00')
        assert not f('ceremony') and not f('outfit') and not f('')

    def test_empty_inputs_fail_open(self):
        s = _sender()
        assert s._v2_suppress_action_restating_event([], [self._rwb_event()]) == []
        acts = [{'task': 'x', 'deadline': '2026-07-02', 'child': 'Lucie'}]
        assert s._v2_suppress_action_restating_event(acts, []) == acts


# --------------------------------------------------------------------------- #
# Fix 3 — restate-dedupe wiring proven through the canonical render
# --------------------------------------------------------------------------- #

class TestRestateDedupeThroughRender:
    def _parsed(self):
        return {
            'events': [
                {'title': 'Ramapo Red White and Blue Day', 'date': '2026-07-02',
                 'child': 'Both', 'source_email_id': 'ev1'},
            ],
            'action_items': [
                {'task': 'Red white and blue themed outfit', 'deadline': '2026-07-02',
                 'child': 'Lucie', 'parent_actionable': 1, 'source_email_id': 'ac1'},
            ],
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
            'class_life': [],
        }

    def test_gate_on_founder_applies_dedupe(self, tmp_path, monkeypatch):
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path)          # founder -> gate ON
        html = s._generate_html_v2(self._parsed(), email_count=2)
        assert 'Ramapo' in html                       # event survives
        assert 'themed outfit' not in html.lower()    # restating to-do suppressed

    def test_gate_off_skips_dedupe(self, tmp_path, monkeypatch):
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path, email='someone@example.com')  # gate OFF
        html = s._generate_html_v2(self._parsed(), email_count=2)
        assert 'themed outfit' in html.lower()        # dedupe NOT applied
