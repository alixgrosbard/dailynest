"""Tests for SUPERSESSION + CHANGE-SURFACING in the Radar engine.

Founder question: "What if a new email changes the context on an existing
item (date change, new detail)?" The entity model is the durable answer: a
new observation about an EXISTING thing UPDATES it, records the change on an
append-only change_log, and the brief SURFACES the change so the parent
notices.

These cover:
  1. change_log persistence + append-only semantics (database + resolver).
  2. Date supersession decision: reschedule signal OR newer-sourced email
     moves the date and logs it; otherwise first-seen date wins (anti-drift),
     no spurious log.
  3. New-detail change logging (time/location restatement that differs).
  4. The distinctive_conflict guard still blocks a false reschedule (a
     different honoree is a NEW item, never a date overwrite).
  5. Brief change-surfacing: a recently-changed item renders a change flag,
     re-buckets to the new day; an unchanged / first-seen-kept item does not.

TDD: written before the supersession code existed.
"""

import json

import pytest

from radar_resolver import resolve_run
import radar_brief


TODAY = '2026-06-10'


@pytest.fixture
def user(temp_db):
    return temp_db.create_user("parent@example.com", "g-supersede", "Parent")


def _event(title, date=None, kid='Jack', source='em1', subject=None,
           source_date=None, **extra):
    ev = {'title': title, 'date': date, 'child': kid, 'source_email_id': source}
    if subject:
        ev['source_subject'] = subject
    if source_date:
        ev['source_received_at'] = source_date
    ev.update(extra)
    return ev


def _run(db, user_id, parsed_data, today=TODAY, llm_call=None):
    return resolve_run(db, user_id, "parent@example.com", parsed_data,
                       today, llm_call=llm_call)


def _items(db, user_id, status='active'):
    return db.get_radar_items_for_user(user_id, status=status)


def _change_log(item):
    """The VISIBLE change trail (date moves + detail changes). The resolver
    also writes silent ``field='date_source'`` provenance entries to make the
    newer-source heuristic reconstructable across runs; those are not changes
    and the brief never surfaces them, so they're filtered here too."""
    raw = item.get('change_log')
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if not isinstance(raw, list):
        return []
    return [e for e in raw if isinstance(e, dict)
            and e.get('field') in ('date', 'detail')]


def _raw_change_log(item):
    raw = item.get('change_log')
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return []
    return raw if isinstance(raw, list) else []


# --------------------------------------------------------- DB change_log CRUD

class TestChangeLogColumn:
    def test_column_exists_and_defaults_empty(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        item = _items(temp_db, user)[0]
        # Brand-new item with no supersession: change_log is empty / absent.
        assert _change_log(item) == []

    def test_update_appends_never_overwrites(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        item_id = _items(temp_db, user)[0]['item_id']
        temp_db.update_radar_item_fields(item_id, change_log_entries=[
            {'field': 'date', 'from': '2026-06-14', 'to': '2026-06-21'}])
        temp_db.update_radar_item_fields(item_id, change_log_entries=[
            {'field': 'detail', 'from': '8:00', 'to': '8:15'}])
        item = temp_db.get_radar_item(item_id)
        log = _change_log(item)
        assert len(log) == 2
        assert log[0]['field'] == 'date'
        assert log[1]['field'] == 'detail'


# ------------------------------------------------ date supersession decisions

class TestDateSupersession:
    def test_reschedule_signal_logs_change_and_records_prior(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-21', source='em2',
                   subject="Rescheduled: party moved to June 21")]})
        item = _items(temp_db, user)[0]
        assert item['date'] == '2026-06-21'
        log = _change_log(item)
        assert len(log) == 1
        assert log[0]['field'] == 'date'
        assert log[0]['from'] == '2026-06-14'
        assert log[0]['to'] == '2026-06-21'

    def test_newer_sourced_email_moves_date_without_reschedule_word(
            self, temp_db, user):
        # First email sent Jun 1 says Jun 14. A LATER email (sent Jun 9),
        # no reschedule word, says Jun 21 -> the newer source wins + logs.
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1',
                   source_date='2026-06-01')]})
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-21', source='em2',
                   source_date='2026-06-09')]})
        item = _items(temp_db, user)[0]
        assert item['date'] == '2026-06-21'
        log = _change_log(item)
        assert len(log) == 1
        assert log[0]['to'] == '2026-06-21'

    def test_no_signal_and_not_newer_keeps_first_seen_no_log(self, temp_db, user):
        # No reschedule word; the second email is OLDER (or undated). Anti-drift:
        # keep first-seen date, attach the obs, NO change_log entry.
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1',
                   source_date='2026-06-09')]})
        s2 = _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-21', source='em2',
                   subject="Reminder: party", source_date='2026-06-02')]})
        assert s2['items_attached'] == 1
        item = _items(temp_db, user)[0]
        assert item['date'] == '2026-06-14'
        assert _change_log(item) == []

    def test_no_dates_at_all_no_spurious_log(self, temp_db, user):
        # Two undated re-mentions: nothing to compare, no change_log noise.
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em2')]})
        item = _items(temp_db, user)[0]
        assert _change_log(item) == []


