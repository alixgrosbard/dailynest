"""Tests for radar_resolver (Task R1 — Stage 3 Resolve, fast route).

Cross-RUN entity resolution: today's re-extraction of a known thing attaches
to its existing radar item instead of creating a new row. TDD — this file was
written before the resolver was implemented.
"""

import uuid

import pytest

from radar_resolver import resolve_run, sync_status_from_legacy


TODAY = '2026-06-10'


@pytest.fixture
def user(temp_db):
    return temp_db.create_user("parent@example.com", "g-radar-1", "Parent")


def _event(title, date=None, kid='Jack', source='em1', subject=None, **extra):
    ev = {'title': title, 'date': date, 'child': kid, 'source_email_id': source}
    if subject:
        ev['source_subject'] = subject
    ev.update(extra)
    return ev


def _run(db, user_id, parsed_data, llm_call=None):
    return resolve_run(db, user_id, "parent@example.com", parsed_data,
                       TODAY, llm_call=llm_call)


def _items(db, user_id, status=None):
    return db.get_radar_items_for_user(user_id, status=status)


class TestSamePartyTwoRuns:
    def test_two_runs_one_item_two_observations(self, temp_db, user):
        s1 = _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        s2 = _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em2')]})

        assert s1['items_created'] == 1
        assert s2['items_created'] == 0
        assert s2['items_attached'] == 1

        items = _items(temp_db, user)
        assert len(items) == 1
        item = items[0]
        assert item['kind'] == 'dated'
        assert item['date'] == '2026-06-14'

        obs = temp_db.get_observations_for_user(user)
        assert len(obs) == 2

        links = temp_db.get_obs_links_for_item(item['item_id'])
        assert len(links) == 2
        decisions = {l['decision'] for l in links}
        assert decisions == {'new_item', 'attach'}

    def test_attach_enriches_with_richer_title(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        # Same honoree, same date, richer title -> attaches via honoree key and
        # the longer non-placeholder title wins.
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party at Chelsea Piers",
                   '2026-06-14', source='em2')]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['title'] == "Benny's birthday party at Chelsea Piers"

    def test_attach_fills_missing_time_never_loses_date(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        # Dateless re-mention with a time: date must NOT be cleared, time fills in.
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", None, source='em2', time='10:30')]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['date'] == '2026-06-14'
        assert items[0]['time'] == '10:30'


class TestDateFillIn:
    """Review fix 1: an attach FILLS IN a missing date and upgrades the kind."""

    def test_attach_fills_missing_date_and_upgrades_to_dated(self, temp_db, user):
        # Dateless action-shaped item first ("RSVP for Benny's party"), then a
        # dated event observation about the same honoree.
        _run(temp_db, user, {'action_items': [
            {'task': "RSVP for Benny's party", 'deadline': None,
             'child': 'Jack', 'source_email_id': 'em1'}]})
        items = _items(temp_db, user)
        assert items[0]['kind'] == 'dateless'

        s2 = _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em2')]})
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['date'] == '2026-06-14'
        assert items[0]['kind'] == 'dated'

    def test_attach_fills_deadline_kind_for_action_shaped(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            {'task': "RSVP for Benny's party", 'deadline': None,
             'child': 'Jack', 'source_email_id': 'em1'}]})
        s2 = _run(temp_db, user, {'action_items': [
            {'task': "RSVP for Benny's party", 'deadline': '2026-06-12',
             'child': 'Jack', 'source_email_id': 'em2'}]})
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['date'] == '2026-06-12'
        assert items[0]['kind'] == 'deadline'


class TestHonoreeDateWindow:
    """Review fix 2: honoree-key attaches only into a temporally-plausible item
    (dateless, or dated within 45 days of today)."""

    def test_stale_item_does_not_absorb_far_future_observation(self, temp_db, user):
        resolve_run(temp_db, user, "parent@example.com", {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]},
            '2026-06-10')
        # Six months later: a NEW December party for the same honoree must not
        # be absorbed into the stale June item.
        s2 = resolve_run(temp_db, user, "parent@example.com", {'events': [
            _event("Benny's birthday party", '2026-12-12', source='em2')]},
            '2026-12-01')
        assert s2['items_created'] == 1
        assert s2['items_attached'] == 0
        items = _items(temp_db, user)
        assert len(items) == 2
        assert {i['date'] for i in items} == {'2026-06-14', '2026-12-12'}

    def test_dateless_item_still_matches_on_honoree(self, temp_db, user):
        resolve_run(temp_db, user, "parent@example.com", {'action_items': [
            {'task': "RSVP for Benny's party", 'deadline': None,
             'child': 'Jack', 'source_email_id': 'em1'}]}, '2026-06-10')
        s2 = resolve_run(temp_db, user, "parent@example.com", {'events': [
            _event("Benny's birthday party", '2026-12-12', source='em2')]},
            '2026-12-01')
        assert s2['items_attached'] == 1
        assert len(_items(temp_db, user)) == 1


