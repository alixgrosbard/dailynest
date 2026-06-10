"""Tests for the Radar structured-export seam (Task 0.3).

Three layers:
  1. radar_export.export_digest_snapshot — pure mapper from the pipeline's
     final parsed_data to the eval harness's Digest/DigestItem shape.
  2. radar_run_snapshots table + CRUD (add / get-latest / 30-per-user prune).
  3. GET /admin/radar/snapshot read-only admin endpoint.

TDD — this file was written before the implementation.
"""

import json
import uuid

import pytest

from radar_export import export_digest_snapshot

TODAY = '2026-06-10'


def _items_by_title(snapshot):
    return {i.get('title'): i for i in snapshot['items']}


class TestExportMapperSections:
    """Date-relative section bucketing for events."""

    def test_event_today_buckets_to_today(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Field Day', 'date': TODAY, 'child': 'Jack'}]},
            'parent@example.com', today=TODAY)
        item = _items_by_title(snap)['Field Day']
        assert item['section'] == 'today'
        assert item['kind'] == 'event'
        assert item['date'] == TODAY
        assert item['kid'] == 'Jack'

    def test_event_in_three_days_buckets_to_this_week(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Recital', 'date': '2026-06-13', 'child': 'Mia'}]},
            'parent@example.com', today=TODAY)
        assert _items_by_title(snap)['Recital']['section'] == 'this_week'

    def test_event_in_three_weeks_buckets_to_coming_up(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Camp start', 'date': '2026-07-01'}]},
            'parent@example.com', today=TODAY)
        assert _items_by_title(snap)['Camp start']['section'] == 'coming_up'

    def test_event_with_datetime_date_extracts_time(self):
        """Parser events embed time in the date field: 'YYYY-MM-DD HH:MM'."""
        snap = export_digest_snapshot(
            {'events': [{'title': 'Concert', 'date': '2026-06-12 18:30'}]},
            'parent@example.com', today=TODAY)
        item = _items_by_title(snap)['Concert']
        assert item['date'] == '2026-06-12'
        assert item['time'] == '18:30'

    def test_event_exactly_today_plus_7_buckets_to_this_week(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Week boundary', 'date': '2026-06-17'}]},
            'parent@example.com', today=TODAY)
        assert _items_by_title(snap)['Week boundary']['section'] == 'this_week'

    def test_event_today_plus_8_buckets_to_coming_up(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Beyond week', 'date': '2026-06-18'}]},
            'parent@example.com', today=TODAY)
        assert _items_by_title(snap)['Beyond week']['section'] == 'coming_up'

    def test_undated_event_buckets_to_ongoing(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Mystery event'}]},
            'parent@example.com', today=TODAY)
        item = _items_by_title(snap)['Mystery event']
        assert item['section'] == 'ongoing'
        assert item['date'] is None


class TestExportMapperActions:
    """Action items: deadline-dated or ongoing."""

    def test_action_with_deadline_is_dated_todo(self):
        snap = export_digest_snapshot(
            {'action_items': [{'task': 'Sign permission slip',
                               'deadline': '2026-06-12', 'child': 'Leo'}]},
            'parent@example.com', today=TODAY)
        item = _items_by_title(snap)['Sign permission slip']
        assert item['kind'] == 'todo'
        assert item['date'] == '2026-06-12'
        assert item['section'] == 'this_week'
        assert item['kid'] == 'Leo'

    def test_action_without_deadline_is_ongoing(self):
        snap = export_digest_snapshot(
            {'action_items': [{'task': 'Buy sunscreen', 'child': 'Family'}]},
            'parent@example.com', today=TODAY)
        item = _items_by_title(snap)['Buy sunscreen']
        assert item['section'] == 'ongoing'
        assert item['date'] is None
        assert item['kind'] == 'todo'