class TestExtractPathSupersession:
    """The extract-powered pipeline (resolve_things) is the founder's live
    write path. Newer-sourced doc moves the date there too (doc['date'] is the
    source-email date) — critic OFF to keep the test about supersession only."""

    def _thing(self, title, date):
        return {'title': title, 'kind': 'dated', 'date': date, 'time': None,
                'end_date': None, 'kids': ['Jack'], 'audience': 'kid',
                'org': None, 'location': None, 'details': [], 'rsvp': None,
                'span': None}

    def test_newer_doc_moves_date_via_resolve_things(self, temp_db, user,
                                                     monkeypatch):
        monkeypatch.setenv('RADAR_CRITIC_ENABLED', '0')
        from radar_resolver import resolve_things
        doc1 = {'id': 'em1', 'subject': 'Party', 'date': '2026-06-01',
                'body': ''}
        resolve_things(temp_db, user, "parent@example.com",
                       [(doc1, [self._thing("Benny's party", '2026-06-14')])],
                       TODAY)
        doc2 = {'id': 'em2', 'subject': 'Party', 'date': '2026-06-09',
                'body': ''}
        resolve_things(temp_db, user, "parent@example.com",
                       [(doc2, [self._thing("Benny's party", '2026-06-21')])],
                       TODAY)
        item = _items(temp_db, user)[0]
        assert item['date'] == '2026-06-21'
        log = _change_log(item)
        assert any(e['field'] == 'date' and e['to'] == '2026-06-21'
                   for e in log)


class TestFalseRescheduleGuard:
    def test_different_honoree_is_new_item_not_a_reschedule(self, temp_db, user):
        # "Gabe's party Jun 13" then "Celina's party Jun 20" with a reschedule
        # word in the second subject: the distinctive_conflict guard must block
        # the merge -> TWO items, NO date overwrite, NO change_log on item 1.
        _run(temp_db, user, {'events': [
            _event("Gabe's party", '2026-06-13', kid='Family', source='em1')]})
        _run(temp_db, user, {'events': [
            _event("Celina's party", '2026-06-20', kid='Family', source='em2',
                   subject="Rescheduled: new date June 20")]})
        items = _items(temp_db, user)
        assert len(items) == 2
        gabe = next(i for i in items if 'Gabe' in i['title'])
        assert gabe['date'] == '2026-06-13'
        assert _change_log(gabe) == []


# --------------------------------------------------- new-detail change logging