class TestBringTargetHardening:
    """Review fix 3: brings fold into the BEST candidate (honoree first, then
    title overlap), guarded by distinctive_conflict."""

    def test_bring_facet_lands_on_best_overlap_event(self, temp_db, user):
        s1 = _run(temp_db, user, {'events': [
            _event("Cara's party", '2026-06-16', kid='Jack', source='em1'),
            _event("Tess's party", '2026-06-16', kid='Jack', source='em2'),
        ]})
        assert s1['items_created'] == 2

        s2 = _run(temp_db, user, {'items_to_bring': [
            {'item': 'gift for Tess', 'date_needed': '2026-06-16',
             'child': 'Jack', 'source_email_id': 'em3'}]})
        assert s2['facets_added'] == 1
        items = _items(temp_db, user)
        assert len(items) == 2
        tess = next(i for i in items if 'Tess' in i['title'])
        cara = next(i for i in items if 'Cara' in i['title'])
        assert any('gift for Tess' in (f.get('text') or '')
                   for f in (tess['facets'] or []))
        assert not (cara['facets'] or [])

    def test_bring_with_conflicting_honoree_becomes_standalone(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Cara's party", '2026-06-16', kid='Jack', source='em1')]})
        # Single same-date candidate, but the bring names a DIFFERENT honoree:
        # the guard must block the fold -> standalone item, never a lost one.
        s2 = _run(temp_db, user, {'items_to_bring': [
            {'item': "cupcakes for Gabe's birthday",
             'date_needed': '2026-06-16',
             'child': 'Jack', 'source_email_id': 'em2'}]})
        assert s2['facets_added'] == 0
        assert s2['guard_blocks'] == 1
        assert len(_items(temp_db, user)) == 2


class TestGuard:
    def test_distinctive_honorees_never_attach(self, temp_db, user):
        """Gabe-class: two different kids' parties, same date, high token
        overlap. The guard must block the attach and create a second item."""
        _run(temp_db, user, {'events': [
            _event("Cara's 4th birthday party at Chelsea Piers",
                   '2026-06-14', kid='Family', source='em1')]})
        s2 = _run(temp_db, user, {'events': [
            _event("Tess's 4th birthday party at Chelsea Piers",
                   '2026-06-14', kid='Family', source='em2')]})

        assert s2['guard_blocks'] == 1
        items = _items(temp_db, user)
        assert len(items) == 2
        titles = {i['title'] for i in items}
        assert any('Cara' in t for t in titles)
        assert any('Tess' in t for t in titles)

        # The blocked decision is recorded on the new item's obs_link.
        blocked = [l for i in items
                   for l in temp_db.get_obs_links_for_item(i['item_id'])
                   if l['guard_verdict'] == 'blocked']
        assert len(blocked) == 1
        assert blocked[0]['decision'] == 'new_item'


class TestRescheduleSemantics:
    def test_reschedule_signal_moves_date(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-21', source='em2',
                   subject="Rescheduled: Benny's birthday party moved to June 21")]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['date'] == '2026-06-21'

    def test_no_signal_keeps_first_seen_date(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        s2 = _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-21', source='em2',
                   subject="Reminder: Benny's birthday party")]})
        # Re-scan drift: still ONE item, first-seen date wins.
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['date'] == '2026-06-14'