class TestExportMapperComingUp:
    """coming_up entries (resurfaced DB rows) use start_time, not date."""

    def test_coming_up_reads_start_time(self):
        snap = export_digest_snapshot(
            {'coming_up': [{'title': 'Swim meet',
                            'start_time': '2026-06-25 09:00',
                            'child_name': 'Sam'}]},
            'parent@example.com', today=TODAY)
        item = _items_by_title(snap)['Swim meet']
        assert item['date'] == '2026-06-25'
        assert item['section'] == 'coming_up'
        assert item['kid'] == 'Sam'

    def test_coming_up_falls_back_to_date_key(self):
        """Defensive: read both date and start_time."""
        snap = export_digest_snapshot(
            {'coming_up': [{'title': 'Bake sale', 'date': '2026-06-11'}]},
            'parent@example.com', today=TODAY)
        assert _items_by_title(snap)['Bake sale']['date'] == '2026-06-11'

    def test_event_falls_back_to_start_time_key(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Assembly', 'start_time': '2026-06-11'}]},
            'parent@example.com', today=TODAY)
        assert _items_by_title(snap)['Assembly']['date'] == '2026-06-11'


class TestExportMapperKidAndSource:
    def test_child_key_read(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'A', 'date': TODAY, 'child': 'Jack'}]},
            'p@x.com', today=TODAY)
        assert _items_by_title(snap)['A']['kid'] == 'Jack'

    def test_child_name_key_read(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'B', 'date': TODAY, 'child_name': 'Lucie'}]},
            'p@x.com', today=TODAY)
        assert _items_by_title(snap)['B']['kid'] == 'Lucie'

    def test_missing_kid_defaults_to_family(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'C', 'date': TODAY}]},
            'p@x.com', today=TODAY)
        assert _items_by_title(snap)['C']['kid'] == 'Family'

    def test_source_email_id_read(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'D', 'date': TODAY, 'source_email_id': 'em-1'}]},
            'p@x.com', today=TODAY)
        assert _items_by_title(snap)['D']['source_email_id'] == 'em-1'

    def test_gmail_id_fallback(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'E', 'date': TODAY, 'gmail_id': 'gm-2'}]},
            'p@x.com', today=TODAY)
        assert _items_by_title(snap)['E']['source_email_id'] == 'gm-2'


class TestExportMapperMarkers:
    """schedule_changes and items_to_bring carry a marker field."""

    def test_schedule_change_marker(self):
        snap = export_digest_snapshot(
            {'schedule_changes': [{'change': 'Early dismissal',
                                   'date': '2026-06-11', 'child': 'Family'}]},
            'p@x.com', today=TODAY)
        item = _items_by_title(snap)['Early dismissal']
        assert item['marker'] == 'schedule_change'
        assert item['section'] == 'this_week'

    def test_items_to_bring_marker(self):
        snap = export_digest_snapshot(
            {'items_to_bring': [{'item': 'Crazy hat', 'date_needed': TODAY,
                                 'child': 'Bo'}]},
            'p@x.com', today=TODAY)
        item = _items_by_title(snap)['Crazy hat']
        assert item['marker'] == 'items_to_bring'
        assert item['kind'] == 'todo'
        assert item['section'] == 'today'

    def test_item_to_bring_without_date_is_ongoing(self):
        snap = export_digest_snapshot(
            {'items_to_bring': [{'item': 'Water bottle'}]},
            'p@x.com', today=TODAY)
        assert _items_by_title(snap)['Water bottle']['section'] == 'ongoing'


class TestExportMapperDefensive:
    """Malformed input never raises; bad entries land in unmapped."""

    def test_non_dict_entry_goes_to_unmapped(self):
        snap = export_digest_snapshot(
            {'events': ['not a dict', 42, None]},
            'p@x.com', today=TODAY)
        assert snap['items'] == []
        assert len(snap['unmapped']) == 3

    def test_entry_without_title_goes_to_unmapped(self):
        snap = export_digest_snapshot(
            {'events': [{'date': TODAY, 'child': 'Jack'}]},
            'p@x.com', today=TODAY)
        assert snap['items'] == []
        assert len(snap['unmapped']) == 1

    def test_garbage_date_still_maps_with_no_date(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'Odd', 'date': 'next Tuesday-ish'}]},
            'p@x.com', today=TODAY)
        item = _items_by_title(snap)['Odd']
        assert item['date'] is None
        assert item['section'] == 'ongoing'

    @pytest.mark.parametrize('garbage', [
        None,
        'a string',
        42,
        [],
        {'events': 'not a list', 'action_items': {'a': 1}},
        {'events': None},
    ])
    def test_never_raises_on_garbage_parsed_data(self, garbage):
        snap = export_digest_snapshot(garbage, 'p@x.com', today=TODAY)
        assert isinstance(snap, dict)
        assert isinstance(snap.get('items'), list)
        assert isinstance(snap.get('unmapped'), list)

    def test_garbage_today_does_not_raise(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'X', 'date': TODAY}]},
            'p@x.com', today='not-a-date')
        assert isinstance(snap, dict)


