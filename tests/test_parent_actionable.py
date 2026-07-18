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

from datetime import date, timedelta

from digest_sender import DigestSender


def _soon(offset_days=3):
    """A near-future date string, relative to today, so render tests that go
    through the past-date filter don't rot as the calendar advances."""
    return (date.today() + timedelta(days=offset_days)).isoformat()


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
        # Fleet ramp 2026-07-19: unset now means ON; gate-off is the explicit
        # kill switch. This test guards the rollback path.
        monkeypatch.setenv('TODO_SURFACE', '0')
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
        soon = _soon()
        return {
            'events': [
                {'title': 'Ramapo Red White and Blue Day', 'date': soon,
                 'child': 'Both', 'source_email_id': 'ev1'},
            ],
            'action_items': [
                {'task': 'Red white and blue themed outfit', 'deadline': soon,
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
        # Fleet ramp 2026-07-19: unset now means ON; gate-off is the explicit
        # kill switch. This test guards the rollback path.
        monkeypatch.setenv('TODO_SURFACE', '0')
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path, email='someone@example.com')  # gate OFF
        html = s._generate_html_v2(self._parsed(), email_count=2)
        assert 'themed outfit' in html.lower()        # dedupe NOT applied


# --------------------------------------------------------------------------- #
# Cap-ordering fix — priority-sort undated to-dos before the UNDATED cap (12)
# --------------------------------------------------------------------------- #

# A >12 set spanning every tier. Softer "other" rows must overflow, not lead.
_MONEY = ['Pay outstanding Ramapo balance of $170', 'Pay the camp invoice',
          'Amount due on the lunch account']
_MEDICAL = ['Submit the OTC medication form', 'Return the health form']
_REGISTRATION = ['Register Jack for ECFS fall classes', 'Enroll Lucie in swim',
                 '3 spots left for Week of Discovery camp']
_FORMS = ['Set up the Ramapo communication portal',
          'Submit the permission to meet bus form', 'Return the camper profile']
_RSVP = ['RSVP to Celina 4th birthday party', 'RSVP to Benny birthday party']
_OTHER = ['Contact the class-parent email if interested',
          'Find a safe place for the summer math packet']


def _undated(task, i, **kw):
    d = {'task': task, 'deadline': '', 'child': 'Jack', 'parent_actionable': 1,
         'source_email_id': f'src-{i}'}
    d.update(kw)
    return d


class TestUndatedPriorityOrdering:
    def test_tier_ordering_money_leads_other_trails(self):
        s = _sender()
        k = s._v2_item_priority
        money = k({'task': 'Pay balance of $170'})
        medical = k({'task': 'Submit the medical form'})
        reg = k({'task': 'Register Jack for classes'})
        forms = k({'task': 'Set up the portal'})
        rsvp = k({'task': 'RSVP to the birthday party'})
        other = k({'task': 'Find a safe place for the packet'})
        # Lower tuple sorts first => strictly ascending across descending tiers.
        assert money < medical < reg < forms < rsvp < other

    def test_allergy_rule_not_matched_as_medical(self):
        s = _sender()
        # "allergy rules" is noise (already dropped); must NOT rank as medical.
        assert s._v2_item_priority({'task': 'Follow bus allergy rules'}) \
            == s._v2_item_priority({'task': 'Something totally unrelated'})

    def test_tiebreak_urgency_then_priority_then_index(self):
        s = _sender()
        # Same tier (all MONEY) — high urgency and priority flag lead, else order.
        assert s._v2_item_priority({'task': 'Pay $5', 'urgency': 'high'}) < \
            s._v2_item_priority({'task': 'Pay $5', 'urgency': 'low'})
        assert s._v2_item_priority({'task': 'Pay $5', 'priority': True}) < \
            s._v2_item_priority({'task': 'Pay $5', 'priority': False})

    def test_sort_and_cap_keeps_high_tiers_drops_softer(self):
        s = _sender()
        tasks = _MONEY + _MEDICAL + _REGISTRATION + _FORMS + _RSVP + _OTHER
        rows = [_undated(t, i) for i, t in enumerate(tasks)]     # 15 rows
        # Reproduce the render-path sort + cap (UNDATED_ACTIONS_CAP = 12).
        ordered = [a for _, a in sorted(
            enumerate(rows),
            key=lambda ia: (s._v2_item_priority(ia[1]), ia[0]))]
        cap = 12
        overflow = max(0, len(ordered) - cap)
        kept = {r['task'] for r in ordered[:cap]}
        assert overflow == 3                                    # 15 - 12
        # All money/medical/registration/forms (11) survive the cap.
        for t in _MONEY + _MEDICAL + _REGISTRATION + _FORMS:
            assert t in kept
        # The two softest "other" rows overflow — never lead.
        for t in _OTHER:
            assert t not in kept
        # Exactly one RSVP fits the last slot (the other overflows).
        assert len([t for t in _RSVP if t in kept]) == 1


class TestUndatedCapThroughRender:
    def _parsed(self, tasks):
        return {
            'events': [],
            'action_items': [_undated(t, i) for i, t in enumerate(tasks)],
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
            'class_life': [],
        }

    def test_gate_on_high_tier_renders_soft_overflows(self, tmp_path, monkeypatch):
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path)          # founder -> gate ON
        tasks = _MONEY + _MEDICAL + _REGISTRATION + _FORMS + _RSVP + _OTHER
        html = s._generate_html_v2(self._parsed(tasks), email_count=1).lower()
        assert 'pay outstanding ramapo balance' in html          # money leads
        assert 'otc medication form' in html                     # medical kept
        assert 'register jack for ecfs fall classes' in html     # registration kept
        assert 'find a safe place' not in html                   # soft overflowed
        assert 'if interested' not in html                       # soft overflowed

    def test_gate_off_unchanged_discards_all(self, tmp_path, monkeypatch):
        # Fleet ramp 2026-07-19: unset now means ON; gate-off is the explicit
        # kill switch. This test guards the rollback path.
        monkeypatch.setenv('TODO_SURFACE', '0')
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _make_sender_with_user(tmp_path, email='someone@example.com')  # gate OFF
        tasks = _MONEY + _MEDICAL + _REGISTRATION
        html_with = s._generate_html_v2(self._parsed(tasks), email_count=1)
        html_without = s._generate_html_v2(
            {'events': [], 'action_items': [], 'schedule_changes': [],
             'items_to_bring': [], 'coming_up': [], 'class_life': []},
            email_count=1)
        assert html_with == html_without              # byte-identical, sort never ran
        assert 'Pay outstanding Ramapo balance' not in html_with