class TestKinds:
    def test_deadline_action(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            {'task': 'Return permission slip', 'deadline': '2026-06-20',
             'child': 'Jack', 'source_email_id': 'em1'}]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['kind'] == 'deadline'
        assert items[0]['date'] == '2026-06-20'

    def test_dateless_rsvp(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            {'task': 'RSVP to the invitation', 'deadline': None,
             'child': 'Jack', 'source_email_id': 'em1'}]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['kind'] == 'dateless'
        assert items[0]['date'] is None

    def test_dated_event(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em1',
                   activity_type='school')]})
        items = _items(temp_db, user)
        assert items[0]['kind'] == 'dated'
        assert items[0]['category'] == 'school'
        assert items[0]['kids'] == ['Jack']

    def test_schedule_change_category(self, temp_db, user):
        _run(temp_db, user, {'schedule_changes': [
            {'change': 'Early dismissal at 12pm', 'date': '2026-06-12',
             'child': 'Jack', 'source_email_id': 'em1'}]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['category'] == 'schedule_change'
        assert items[0]['kind'] == 'dated'


class TestFacets:
    def test_attached_actions_become_facets_not_items(self, temp_db, user):
        ev = _event("Benny's birthday party", '2026-06-14', source='em1')
        ev['_attached_actions'] = [
            {'task': 'Order cupcakes', 'child': 'Jack', 'source_email_id': 'em1'}]
        s = _run(temp_db, user, {'events': [ev]})

        items = _items(temp_db, user)
        assert len(items) == 1            # NO standalone item for the to-do
        assert s['facets_added'] == 1
        facets = items[0]['facets'] or []
        assert any('Order cupcakes' in (f.get('text') or '') for f in facets)
        # Facet observation carries provenance + a nest link.
        nest = [l for l in temp_db.get_obs_links_for_item(items[0]['item_id'])
                if l['decision'] == 'nest']
        assert len(nest) == 1
        assert facets[0].get('obs_id') == nest[0]['obs_id']

    def test_attached_brings_become_facets(self, temp_db, user):
        ev = _event("Class picnic", '2026-06-16', source='em1')
        ev['_attached_brings'] = ['Blanket and snacks']
        s = _run(temp_db, user, {'events': [ev]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert s['facets_added'] == 1
        facets = items[0]['facets'] or []
        assert any('Blanket and snacks' in (f.get('text') or '') for f in facets)

    def test_items_to_bring_folds_as_facet_on_matching_event(self, temp_db, user):
        s = _run(temp_db, user, {
            'events': [_event('Class picnic', '2026-06-16', source='em1')],
            'items_to_bring': [
                {'item': 'sunscreen', 'date_needed': '2026-06-16',
                 'child': 'Jack', 'source_email_id': 'em1'}],
        })
        items = _items(temp_db, user)
        assert len(items) == 1
        assert s['facets_added'] == 1
        facets = items[0]['facets'] or []
        assert any((f.get('text') or '') == 'Bring: sunscreen' for f in facets)

    def test_items_to_bring_without_match_becomes_dateless_item(self, temp_db, user):
        _run(temp_db, user, {'items_to_bring': [
            {'item': 'rain boots', 'child': 'Jack', 'source_email_id': 'em1'}]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['kind'] == 'dateless'
        assert 'rain boots' in items[0]['title']

    def test_loose_bring_with_date_needed_becomes_dated_item(self, temp_db, user):
        """Review fix 6: a loose bring WITH a date_needed honors the computed
        view kind — dated, not dateless."""
        _run(temp_db, user, {'items_to_bring': [
            {'item': 'rain boots', 'date_needed': '2026-06-17',
             'child': 'Jack', 'source_email_id': 'em1'}]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['kind'] == 'dated'
        assert items[0]['date'] == '2026-06-17'

    def test_resolve_run_twice_is_facet_idempotent(self, temp_db, user):
        """Review fix 7: re-running the same parsed_data adds no duplicate
        facets (facets_added == 0 on run 2, no duplicate facet texts)."""
        def pd():
            ev = _event('Class picnic', '2026-06-16', source='em1')
            ev['_attached_brings'] = ['Blanket and snacks']
            return {
                'events': [ev],
                'items_to_bring': [
                    {'item': 'sunscreen', 'date_needed': '2026-06-16',
                     'child': 'Jack', 'source_email_id': 'em1'}],
            }

        s1 = _run(temp_db, user, pd())
        assert s1['facets_added'] == 2
        s2 = _run(temp_db, user, pd())
        assert s2['facets_added'] == 0
        items = _items(temp_db, user)
        assert len(items) == 1
        texts = [(f.get('text') or '').lower().strip()
                 for f in (items[0]['facets'] or [])]
        assert len(texts) == len(set(texts)) == 2


class TestFacetShapeGuard:
    """Failure-3 fix (2026-06-10): facets are short logistics ('wear Knicks
    gear'), not full timed instructions. A candidate facet whose text carries
    a clock time differing from the parent's, or exceeds ~90 chars, stays a
    STANDALONE item (resolved through the normal path) — never nested, never
    dropped. Real shape: the 8:00 AM bus-pickup instruction nested under the
    2:50 PM Mini-Day drop-off row AND rendered as its own row."""

    BUS = ("Be at 79th St and Riverside Dr (NE Corner) at 8:00 AM "
           "for Lucie's bus pickup")

    def _dropoff_event(self):
        ev = _event("Lucie's Mini-Day drop-off", '2026-06-10', kid='Lucie',
                    source='em1', time='14:50')
        ev['_attached_actions'] = [
            {'task': self.BUS, 'child': 'Lucie', 'source_email_id': 'em1'}]
        return ev

    def test_timed_sibling_instruction_stays_standalone(self, temp_db, user):
        s = _run(temp_db, user, {'events': [self._dropoff_event()]})
        assert s['facets_added'] == 0
        items = _items(temp_db, user)
        assert len(items) == 2
        parent = next(i for i in items if 'drop-off' in i['title'])
        assert not (parent['facets'] or [])
        standalone = next(i for i in items if 'bus pickup' in i['title'])
        assert standalone['title'] == self.BUS

    def test_rejected_facet_standalone_is_idempotent(self, temp_db, user):
        _run(temp_db, user, {'events': [self._dropoff_event()]})
        s2 = _run(temp_db, user, {'events': [self._dropoff_event()]})
        assert s2['facets_added'] == 0
        assert len(_items(temp_db, user)) == 2      # no duplicate on re-run

    def test_short_logistics_still_nest(self, temp_db, user):
        ev = _event('Soccer tournament', '2026-06-12', source='em1')
        ev['_attached_actions'] = [{'task': 'Wear Knicks gear'}]
        s = _run(temp_db, user, {'events': [ev]})
        assert s['facets_added'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1

    def test_facet_matching_parent_time_still_nests(self, temp_db, user):
        ev = _event("Lucie's Mini-Day drop-off", '2026-06-10', kid='Lucie',
                    source='em1', time='14:50')
        ev['_attached_actions'] = [{'task': 'Arrive by 2:50 PM sharp'}]
        s = _run(temp_db, user, {'events': [ev]})
        assert s['facets_added'] == 1
        assert len(_items(temp_db, user)) == 1

    def test_overlong_facet_rejected_even_without_time(self, temp_db, user):
        long_task = ('Pack a full change of clothes plus towels sunscreen '
                     'goggles and a labeled water bottle for the entire '
                     'afternoon swim session')
        ev = _event('Swim meet', '2026-06-12', source='em1', time='10:00')
        ev['_attached_actions'] = [{'task': long_task}]
        s = _run(temp_db, user, {'events': [ev]})
        assert s['facets_added'] == 0
        items = _items(temp_db, user)
        assert len(items) == 2
        assert any(i['title'] == long_task for i in items)

    def test_timed_facet_on_untimed_parent_rejected(self, temp_db, user):
        ev = _event('Gymnastics showcase', '2026-06-12', source='em1')
        ev['_attached_actions'] = [{'task': 'Pickup at 3:15 PM at the gym'}]
        s = _run(temp_db, user, {'events': [ev]})
        assert s['facets_added'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_long_bring_rejected_to_standalone(self, temp_db, user):
        long_bring = ('a fully stocked beach bag with towels sunscreen hats '
                      'water bottles snacks and a complete change of dry '
                      'clothes for after')
        s = _run(temp_db, user, {
            'events': [_event('Beach trip', '2026-06-16', source='em1')],
            'items_to_bring': [
                {'item': long_bring, 'date_needed': '2026-06-16',
                 'child': 'Jack', 'source_email_id': 'em1'}],
        })
        assert s['facets_added'] == 0
        items = _items(temp_db, user)
        assert len(items) == 2
        beach = next(i for i in items if i['title'] == 'Beach trip')
        assert not (beach['facets'] or [])

    def test_timed_attached_bring_rejected(self, temp_db, user):
        ev = _event('Class picnic', '2026-06-16', source='em1', time='12:00')
        ev['_attached_brings'] = ['cupcakes dropped off by 8:30 AM']
        s = _run(temp_db, user, {'events': [ev]})
        assert s['facets_added'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_facet_rejects_counted_in_summary(self, temp_db, user):
        s = _run(temp_db, user, {'events': [self._dropoff_event()]})
        assert s['facet_rejects'] == 1


class TestStatusSync:
    def _seed_paired_item(self, temp_db, user):
        """One radar item fed by two source emails, each with a legacy
        pending_events row the user can dismiss."""
        temp_db.add_pending_event(
            event_id='ev-legacy-1', title="Benny's birthday party",
            start_time='2026-06-14', user_id=user, source_email_id='em1')
        temp_db.add_pending_event(
            event_id='ev-legacy-2', title="Reminder: Benny's birthday party",
            start_time='2026-06-21', user_id=user, source_email_id='em2')
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        _run(temp_db, user, {'events': [
            _event("Reminder: Benny's birthday party", '2026-06-21',
                   source='em2')]})
        items = _items(temp_db, user)
        assert len(items) == 1, "precondition: both runs resolved to one item"
        return items[0]

    def test_sync_marks_dismissed_when_all_sources_dismissed(self, temp_db, user):
        item = self._seed_paired_item(temp_db, user)
        assert temp_db.dismiss_event(user, 'ev-legacy-1')
        assert temp_db.dismiss_event(user, 'ev-legacy-2')

        synced = sync_status_from_legacy(temp_db, user)
        assert synced == 1
        refreshed = temp_db.get_radar_item(item['item_id'])
        assert refreshed['status'] == 'dismissed'
        assert refreshed['status_reason'] == 'legacy_sync'

    def test_sync_keeps_active_when_only_one_source_dismissed(self, temp_db, user):
        item = self._seed_paired_item(temp_db, user)
        assert temp_db.dismiss_event(user, 'ev-legacy-1')

        synced = sync_status_from_legacy(temp_db, user)
        assert synced == 0
        refreshed = temp_db.get_radar_item(item['item_id'])
        assert refreshed['status'] == 'active'

    def test_sync_leaves_unmappable_items_alone(self, temp_db, user):
        # Observation without a source email id: cannot map -> stay active.
        _run(temp_db, user, {'events': [
            {'title': 'Mystery assembly', 'date': '2026-06-19',
             'child': 'Jack'}]})
        synced = sync_status_from_legacy(temp_db, user)
        assert synced == 0
        assert len(_items(temp_db, user, status='active')) == 1

    def test_sync_ignores_nest_links(self, temp_db, user):
        """Review fix 4: facet (nest) observations don't participate in the
        all-retired verdict — an item with one dismissed legacy-mapped event
        observation plus one bring facet still gets dismissed."""
        temp_db.add_pending_event(
            event_id='ev-legacy-1', title='Class picnic',
            start_time='2026-06-16', user_id=user, source_email_id='em1')
        ev = _event('Class picnic', '2026-06-16', source='em1')
        ev['_attached_brings'] = ['sunscreen']
        _run(temp_db, user, {'events': [ev]})

        assert temp_db.dismiss_event(user, 'ev-legacy-1')
        synced = sync_status_from_legacy(temp_db, user)
        assert synced == 1
        assert len(_items(temp_db, user, status='active')) == 0

    def test_sync_done_action_dismisses_item(self, temp_db, user):
        temp_db.add_action_item(
            item_id='ai-legacy-1', task='Return permission slip',
            user_id=user, deadline='2026-06-20', source_email_id='em9')
        _run(temp_db, user, {'action_items': [
            {'task': 'Return permission slip', 'deadline': '2026-06-20',
             'child': 'Jack', 'source_email_id': 'em9'}]})
        temp_db.mark_action_done('ai-legacy-1')
        synced = sync_status_from_legacy(temp_db, user)
        assert synced == 1
        assert len(_items(temp_db, user, status='active')) == 0


class TestLLMFallback:
    def test_llm_not_called_when_deterministic_attach_works(self, temp_db, user):
        calls = []

        def fake_llm(compact):
            calls.append(compact)
            return {'decision': 'new'}

        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]},
            llm_call=fake_llm)
        s2 = _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em2')]},
            llm_call=fake_llm)
        assert calls == []
        assert s2['llm_used'] == 0
        assert s2['items_attached'] == 1

    def test_llm_used_for_ambiguous_and_proposal_applied(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event('Dr. Goldman orthodontist visit', '2026-06-14',
                   source='em1')]})

        calls = []

        def fake_llm(compact):
            calls.append(compact)
            cand = compact['candidates'][0]['id']
            return {'decision': 'attach', 'candidate': cand,
                    'confidence': 0.95}

        # Low title overlap, same kid, within +/-5 days: ambiguous leftover.
        s2 = _run(temp_db, user, {'events': [
            _event('Appointment confirmation', '2026-06-16', source='em2')]},
            llm_call=fake_llm)

        assert len(calls) == 1
        # ID handles only — no DB ids in the compact payload.
        assert all(c['id'].startswith('c_') for c in calls[0]['candidates'])
        assert s2['llm_used'] == 1
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        llm_links = [l for l in temp_db.get_obs_links_for_item(items[0]['item_id'])
                     if l['decided_by'] == 'llm']
        assert len(llm_links) == 1
        assert llm_links[0]['decision'] == 'attach'

    def test_llm_proposal_guard_filtered(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Cara's birthday party", '2026-06-14', kid='Family',
                   source='em1')]})

        def eager_llm(compact):
            return {'decision': 'attach',
                    'candidate': compact['candidates'][0]['id'],
                    'confidence': 0.99}

        s2 = _run(temp_db, user, {'events': [
            _event("Tess's celebration", '2026-06-16', kid='Family',
                   source='em2')]},
            llm_call=eager_llm)

        assert s2['llm_used'] == 1
        assert s2['guard_blocks'] == 1
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_no_llm_means_ambiguous_becomes_new_item(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event('Dr. Goldman orthodontist visit', '2026-06-14',
                   source='em1')]})
        s2 = _run(temp_db, user, {'events': [
            _event('Appointment confirmation', '2026-06-16', source='em2')]})
        assert s2['llm_used'] == 0
        assert s2['items_created'] == 1
        assert len(_items(temp_db, user)) == 2