class TestExportMapperShape:
    """Output must load into the eval harness's Digest shape."""

    def test_loadable_by_eval_digest(self):
        from eval.schema import Digest, SECTION_ORDER
        snap = export_digest_snapshot(
            {
                'events': [{'title': 'Field Day', 'date': TODAY, 'child': 'Jack'}],
                'action_items': [{'task': 'RSVP', 'deadline': '2026-06-20'},
                                 {'task': 'Label clothes'}],
                'coming_up': [{'title': 'Camp', 'start_time': '2026-07-06'}],
                'schedule_changes': [{'change': 'Half day', 'date': '2026-06-12'}],
                'items_to_bring': [{'item': 'Sneakers', 'date_needed': TODAY}],
            },
            'parent@example.com', today=TODAY)
        digest = Digest.from_dict(snap)
        assert len(digest.items) == 6
        for it in digest.items:
            assert it.section in SECTION_ORDER
            assert it.kind in ('event', 'todo')

    def test_items_emitted_in_section_priority_order(self):
        snap = export_digest_snapshot(
            {
                'coming_up': [{'title': 'Far', 'start_time': '2026-07-06'}],
                'events': [{'title': 'Now', 'date': TODAY}],
                'action_items': [{'task': 'Dateless'}],
            },
            'p@x.com', today=TODAY)
        sections = [i['section'] for i in snap['items']]
        assert sections == ['today', 'coming_up', 'ongoing']

    def test_meta_carries_user_email_today_and_run_meta(self):
        snap = export_digest_snapshot(
            {'events': []}, 'parent@example.com', today=TODAY,
            run_meta={'job_id': 'job-9'})
        assert snap['meta']['user_email'] == 'parent@example.com'
        assert snap['meta']['today'] == TODAY
        assert snap['meta']['job_id'] == 'job-9'

    def test_json_serializable(self):
        snap = export_digest_snapshot(
            {'events': [{'title': 'A', 'date': TODAY}]},
            'p@x.com', today=TODAY)
        assert json.loads(json.dumps(snap)) == snap


