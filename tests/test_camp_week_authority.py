"""camp_week_authority.py — Aug 1 punch list Fix 2 (allisonrothbart).

Two unhidden pending_events about Hampton Country Day Camp flatly
contradicted each other: a camp-wide weekly newsletter claimed "Week 6
Spirit Day" on Aug 5, while the family's OWN registration/welcome email
(an authoritative, early-known fact) said their first day of camp was
Aug 15 — ten days later. Camp can't be in Week 6 for a family that hasn't
started yet.
"""
import camp_week_authority as cwa


def _anchor(camp="Hampton Country Day Camp", date="2026-08-15",
            event_id="anchor-1", child=None):
    d = {
        'event_id': event_id,
        'title': f'First Day of {camp}',
        'start_time': date,
    }
    if child is not None:
        d['child'] = child
    return d


def _week_item(camp_blob="Hampton Country Day Camp", week=6, date="2026-08-05",
                event_id="week-item-1", child=None):
    d = {
        'event_id': event_id,
        'title': f'Ensure Chloe & Daniel wears Yellow or Blue HCDC t-shirt',
        'description': f'{camp_blob} — Week {week} Spirit Day',
        'start_time': date,
    }
    if child is not None:
        d['child'] = child
    return d


# ------------------------------- flag reader --------------------------------

class TestFlagReader:
    def test_defaults_off(self, monkeypatch):
        monkeypatch.delenv('CAMP_WEEK_AUTHORITY_GUARD_ENABLED', raising=False)
        assert cwa.enabled() is False

    def test_on_when_set(self, monkeypatch):
        monkeypatch.setenv('CAMP_WEEK_AUTHORITY_GUARD_ENABLED', '1')
        assert cwa.enabled() is True


# --------------------------- the reported scenario ---------------------------

class TestRealScenario:
    def test_week_item_before_first_day_is_flagged(self):
        events = [_anchor(), _week_item()]
        hits = cwa.find_contradictions(events)
        assert len(hits) == 1
        assert hits[0]['event_id'] == 'week-item-1'
        assert hits[0]['camp_name'] == 'Hampton Country Day Camp'
        assert hits[0]['anchor_date'] == '2026-08-15'
        assert hits[0]['event_date'] == '2026-08-05'

    def test_anchor_row_itself_never_flagged(self):
        events = [_anchor(), _week_item()]
        hits = cwa.find_contradictions(events)
        flagged_ids = {h['event_id'] for h in hits}
        assert 'anchor-1' not in flagged_ids


# ------------------------------ never over-fires -----------------------------

class TestConservativeScope:
    def test_week_item_after_first_day_is_fine(self):
        # Week 6 dated AFTER the family's own first day -> no contradiction.
        events = [_anchor(date="2026-06-29"),
                  _week_item(date="2026-08-05")]
        assert cwa.find_contradictions(events) == []

    def test_no_anchor_means_no_check_at_all(self):
        events = [_week_item()]
        assert cwa.find_contradictions(events) == []

    def test_different_camp_not_matched(self):
        events = [_anchor(camp="Hampton Country Day Camp"),
                  _week_item(camp_blob="Camp Walden", date="2026-08-05")]
        assert cwa.find_contradictions(events) == []

    def test_ordinary_logistics_with_no_week_claim_untouched(self):
        # Same camp, dated before the anchor, but no week/session assertion ->
        # nothing contradictory to flag (e.g. a pre-camp paperwork reminder).
        events = [_anchor(), {
            'event_id': 'paperwork-1',
            'title': 'Submit Hampton Country Day Camp medical form',
            'start_time': '2026-08-01',
        }]
        assert cwa.find_contradictions(events) == []

    def test_short_camp_name_not_treated_as_anchor(self):
        # A 'First Day of X' title whose camp name compresses under the
        # minimum length guard should not become an anchor (avoids false
        # substring matches on short/generic names).
        events = [_anchor(camp="ABC", date="2026-08-15"),
                  _week_item(camp_blob="ABC Camp", date="2026-08-05")]
        assert cwa.find_contradictions(events) == []

    def test_missing_dates_are_skipped_not_raised(self):
        events = [_anchor(date=""), _week_item(date="")]
        assert cwa.find_contradictions(events) == []

    def test_non_dict_items_are_skipped(self):
        events = [_anchor(), _week_item(), "not-a-dict", None]
        hits = cwa.find_contradictions(events)
        assert len(hits) == 1

    def test_empty_input(self):
        assert cwa.find_contradictions([]) == []
        assert cwa.find_contradictions(None) == []