class TestDefensiveness:
    def test_garbage_items_increment_errors_without_raising(self, temp_db, user):
        s = _run(temp_db, user, {'events': [
            'not even a dict',
            {'date': '2026-06-14'},          # no title
            _event('Valid event', '2026-06-14', source='em1'),
        ]})
        assert s['errors'] == 2
        assert s['items_created'] == 1
        assert len(_items(temp_db, user)) == 1

    def test_non_dict_parsed_data_is_safe(self, temp_db, user):
        s = _run(temp_db, user, None)
        assert s['observations'] == 0
        assert s['items_created'] == 0

    def test_summary_keys_present(self, temp_db, user):
        s = _run(temp_db, user, {})
        for key in ('observations', 'items_created', 'items_attached',
                    'facets_added', 'llm_used', 'guard_blocks',
                    'status_synced', 'errors', 'status'):
            assert key in s


class TestDescription:
    """Review fix 5: radar items carry a description; the resolver stores it
    on create and enriches on attach (longest non-empty wins)."""

    def test_description_stored_on_create(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em1',
                   description='Wear sneakers and sunscreen.')]})
        items = _items(temp_db, user)
        assert items[0]['description'] == 'Wear sneakers and sunscreen.'

    def test_description_enriched_longest_wins(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em1',
                   description='Short note.')]})
        s2 = _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em2',
                   description='Much longer description with full logistics.')]})
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['description'] == \
            'Much longer description with full logistics.'

    def test_description_never_overwritten_by_empty_or_shorter(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em1',
                   description='Keep this rich description around.')]})
        # Attach with NO description: must not clear.
        _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em2')]})
        # Attach with a SHORTER description: must not downgrade.
        _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em3',
                   description='Short.')]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['description'] == 'Keep this rich description around.'