class TestRadarRunSnapshotsTable:
    """radar_run_snapshots schema + CRUD + 30-per-user prune."""

    def _snap(self, n=0):
        return {'items': [{'kid': 'Jack', 'title': f'Event {n}',
                           'section': 'today', 'kind': 'event'}],
                'unmapped': [], 'meta': {'today': TODAY}}

    def test_add_and_get_latest_roundtrip(self, temp_db):
        uid = temp_db.create_user('snap@example.com', 'g-sn1', 'Snap')
        sid = str(uuid.uuid4())
        result = temp_db.add_radar_run_snapshot(
            snapshot_id=sid, user_id=uid,
            user_email='snap@example.com', digest_json=self._snap())
        assert result == sid
        row = temp_db.get_latest_radar_run_snapshot('snap@example.com')
        assert row is not None
        assert row['snapshot_id'] == sid
        assert row['user_id'] == uid
        assert row['digest_json'] == self._snap()
        assert row['created_at'] is not None

    def test_get_latest_returns_newest(self, temp_db):
        uid = temp_db.create_user('snap2@example.com', 'g-sn2', 'Snap2')
        ids = []
        for n in range(3):
            sid = str(uuid.uuid4())
            ids.append(sid)
            temp_db.add_radar_run_snapshot(
                snapshot_id=sid, user_id=uid,
                user_email='snap2@example.com', digest_json=self._snap(n))
        row = temp_db.get_latest_radar_run_snapshot('snap2@example.com')
        assert row['snapshot_id'] == ids[-1]

    def test_get_latest_none_when_empty(self, temp_db):
        assert temp_db.get_latest_radar_run_snapshot('nobody@example.com') is None

    def test_get_latest_email_case_insensitive(self, temp_db):
        uid = temp_db.create_user('case@example.com', 'g-sn3', 'Case')
        temp_db.add_radar_run_snapshot(
            snapshot_id=str(uuid.uuid4()), user_id=uid,
            user_email='Case@Example.com', digest_json=self._snap())
        assert temp_db.get_latest_radar_run_snapshot('CASE@EXAMPLE.COM') is not None

    def test_prune_keeps_newest_30_per_user(self, temp_db):
        uid = temp_db.create_user('prune@example.com', 'g-sn4', 'Prune')
        last_sid = None
        for n in range(35):
            last_sid = str(uuid.uuid4())
            temp_db.add_radar_run_snapshot(
                snapshot_id=last_sid, user_id=uid,
                user_email='prune@example.com', digest_json=self._snap(n))
        with temp_db._connection() as conn:
            count = conn.execute(
                'SELECT COUNT(*) FROM radar_run_snapshots WHERE user_id = ?',
                (uid,)).fetchone()[0]
        assert count == 30
        row = temp_db.get_latest_radar_run_snapshot('prune@example.com')
        assert row['snapshot_id'] == last_sid

    def test_prune_does_not_touch_other_users(self, temp_db):
        uid1 = temp_db.create_user('p1@example.com', 'g-sn5', 'P1')
        uid2 = temp_db.create_user('p2@example.com', 'g-sn6', 'P2')
        temp_db.add_radar_run_snapshot(
            snapshot_id=str(uuid.uuid4()), user_id=uid2,
            user_email='p2@example.com', digest_json=self._snap())
        for n in range(32):
            temp_db.add_radar_run_snapshot(
                snapshot_id=str(uuid.uuid4()), user_id=uid1,
                user_email='p1@example.com', digest_json=self._snap(n))
        assert temp_db.get_latest_radar_run_snapshot('p2@example.com') is not None


class TestAdminRadarSnapshotEndpoint:
    """GET /admin/radar/snapshot — read-only, admin-key gated."""

    def _seed(self, temp_db, email='founder@example.com'):
        uid = temp_db.create_user(email, 'g-adm1', 'Founder')
        temp_db.add_radar_run_snapshot(
            snapshot_id='snap-abc', user_id=uid, user_email=email,
            digest_json={'items': [{'kid': 'Jack', 'title': 'Field Day',
                                    'section': 'today', 'kind': 'event'}],
                         'unmapped': [], 'meta': {'today': TODAY}})
        return uid

    def test_404_without_key(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get('/admin/radar/snapshot?email=founder@example.com')
        assert resp.status_code == 404

    def test_404_with_wrong_key(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get('/admin/radar/snapshot?key=WRONG&email=f@x.com')
        assert resp.status_code == 404

    def test_404_when_admin_key_unset(self, client, monkeypatch):
        monkeypatch.delenv('ADMIN_KEY', raising=False)
        resp = client.get('/admin/radar/snapshot?key=&email=f@x.com')
        assert resp.status_code == 404

    def test_400_without_email(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get('/admin/radar/snapshot?key=k-test')
        assert resp.status_code == 400

    def test_returns_latest_snapshot(self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        self._seed(temp_db)
        resp = client.get(
            '/admin/radar/snapshot?key=k-test&email=founder@example.com')
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['snapshot_id'] == 'snap-abc'
        assert data['user_email'] == 'founder@example.com'
        assert data['digest']['items'][0]['title'] == 'Field Day'

    def test_404_when_no_snapshot_for_email(self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get(
            '/admin/radar/snapshot?key=k-test&email=nobody@example.com')
        assert resp.status_code == 404