class TestNewDetailChange:
    def test_changed_transport_time_logs_detail_change(self, temp_db, user):
        # First: bus pickup detail at 8:00. Then a new email about the SAME
        # event whose detail says the pickup moved to 8:15 -> the new facet
        # attaches AND a detail change_log entry is recorded.
        ev1 = _event("Lucie's field trip", '2026-06-14', kid='Lucie',
                     source='em1')
        ev1['_attached_actions'] = [
            {'task': 'Bus pickup at 79th St 8:00', 'child': 'Lucie',
             'source_email_id': 'em1'}]
        _run(temp_db, user, {'events': [ev1]})

        ev2 = _event("Lucie's field trip", '2026-06-14', kid='Lucie',
                     source='em2')
        ev2['_attached_actions'] = [
            {'task': 'Bus pickup at 79th St 8:15', 'child': 'Lucie',
             'source_email_id': 'em2'}]
        _run(temp_db, user, {'events': [ev2]})

        item = _items(temp_db, user)[0]
        log = _change_log(item)
        # Both facet texts survive (never lose visible text)...
        facet_texts = [f.get('text') or '' for f in (item['facets'] or [])]
        assert any('8:15' in t for t in facet_texts)
        # ...and the change is recorded.
        detail_changes = [e for e in log if e['field'] == 'detail']
        assert len(detail_changes) >= 1
        assert '8:15' in detail_changes[-1]['to']


# ------------------------------------------------------ brief change-surfacing

def _brief(items, today=TODAY, **kw):
    return radar_brief.build_brief(items, today, kid_names=['Jack', 'Lucie'],
                                   **kw)


class TestBriefSurfacing:
    def test_rescheduled_item_shows_change_flag_on_new_day(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-21', source='em2',
                   subject="Rescheduled: moved to June 21")]})
        items = _items(temp_db, user)
        out = _brief(items, today=TODAY)
        # Re-bucketed to its new day (Jun 21 is in Coming up from Jun 10) and
        # the change is visible with the prior date.
        assert 'Updated' in out['html'] or 'Moved' in out['html'] \
            or 'moved' in out['html']
        assert 'Jun 14' in out['html']      # the prior date is named
        assert 'Updated' in out['text'] or 'Moved' in out['text'] \
            or 'moved' in out['text']
        # House rule: no em-dashes in the change flag (or anywhere).
        assert '—' not in out['html'] and '&mdash;' not in out['html']
        assert '—' not in out['text']

    def test_new_detail_shows_flag(self, temp_db):
        item = {
            'item_id': 'i1', 'kind': 'dated', 'title': "Lucie's field trip",
            'date': '2026-06-14', 'time': None, 'kids': ['Lucie'],
            'facets': [{'text': 'Bus pickup now 8:15'}], 'status': 'active',
            'change_log': json.dumps([
                {'field': 'detail', 'from': 'Bus pickup 8:00',
                 'to': 'Bus pickup now 8:15', 'at': '2026-06-09'}]),
        }
        out = radar_brief.build_brief([item], TODAY)
        assert 'New detail' in out['html'] or 'Updated' in out['html']

    def test_unchanged_item_has_no_flag(self, temp_db, user):
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1')]})
        items = _items(temp_db, user)
        out = _brief(items, today=TODAY)
        assert 'Updated' not in out['html']
        assert 'Moved from' not in out['html']
        assert 'New detail' not in out['html']

    def test_first_seen_kept_no_spurious_flag(self, temp_db, user):
        # No reschedule, older second email: first-seen date kept, NO change
        # log -> the brief shows no change flag.
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-14', source='em1',
                   source_date='2026-06-09')]})
        _run(temp_db, user, {'events': [
            _event("Benny's birthday party", '2026-06-21', source='em2',
                   subject="Reminder: party", source_date='2026-06-02')]})
        items = _items(temp_db, user)
        out = _brief(items, today=TODAY)
        assert 'Updated' not in out['html']
        assert 'New detail' not in out['html']

    def test_stale_change_outside_lookback_not_flagged(self, temp_db):
        # A date change logged long ago (outside the 3-day lookback) should
        # not keep flagging the row forever.
        item = {
            'item_id': 'i1', 'kind': 'dated', 'title': "Benny's party",
            'date': '2026-06-21', 'time': None, 'kids': ['Jack'],
            'facets': [], 'status': 'active',
            'change_log': json.dumps([
                {'field': 'date', 'from': '2026-06-14', 'to': '2026-06-21',
                 'at': '2026-06-01'}]),
        }
        out = radar_brief.build_brief([item], TODAY)   # today = 2026-06-10
        assert 'Updated' not in out['html']
        assert 'Moved from' not in out['html']