class TestDocRef:
    """Failure-1 fix (2026-06-10): durable-store observations are marked
    doc_ref='store' so provenance distinguishes a fresh parse from a
    store re-ingestion. Default stays 'body'."""

    def test_doc_ref_store_threads_to_observations(self, temp_db, user):
        resolve_run(temp_db, user, "parent@example.com", {'events': [
            _event('Field Day', '2026-06-18', source='em1')]}, TODAY,
            doc_ref='store')
        obs = temp_db.get_observations_for_user(user)
        assert len(obs) == 1
        assert obs[0]['doc_ref'] == 'store'

    def test_doc_ref_store_threads_to_nested_facet_observations(self, temp_db,
                                                                user):
        ev = _event('Class picnic', '2026-06-16', source='em1')
        ev['_attached_brings'] = ['sunscreen']
        resolve_run(temp_db, user, "parent@example.com", {'events': [ev]},
                    TODAY, doc_ref='store')
        obs = temp_db.get_observations_for_user(user)
        assert len(obs) == 2
        assert all(o['doc_ref'] == 'store' for o in obs)

    def test_doc_ref_defaults_to_body(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event('Field Day', '2026-06-18', source='em1')]})
        obs = temp_db.get_observations_for_user(user)
        assert obs[0]['doc_ref'] == 'body'

    def test_store_reingestion_attaches_never_duplicates(self, temp_db, user):
        """The same store row resolved on two consecutive runs (daily re-runs)
        must stay ONE radar item — store extension of the idempotency suite."""
        store = {'events': [
            # coming_up shape: start_time, not date (the known gotcha).
            {'title': "Benny's birthday party",
             'start_time': '2026-06-14 14:00',
             'child': 'Jack', 'source_email_id': 'em-cu1'}]}
        s1 = resolve_run(temp_db, user, "parent@example.com", dict(store),
                         TODAY, doc_ref='store')
        s2 = resolve_run(temp_db, user, "parent@example.com", dict(store),
                         TODAY, doc_ref='store')
        assert s1['items_created'] == 1
        assert s2['items_created'] == 0
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['date'] == '2026-06-14'
        assert items[0]['time'] == '14:00'