# --------------------------------- in-session --------------------------------

class TestInSessionPhrasing:
    def test_in_session_phrase_also_flagged(self):
        events = [_anchor(), {
            'event_id': 'in-session-1',
            'title': 'Hampton Country Day Camp is in session',
            'description': 'Please pack a lunch.',
            'start_time': '2026-08-05',
        }]
        hits = cwa.find_contradictions(events)
        assert len(hits) == 1
        assert hits[0]['event_id'] == 'in-session-1'


# ------------------------- SAME-KID scoping (dn-principal) -------------------

class TestSameKidScoping:
    def test_two_kids_different_sessions_same_camp_not_hidden(self):
        """dn-principal repro: Kid A's anchor (Aug 15) must NOT hide Kid B's
        genuinely correct Week 6 reminder (Aug 5) -- Kid B's own session
        actually started earlier. Different kid, same camp name -> no
        comparison, no false positive."""
        events = [
            _anchor(camp="Sunshine Day Camp", date="2026-08-15",
                    event_id="anchor-kid-a", child="Kid A"),
            _week_item(camp_blob="Sunshine Day Camp", week=6,
                       date="2026-08-05", event_id="week-item-kid-b",
                       child="Kid B"),
        ]
        assert cwa.find_contradictions(events) == []

    def test_same_kid_same_camp_still_flagged(self):
        # Sanity check: the SAME kid on both rows still reconciles normally.
        events = [
            _anchor(camp="Sunshine Day Camp", date="2026-08-15",
                    event_id="anchor-kid-a", child="Kid A"),
            _week_item(camp_blob="Sunshine Day Camp", week=6,
                       date="2026-08-05", event_id="week-item-kid-a",
                       child="Kid A"),
        ]
        hits = cwa.find_contradictions(events)
        assert len(hits) == 1
        assert hits[0]['event_id'] == 'week-item-kid-a'

    def test_generic_anchor_vs_specific_kid_candidate_not_compared(self):
        # Anchor is Family/whole-household; candidate names a specific kid ->
        # not the same attribution bucket, so no comparison either direction.
        events = [
            _anchor(camp="Sunshine Day Camp", date="2026-08-15",
                    event_id="anchor-family", child="Family"),
            _week_item(camp_blob="Sunshine Day Camp", week=6,
                       date="2026-08-05", event_id="week-item-kid-a",
                       child="Kid A"),
        ]
        assert cwa.find_contradictions(events) == []

    def test_both_generic_still_reconcile(self):
        # Neither row names a specific kid -> both fall into the generic
        # bucket and still reconcile against each other (today's behavior,
        # unaffected by the same-kid scoping fix).
        events = [
            _anchor(camp="Sunshine Day Camp", date="2026-08-15",
                    event_id="anchor-generic", child="Unknown"),
            _week_item(camp_blob="Sunshine Day Camp", week=6,
                       date="2026-08-05", event_id="week-item-generic",
                       child=""),
        ]
        hits = cwa.find_contradictions(events)
        assert len(hits) == 1
        assert hits[0]['event_id'] == 'week-item-generic'

    def test_three_kid_household_each_kid_scoped_independently(self):
        events = [
            _anchor(camp="Sunshine Day Camp", date="2026-08-15",
                    event_id="anchor-a", child="Kid A"),
            _anchor(camp="Sunshine Day Camp", date="2026-07-01",
                    event_id="anchor-c", child="Kid C"),
            _week_item(camp_blob="Sunshine Day Camp", week=6,
                       date="2026-08-05", event_id="week-item-b",
                       child="Kid B"),  # different kid, no anchor for B -> safe
            _week_item(camp_blob="Sunshine Day Camp", week=2,
                       date="2026-06-20", event_id="week-item-c",
                       child="Kid C"),  # same kid as anchor-c, before it -> flagged
        ]
        hits = cwa.find_contradictions(events)
        flagged_ids = {h['event_id'] for h in hits}
        assert flagged_ids == {'week-item-c'}