class TestDatelessNearDuplicates:
    """R4 fix 4 (2026-06-11): the June-11 preview rendered the SAME dateless
    to-do twice ('Collect student signatures on reprinted thank-you cards for
    class 1S teachers (coordinate at drop-off...)' AND 'Collect student
    signatures on teacher thank-you cards for class 1S' — two source emails).
    Jaccard title overlap missed it (extra detail tokens dilute the union).
    Dateless/deadline to-dos with the same kid now also attach on
    containment-style overlap >= 0.75 after stopword strip; the
    distinctive-conflict guard still splits numbers/honoree differences."""

    LONG = ('Collect student signatures on reprinted thank-you cards for '
            'class 1S teachers (coordinate at drop-off or pickup)')
    SHORT = ('Collect student signatures on teacher thank-you cards for '
             'class 1S')

    def _todo(self, task, kid='Lucie', deadline=None, source='em1'):
        return {'task': task, 'deadline': deadline, 'child': kid,
                'source_email_id': source}

    def test_exact_observed_pair_attaches_richer_text_wins(self, temp_db, user):
        s1 = _run(temp_db, user, {'action_items': [
            self._todo(self.SHORT, source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo(self.LONG, source='em2')]})
        assert s1['items_created'] == 1
        assert s2['items_created'] == 0
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['title'] == self.LONG       # richer text wins
        # Both observations linked to the one item.
        links = temp_db.get_obs_links_for_item(items[0]['item_id'])
        assert len(links) == 2
        assert {l['decision'] for l in links} == {'new_item', 'attach'}

    def test_pair_attaches_in_either_order(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            self._todo(self.LONG, source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo(self.SHORT, source='em2')]})
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['title'] == self.LONG       # never downgraded

    def test_dateless_attaches_to_deadline_twin_and_keeps_date(self, temp_db,
                                                               user):
        _run(temp_db, user, {'action_items': [
            self._todo(self.SHORT, deadline='2026-06-12', source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo(self.LONG, source='em2')]})
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert items[0]['date'] == '2026-06-12'
        assert items[0]['kind'] == 'deadline'

    def test_number_difference_still_splits(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            self._todo('Collect student signatures on thank-you cards for '
                       'class 1S', source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo('Collect student signatures on thank-you cards for '
                       'class 2B', source='em2')]})
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_honoree_difference_still_splits(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            self._todo("Wrap a gift for Benny's party", source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo("Wrap a gift for Gabe's party", source='em2')]})
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_different_kid_never_attaches(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            self._todo(self.SHORT, kid='Lucie', source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo(self.LONG, kid='Jack', source='em2')]})
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_two_dated_deadlines_on_different_days_stay_split(self, temp_db,
                                                              user):
        # Both sides dated, different days: a real deadline difference is a
        # split signal — the fuzzy rule requires a dateless side.
        _run(temp_db, user, {'action_items': [
            self._todo(self.SHORT, deadline='2026-06-12', source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo(self.LONG, deadline='2026-06-20', source='em2')]})
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_low_overlap_todos_stay_split(self, temp_db, user):
        _run(temp_db, user, {'action_items': [
            self._todo('Collect student signatures on thank-you cards',
                       source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo('Return the signed permission slip to school',
                       source='em2')]})
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_tiny_titles_never_fuzzy_match(self, temp_db, user):
        # Fewer than 3 distinctive tokens on the shorter side: too generic
        # to prove identity.
        _run(temp_db, user, {'action_items': [
            self._todo('Sign form', source='em1')]})
        s2 = _run(temp_db, user, {'action_items': [
            self._todo('Sign form tonight ok', source='em2')]})
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2

    def test_events_do_not_get_the_fuzzy_rule(self, temp_db, user):
        # A dateless EVENT pair that clears the containment threshold but
        # not the Jaccard one stays split — the rule is scoped to to-dos
        # (the known subset-title residual documented in the module header).
        _run(temp_db, user, {'events': [
            _event('Spring concert rehearsal in the main auditorium '
                   'building', None, source='em1')]})
        s2 = _run(temp_db, user, {'events': [
            _event('Spring concert rehearsal', None, source='em2')]})
        assert s2['items_attached'] == 0
        assert len(_items(temp_db, user)) == 2


class TestHonoreeConsolidation:
    """R4 fix 1 (2026-06-11): the founder's June-11 preview showed Benny's
    party as FIVE separate radar items — the new engine's copy of the two-bin
    disease. `consolidate_honoree_items` runs at the end of resolve_run and
    folds same-date, same-honoree ACTIVE items under the one true party
    event: absorbed items become full-text facets (provenance kept via nest
    obs links) and are dismissed with status_reason='folded_into:<parent>'
    (recoverable, never deleted)."""

    DAY = '2026-06-11'
    GEAR = "Have child wear Knicks gear to Benny's birthday party"
    VENUE = ("Event at The Dalton School - Physical Education Center, "
             "200 E 87th St")
    VENUE_DESC = ("This is Benny's 7th Birthday Party, running 10:30am-12pm "
                  "at the Physical Education Center.")
    SIBLINGS = ("Note: siblings cannot be accommodated at the party due to "
                "class size constraints")
    REPLY = ("Reply to indicate whether you will use drop-off option for "
             "Benny's birthday party")
    ARRIVE = "Arrive at Benny's birthday party promptly at 10:30am"

    def _five_rows(self):
        """The exact five observed rows. Three share one source email
        (the invite); the venue row carries NO kid and a generic title —
        the honoree only appears in its description."""
        return {
            'events': [
                _event(self.GEAR, self.DAY, kid='Jack', source='em-gear',
                       time='10:30 AM'),
                {'title': self.VENUE, 'date': self.DAY,
                 'source_email_id': 'em-invite',
                 'description': self.VENUE_DESC},
                {'title': self.SIBLINGS, 'date': self.DAY,
                 'source_email_id': 'em-invite'},
                _event(self.ARRIVE, self.DAY, kid='Jack', source='em-arrive'),
            ],
            'action_items': [
                {'task': self.REPLY, 'deadline': self.DAY, 'child': 'Jack',
                 'source_email_id': 'em-invite'}],
        }

    def _seed(self, db, user, title, date=DAY, kid=None, source=None,
              desc=None, kind='dated', time=None):
        """Seed one radar item with a provenance observation + link, the
        shape the consolidation pass reads."""
        item_id = uuid.uuid4().hex
        db.add_radar_item(item_id=item_id, user_id=user, kind=kind,
                          title=title, date=date, time=time,
                          kids=[kid] if kid else None, description=desc)
        obs_id = uuid.uuid4().hex
        db.add_observation(obs_id=obs_id, user_id=user,
                           source_email_id=source, doc_ref='body',
                           extracted={'title': title}, spans=None,
                           parse_version=1)
        db.add_obs_link(link_id=uuid.uuid4().hex, obs_id=obs_id,
                        item_id=item_id, decision='new_item', confidence=1.0,
                        decided_by='deterministic', guard_verdict=None)
        return item_id

    def _active_snapshot(self, db, user):
        out = []
        for it in _items(db, user, status='active'):
            out.append((it['title'], it['date'], tuple(it['kids'] or []),
                        tuple(sorted((f.get('text') or '')
                                     for f in (it['facets'] or [])))))
        return sorted(out)

    # ---- end-to-end through resolve_run ----

    def test_five_rows_consolidate_to_one_active_item(self, temp_db, user):
        s = _run(temp_db, user, self._five_rows())
        assert s['honoree_folds'] == 1
        assert s['honoree_absorbed'] == 3

        active = _items(temp_db, user, status='active')
        assert len(active) == 1
        parent = active[0]
        # Generic "Event at <location>" title promoted from the description.
        assert parent['title'] == "Benny's 7th Birthday Party"
        assert parent['date'] == self.DAY
        assert parent['kids'] == ['Jack']          # union of member kids
        texts = ' || '.join((f.get('text') or '')
                            for f in (parent['facets'] or []))
        assert 'Knicks gear' in texts
        assert 'siblings cannot be accommodated' in texts
        assert 'drop-off option' in texts

        # Provenance: all five observations exist; absorbed items are
        # dismissed-but-recoverable, never deleted.
        assert len(temp_db.get_observations_for_user(user)) == 5
        dismissed = _items(temp_db, user, status='dismissed')
        assert len(dismissed) == 3
        assert all(d['status_reason'] == f"folded_into:{parent['item_id']}"
                   for d in dismissed)

    def test_facets_keep_provenance_nest_links(self, temp_db, user):
        _run(temp_db, user, self._five_rows())
        parent = _items(temp_db, user, status='active')[0]
        links = temp_db.get_obs_links_for_item(parent['item_id'])
        nest_obs = {l['obs_id'] for l in links if l['decision'] == 'nest'}
        for f in parent['facets'] or []:
            assert f.get('obs_id') in nest_obs

    def test_rerun_is_stable(self, temp_db, user):
        """Daily re-resolution of the same rows (the store re-ingest loop)
        must not regress the consolidated state: still one active item, the
        promoted title survives (an instruction-shaped re-extraction never
        clobbers it), facet texts never duplicate."""
        _run(temp_db, user, self._five_rows())
        snap1 = self._active_snapshot(temp_db, user)
        s2 = _run(temp_db, user, self._five_rows())
        snap2 = self._active_snapshot(temp_db, user)
        assert snap2 == snap1
        assert len(_items(temp_db, user, status='active')) == 1
        # And a third run for good measure.
        _run(temp_db, user, self._five_rows())
        assert self._active_snapshot(temp_db, user) == snap1

    # ---- direct consolidation-pass tests (seeded store) ----

    def test_seeded_five_items_fold_under_the_party_parent(self, temp_db, user):
        from radar_resolver import consolidate_honoree_items
        self._seed(temp_db, user, self.GEAR, kid='Jack', source='em-gear')
        venue_id = self._seed(temp_db, user, self.VENUE, source='em-invite',
                              desc=self.VENUE_DESC)
        self._seed(temp_db, user, self.SIBLINGS, source='em-invite')
        self._seed(temp_db, user, self.REPLY, kid='Jack', source='em-invite',
                   kind='deadline')
        self._seed(temp_db, user, self.ARRIVE, kid='Jack', source='em-arrive')

        folds, absorbed = consolidate_honoree_items(temp_db, user, TODAY)
        assert folds == 1
        assert absorbed == 4
        active = _items(temp_db, user, status='active')
        assert len(active) == 1
        assert active[0]['item_id'] == venue_id
        assert active[0]['title'] == "Benny's 7th Birthday Party"
        assert active[0]['kids'] == ['Jack']
        facet_texts = {(f.get('text') or '') for f in active[0]['facets']}
        assert facet_texts == {self.GEAR, self.SIBLINGS, self.REPLY,
                               self.ARRIVE}

    def test_consolidation_is_idempotent(self, temp_db, user):
        from radar_resolver import consolidate_honoree_items
        self._seed(temp_db, user, self.GEAR, kid='Jack', source='em-gear')
        self._seed(temp_db, user, self.VENUE, source='em-invite',
                   desc=self.VENUE_DESC)
        consolidate_honoree_items(temp_db, user, TODAY)
        snap = self._active_snapshot(temp_db, user)
        folds, absorbed = consolidate_honoree_items(temp_db, user, TODAY)
        assert (folds, absorbed) == (0, 0)
        assert self._active_snapshot(temp_db, user) == snap

    def test_conflicting_number_member_stays_standalone(self, temp_db, user):
        """reconcile_guard.distinctive_conflict (clock-times stripped) runs
        between the parent and every keyed member: a '2 gifts' instruction
        vs the '7th' birthday party splits on numbers and never folds. The
        party's own clock time (10:30am) must NOT read as a number conflict."""
        from radar_resolver import consolidate_honoree_items
        self._seed(temp_db, user, self.VENUE, source='em-invite',
                   desc=self.VENUE_DESC)
        self._seed(temp_db, user,
                   "Drop off 2 wrapped gifts at Benny's birthday party",
                   kid='Jack', source='em-gifts')
        self._seed(temp_db, user, self.ARRIVE, kid='Jack', source='em-arrive')

        consolidate_honoree_items(temp_db, user, TODAY)
        active = _items(temp_db, user, status='active')
        titles = {i['title'] for i in active}
        assert any('2 wrapped gifts' in t for t in titles)   # guard held
        assert len(active) == 2                              # ARRIVE folded

    def test_different_day_same_honoree_never_folds(self, temp_db, user):
        from radar_resolver import consolidate_honoree_items
        self._seed(temp_db, user, self.VENUE, source='em-invite',
                   desc=self.VENUE_DESC)
        self._seed(temp_db, user, self.ARRIVE, date='2026-06-12',
                   kid='Jack', source='em-arrive')
        folds, absorbed = consolidate_honoree_items(temp_db, user, TODAY)
        assert (folds, absorbed) == (0, 0)
        assert len(_items(temp_db, user, status='active')) == 2

    def test_keyless_row_from_other_email_never_folds(self, temp_db, user):
        from radar_resolver import consolidate_honoree_items
        self._seed(temp_db, user, self.VENUE, source='em-invite',
                   desc=self.VENUE_DESC)
        self._seed(temp_db, user, self.SIBLINGS, source='em-OTHER')
        folds, absorbed = consolidate_honoree_items(temp_db, user, TODAY)
        assert (folds, absorbed) == (0, 0)
        assert len(_items(temp_db, user, status='active')) == 2

    def test_different_honorees_never_share_a_fold(self, temp_db, user):
        from radar_resolver import consolidate_honoree_items
        self._seed(temp_db, user, self.VENUE, source='em-invite',
                   desc=self.VENUE_DESC)
        self._seed(temp_db, user, self.ARRIVE, kid='Jack', source='em-arrive')
        gabe_id = self._seed(temp_db, user, "Gabe's birthday party",
                             kid='Lyla', source='em-gabe')
        consolidate_honoree_items(temp_db, user, TODAY)
        active = {i['item_id'] for i in _items(temp_db, user, status='active')}
        assert gabe_id in active                  # Gabe untouched
        assert len(active) == 2                   # ARRIVE folded into Benny's

    def test_no_party_parent_means_no_fold(self, temp_db, user):
        """Logistics-only buckets (no row IS the party) stay as-is — the
        pass never invents a parent."""
        from radar_resolver import consolidate_honoree_items
        self._seed(temp_db, user, self.GEAR, kid='Jack', source='em-gear')
        self._seed(temp_db, user, self.ARRIVE, kid='Jack', source='em-arrive')
        folds, absorbed = consolidate_honoree_items(temp_db, user, TODAY)
        assert (folds, absorbed) == (0, 0)


class TestEventDeadlineFold:
    """June-11 founder preview defect A: the parser double-emits ONE RSVP as
    BOTH a dated event and a deadline to-do from the same email, and
    _kind_compatible (correctly) blocks event<->deadline attach — so the pair
    renders twice forever. `consolidate_event_deadline_twins` runs post-
    resolution: same source email + same date + high containment title
    overlap + one dated/one deadline -> the DEADLINE folds into the dated
    event as a facet ('RSVP by Sun Jun 14'), dismissed recoverably."""

    DAY = '2026-06-14'                      # a Sunday
    EVENT = ("RSVP for Preview Day on June 14th using the Preview Day link "
             "(for first year campers only)")
    DEADLINE = "RSVP for Camp Ramaquois Preview Day on June 14th"

    def _pair(self, event_source='em-ramaquois', deadline_source='em-ramaquois',
              event_kid='Jack', deadline_kid='Jack', deadline_day=DAY):
        return {
            'events': [_event(self.EVENT, self.DAY, kid=event_kid,
                              source=event_source, time='10:45 AM')],
            'action_items': [
                {'task': self.DEADLINE, 'deadline': deadline_day,
                 'child': deadline_kid, 'source_email_id': deadline_source}],
        }

    def test_exact_observed_pair_folds_deadline_into_event(self, temp_db, user):
        s = _run(temp_db, user, self._pair())
        assert s['deadline_folds'] == 1

        active = _items(temp_db, user, status='active')
        assert len(active) == 1
        parent = active[0]
        assert parent['kind'] == 'dated'
        assert parent['title'] == self.EVENT
        assert parent['date'] == self.DAY
        texts = [(f.get('text') or '') for f in (parent['facets'] or [])]
        assert 'RSVP by Sun Jun 14' in texts

        dismissed = _items(temp_db, user, status='dismissed')
        assert len(dismissed) == 1
        assert dismissed[0]['title'] == self.DEADLINE
        assert dismissed[0]['status_reason'] == \
            f"folded_into:{parent['item_id']}"

    def test_fold_keeps_provenance_nest_link(self, temp_db, user):
        _run(temp_db, user, self._pair())
        parent = _items(temp_db, user, status='active')[0]
        links = temp_db.get_obs_links_for_item(parent['item_id'])
        nest = [l for l in links if l['decision'] == 'nest']
        assert len(nest) == 1
        facet_obs = {f.get('obs_id') for f in (parent['facets'] or [])}
        assert nest[0]['obs_id'] in facet_obs

    def test_different_source_email_never_folds(self, temp_db, user):
        s = _run(temp_db, user, self._pair(deadline_source='em-OTHER'))
        assert s['deadline_folds'] == 0
        assert len(_items(temp_db, user, status='active')) == 2

    def test_different_date_never_folds(self, temp_db, user):
        s = _run(temp_db, user, self._pair(deadline_day='2026-06-12'))
        assert s['deadline_folds'] == 0
        assert len(_items(temp_db, user, status='active')) == 2

    def test_different_kids_never_fold(self, temp_db, user):
        s = _run(temp_db, user, self._pair(event_kid='Jack',
                                           deadline_kid='Lucie'))
        assert s['deadline_folds'] == 0
        assert len(_items(temp_db, user, status='active')) == 2

    def test_kid_less_event_side_still_folds_and_gains_kid(self, temp_db, user):
        pd = self._pair()
        pd['events'][0].pop('child')
        s = _run(temp_db, user, pd)
        assert s['deadline_folds'] == 1
        parent = _items(temp_db, user, status='active')[0]
        assert parent['kids'] == ['Jack']      # union from the folded deadline

    def test_distinctive_number_conflict_blocks_fold(self, temp_db, user):
        s = _run(temp_db, user, {
            'events': [_event('Preview Day session 2 sign-in', self.DAY,
                              source='em1')],
            'action_items': [
                {'task': 'Preview Day session 3 sign-in', 'deadline': self.DAY,
                 'child': 'Jack', 'source_email_id': 'em1'}],
        })
        assert s['deadline_folds'] == 0
        assert len(_items(temp_db, user, status='active')) == 2

    def test_low_title_overlap_never_folds(self, temp_db, user):
        s = _run(temp_db, user, {
            'events': [_event('Spring concert in the auditorium', self.DAY,
                              source='em1')],
            'action_items': [
                {'task': 'Return the signed permission slip packet',
                 'deadline': self.DAY, 'child': 'Jack',
                 'source_email_id': 'em1'}],
        })
        assert s['deadline_folds'] == 0
        assert len(_items(temp_db, user, status='active')) == 2

    def test_non_rsvp_deadline_folds_with_due_facet(self, temp_db, user):
        s = _run(temp_db, user, {
            'events': [_event('Class picnic at Riverside Park', '2026-06-16',
                              source='em1')],
            'action_items': [
                {'task': 'Class picnic at Riverside Park', 'deadline':
                 '2026-06-16', 'child': 'Jack', 'source_email_id': 'em1'}],
        })
        assert s['deadline_folds'] == 1
        parent = _items(temp_db, user, status='active')[0]
        texts = [(f.get('text') or '') for f in (parent['facets'] or [])]
        assert 'Due Tue Jun 16: Class picnic at Riverside Park' in texts

    def test_rerun_is_stable_no_duplicate_facets(self, temp_db, user):
        _run(temp_db, user, self._pair())
        _run(temp_db, user, self._pair())
        active = _items(temp_db, user, status='active')
        assert len(active) == 1
        texts = [(f.get('text') or '') for f in (active[0]['facets'] or [])]
        assert texts.count('RSVP by Sun Jun 14') == 1

    def test_summary_carries_deadline_folds_key(self, temp_db, user):
        s = _run(temp_db, user, {})
        assert s['deadline_folds'] == 0


class TestMultiKidTitles:
    """June-11 founder preview defect C: '...for Jack and Lucie's bus pickup
    (Bus #13)' rendered ONE kid pill (Lucie). When a title/description names
    'X and Y's' where BOTH are registered kid first names, the item's kids
    become the union of the matches. Conservative: exact registered first
    names only, word-boundary, 2+ matches required."""

    BUS = ("Be at the NE Corner of 79th St at 8:00 AM for Jack and Lucie's "
           "bus pickup (Bus #13)")

    @pytest.fixture
    def roster(self, temp_db, user):
        temp_db.add_child(user, 'Jack')
        temp_db.add_child(user, 'Lucie')
        return user

    def test_observed_title_yields_both_kids(self, temp_db, user, roster):
        _run(temp_db, user, {'events': [
            _event(self.BUS, '2026-06-12', kid='Lucie', source='em1')]})
        items = _items(temp_db, user)
        assert len(items) == 1
        assert sorted(items[0]['kids']) == ['Jack', 'Lucie']

    def test_unregistered_name_changes_nothing(self, temp_db, user, roster):
        _run(temp_db, user, {'events': [
            _event("Pack a bag for Jack and Sam's soccer carpool",
                   '2026-06-12', kid='Jack', source='em1')]})
        items = _items(temp_db, user)
        assert items[0]['kids'] == ['Jack']

    def test_no_registered_kids_changes_nothing(self, temp_db, user):
        # NO roster fixture: same title, but neither name is registered.
        _run(temp_db, user, {'events': [
            _event(self.BUS, '2026-06-12', kid='Lucie', source='em1')]})
        items = _items(temp_db, user)
        assert items[0]['kids'] == ['Lucie']

    def test_ampersand_and_curly_apostrophe_match(self, temp_db, user, roster):
        _run(temp_db, user, {'events': [
            _event('Early dismissal for Jack & Lucie’s school',
                   '2026-06-12', kid='Jack', source='em1')]})
        items = _items(temp_db, user)
        assert sorted(items[0]['kids']) == ['Jack', 'Lucie']

    def test_description_pair_also_counts(self, temp_db, user, roster):
        _run(temp_db, user, {'events': [
            _event('Bus pickup change', '2026-06-12', kid='Lucie',
                   source='em1',
                   description="New stop for Jack and Lucie's bus route.")]})
        items = _items(temp_db, user)
        assert sorted(items[0]['kids']) == ['Jack', 'Lucie']

    def test_attach_unions_kids_without_duplicates(self, temp_db, user, roster):
        _run(temp_db, user, {'events': [
            _event(self.BUS, '2026-06-12', kid='Lucie', source='em1')]})
        s2 = _run(temp_db, user, {'events': [
            _event(self.BUS, '2026-06-12', kid='Lucie', source='em2')]})
        assert s2['items_attached'] == 1
        items = _items(temp_db, user)
        assert len(items) == 1
        assert sorted(items[0]['kids']) == ['Jack', 'Lucie']

    def test_single_possessive_never_changes_anything(self, temp_db, user,
                                                      roster):
        _run(temp_db, user, {'events': [
            _event("Lucie's bus pickup at 8:00 AM", '2026-06-12', kid='Lucie',
                   source='em1')]})
        items = _items(temp_db, user)
        assert items[0]['kids'] == ['Lucie']


class TestObservations:
    def test_observation_passthrough_fields(self, temp_db, user):
        ev = _event('Field Day', '2026-06-18', source='em42')
        ev['source_span'] = 'Field Day is on June 18'
        _run(temp_db, user, {'events': [ev]})
        obs = temp_db.get_observations_for_user(user)
        assert len(obs) == 1
        assert obs[0]['source_email_id'] == 'em42'
        assert obs[0]['doc_ref'] == 'body'
        assert obs[0]['parse_version'] == 1
        assert obs[0]['spans'] == 'Field Day is on June 18'
        assert obs[0]['extracted']['title'] == 'Field Day'

    def test_gmail_id_fallback_for_source(self, temp_db, user):
        _run(temp_db, user, {'events': [
            {'title': 'Concert', 'date': '2026-06-20', 'child': 'Jack',
             'gmail_id': 'gm-77'}]})
        obs = temp_db.get_observations_for_user(user)
        assert obs[0]['source_email_id'] == 'gm-77'
