"""Tests for the Radar shadow-diff tool (Task 0.4).

Three layers:
  1. radar_shadow.project_radar_items — radar_items DB rows → snapshot-shaped
     item dicts (same section bucketing as radar_export).
  2. radar_shadow.diff_digests — (radar projection, shipped snapshot items) →
     {missing, extra, date_mismatch, merged_differently, summary}. Matching is
     delegated to eval/align.py — never reimplemented.
  3. GET /admin/radar/shadow-diff — read-only, admin-key gated; gracefully
     reports everything as missing (with a note) while radar_items is
     unpopulated pre-Phase-1.

TDD — this file was written before the implementation.
"""

import uuid

import pytest

from radar_shadow import project_radar_items, diff_digests

TODAY = '2026-06-10'


def _radar_row(title, date=None, kind='dated', kids=None, item_id=None,
               time=None):
    """Minimal radar_items-row shape (post _deserialize_radar_item)."""
    return {
        'item_id': item_id or str(uuid.uuid4()),
        'user_id': 'user-1',
        'kind': kind,
        'title': title,
        'date': date,
        'time': time,
        'end_date': None,
        'kids': kids,
        'facets': None,
        'status': 'active',
    }


def _shipped(title, date=None, kid='Family', kind='event', section='today'):
    """Minimal snapshot-shaped item dict (radar_export output shape)."""
    return {'title': title, 'date': date, 'kid': kid, 'kind': kind,
            'section': section}


# ============ project_radar_items ============

class TestProjectRadarItems:
    def test_dated_row_maps_to_event_with_section(self):
        items = project_radar_items(
            [_radar_row('Field Day', date=TODAY, kind='dated', kids=['Jack'])],
            today=TODAY)
        assert len(items) == 1
        item = items[0]
        assert item['title'] == 'Field Day'
        assert item['kind'] == 'event'
        assert item['date'] == TODAY
        assert item['kid'] == 'Jack'
        assert item['section'] == 'today'

    def test_deadline_row_maps_to_todo(self):
        items = project_radar_items(
            [_radar_row('Sign permission slip', date='2026-06-12',
                        kind='deadline', kids=['Leo'])],
            today=TODAY)
        assert items[0]['kind'] == 'todo'
        assert items[0]['section'] == 'this_week'

    def test_dateless_row_maps_to_ongoing_todo(self):
        items = project_radar_items(
            [_radar_row('Buy sunscreen', kind='dateless')], today=TODAY)
        assert items[0]['kind'] == 'todo'
        assert items[0]['date'] is None
        assert items[0]['section'] == 'ongoing'

    def test_far_future_date_buckets_to_coming_up(self):
        items = project_radar_items(
            [_radar_row('Camp start', date='2026-07-01')], today=TODAY)
        assert items[0]['section'] == 'coming_up'

    def test_kid_is_first_of_kids_list(self):
        items = project_radar_items(
            [_radar_row('Recital', date=TODAY, kids=['Mia', 'Sam'])],
            today=TODAY)
        assert items[0]['kid'] == 'Mia'

    def test_no_kids_yields_none_kid(self):
        for kids in (None, []):
            items = project_radar_items(
                [_radar_row('Assembly', date=TODAY, kids=kids)], today=TODAY)
            assert items[0]['kid'] is None

    def test_item_id_carried_through(self):
        items = project_radar_items(
            [_radar_row('Recital', date=TODAY, item_id='ri-7')], today=TODAY)
        assert items[0]['item_id'] == 'ri-7'

    def test_garbage_rows_skipped_not_raised(self):
        items = project_radar_items(
            ['not a dict', None, {'title': '', 'kind': 'dated'},
             _radar_row('Real', date=TODAY)],
            today=TODAY)
        assert [i['title'] for i in items] == ['Real']

    def test_empty_input(self):
        assert project_radar_items([], today=TODAY) == []
        assert project_radar_items(None, today=TODAY) == []


# ============ diff_digests ============

class TestDiffIdentical:
    def test_identical_sets_are_clean(self):
        items = [
            _shipped('Field Day', date=TODAY, kid='Jack'),
            _shipped('Sign slip', date='2026-06-12', kid='Leo', kind='todo'),
        ]
        diff = diff_digests(list(items), list(items))
        assert diff['missing'] == []
        assert diff['extra'] == []
        assert diff['date_mismatch'] == []
        assert diff['merged_differently'] == []
        assert diff['summary']['matched'] == 2
        assert diff['summary']['shipped_count'] == 2
        assert diff['summary']['radar_count'] == 2

    def test_empty_both_sides(self):
        diff = diff_digests([], [])
        assert diff['summary']['matched'] == 0
        assert diff['missing'] == []
        assert diff['extra'] == []


class TestDiffMissing:
    """missing = shipped but not in radar. The never-drop alarm."""

    def test_shipped_item_absent_from_radar_is_missing(self):
        shipped = [
            _shipped('Field Day', date=TODAY, kid='Jack'),
            _shipped('Bake sale', date='2026-06-15', kid='Mia'),
        ]
        radar = [_shipped('Field Day', date=TODAY, kid='Jack')]
        diff = diff_digests(radar, shipped)
        assert len(diff['missing']) == 1
        assert diff['missing'][0]['title'] == 'Bake sale'
        assert diff['summary']['missing'] == 1

    def test_empty_radar_reports_everything_missing(self):
        shipped = [
            _shipped('Field Day', date=TODAY, kid='Jack'),
            _shipped('Sign slip', date='2026-06-12', kid='Leo', kind='todo'),
            _shipped('Buy sunscreen', kid='Family', kind='todo',
                     section='ongoing'),
        ]
        diff = diff_digests([], shipped)
        assert len(diff['missing']) == 3
        assert diff['extra'] == []
        assert diff['summary']['matched'] == 0


class TestDiffExtra:
    def test_radar_only_item_is_extra(self):
        shipped = [_shipped('Field Day', date=TODAY, kid='Jack')]
        radar = [
            _shipped('Field Day', date=TODAY, kid='Jack'),
            _shipped('Phantom event', date='2026-06-22', kid='Jack'),
        ]
        diff = diff_digests(radar, shipped)
        assert len(diff['extra']) == 1
        assert diff['extra'][0]['title'] == 'Phantom event'
        assert diff['missing'] == []


class TestDiffDateMismatch:
    def test_same_item_different_date(self):
        shipped = [_shipped('Swim meet', date='2026-06-12', kid='Sam')]
        radar = [_shipped('Swim meet', date='2026-06-13', kid='Sam')]
        diff = diff_digests(radar, shipped)
        assert len(diff['date_mismatch']) == 1
        mm = diff['date_mismatch'][0]
        assert mm['shipped_date'] == '2026-06-12'
        assert mm['radar_date'] == '2026-06-13'
        assert mm['shipped']['title'] == 'Swim meet'
        assert mm['radar']['title'] == 'Swim meet'
        # A date mismatch is a matched pair — not a drop, not an extra.
        assert diff['missing'] == []
        assert diff['extra'] == []

    def test_radar_lost_the_date_counts_as_mismatch(self):
        shipped = [_shipped('Picture day', date='2026-06-12', kid='Jack')]
        radar = [_shipped('Picture day', date=None, kid='Jack',
                          section='ongoing')]
        diff = diff_digests(radar, shipped)
        assert len(diff['date_mismatch']) == 1
        assert diff['date_mismatch'][0]['radar_date'] is None

    def test_same_dates_not_flagged(self):
        shipped = [_shipped('Recital', date='2026-06-12', kid='Mia')]
        radar = [_shipped('Recital', date='2026-06-12', kid='Mia')]
        diff = diff_digests(radar, shipped)
        assert diff['date_mismatch'] == []


class TestDiffMergedDifferently:
    def test_two_shipped_collapse_into_one_radar(self):
        """Radar merged what shipped as two rows — flagged, NOT missing."""
        shipped = [
            _shipped('Field Day morning', date='2026-06-12', kid='Jack'),
            _shipped('Field Day picnic', date='2026-06-12', kid='Jack'),
        ]
        radar = [_shipped('Field Day', date='2026-06-12', kid='Jack')]
        diff = diff_digests(radar, shipped)
        assert len(diff['merged_differently']) == 1
        group = diff['merged_differently'][0]
        assert group['direction'] == 'radar_merged_shipped'
        assert group['radar']['title'] == 'Field Day'
        assert {s['title'] for s in group['shipped']} == {
            'Field Day morning', 'Field Day picnic'}
        # Merged items are accounted for — not in missing/extra.
        assert diff['missing'] == []
        assert diff['extra'] == []

    def test_one_shipped_split_across_two_radar(self):
        shipped = [_shipped('Swim meet', date='2026-06-12', kid='Sam')]
        radar = [
            _shipped('Swim meet heats', date='2026-06-12', kid='Sam'),
            _shipped('Swim meet finals', date='2026-06-12', kid='Sam'),
        ]
        diff = diff_digests(radar, shipped)
        assert len(diff['merged_differently']) == 1
        group = diff['merged_differently'][0]
        assert group['direction'] == 'radar_split_shipped'
        assert group['shipped']['title'] == 'Swim meet'
        assert {r['title'] for r in group['radar']} == {
            'Swim meet heats', 'Swim meet finals'}
        assert diff['missing'] == []
        assert diff['extra'] == []

    def test_identical_multi_sibling_digests_are_clean(self):
        """False-positive guard: two related-title same-kid same-day siblings
        present on BOTH sides are each plausible counterparts of each other,
        but align already paired everything 1:1 — a fully-matched group needs
        no merge explanation. A clean digest must diff clean."""
        items = [
            _shipped('Swim meet heats', date='2026-06-12', kid='Sam'),
            _shipped('Swim meet finals', date='2026-06-12', kid='Sam'),
        ]
        diff = diff_digests(list(items), list(items))
        assert diff['merged_differently'] == []
        assert diff['missing'] == []
        assert diff['extra'] == []
        assert diff['summary']['matched'] == 2

    def test_merge_absorption_drop_still_surfaces_somewhere(self):
        """Documented ambiguity: a true drop of one related-title sibling is
        indistinguishable from a merge. It must surface EITHER as missing OR
        inside a merge group — never vanish entirely. (This is why automated
        never-drop alarming watches missing + merged_differently, never
        missing alone.)"""
        shipped = [
            _shipped('Field Day morning', date='2026-06-12', kid='Jack'),
            _shipped('Field Day picnic', date='2026-06-12', kid='Jack'),
        ]
        radar = [_shipped('Field Day morning', date='2026-06-12', kid='Jack')]
        diff = diff_digests(radar, shipped)
        assert len(diff['missing']) + len(diff['merged_differently']) >= 1
        surfaced_titles = {m['title'] for m in diff['missing']}
        for group in diff['merged_differently']:
            shipped_side = group['shipped']
            if isinstance(shipped_side, dict):
                shipped_side = [shipped_side]
            surfaced_titles.update(s['title'] for s in shipped_side)
        assert 'Field Day picnic' in surfaced_titles

    def test_unrelated_same_day_items_not_merged(self):
        """Generic-token lesson: same kid+date with NO shared content tokens is
        a real drop, not a merge."""
        shipped = [
            _shipped('Soccer practice', date='2026-06-12', kid='Jack'),
            _shipped('Dentist appointment', date='2026-06-12', kid='Jack'),
        ]
        radar = [_shipped('Soccer practice', date='2026-06-12', kid='Jack')]
        diff = diff_digests(radar, shipped)
        assert diff['merged_differently'] == []
        assert len(diff['missing']) == 1
        assert diff['missing'][0]['title'] == 'Dentist appointment'


class TestDiffKidNormalization:
    def test_none_kid_matches_family(self):
        """project_radar_items emits kid=None when the radar row has no kids;
        snapshot items default to 'Family'. These must align."""
        shipped = [_shipped('Book fair', date='2026-06-12', kid='Family')]
        radar = [{'title': 'Book fair', 'date': '2026-06-12', 'kid': None,
                  'kind': 'event', 'section': 'this_week'}]
        diff = diff_digests(radar, shipped)
        assert diff['summary']['matched'] == 1
        assert diff['missing'] == []
        assert diff['extra'] == []

    def test_different_kids_do_not_match(self):
        shipped = [_shipped('Recital', date='2026-06-12', kid='Mia')]
        radar = [_shipped('Recital', date='2026-06-12', kid='Sam')]
        diff = diff_digests(radar, shipped)
        assert diff['summary']['matched'] == 0
        assert len(diff['missing']) == 1
        assert len(diff['extra']) == 1


class TestDiffSummary:
    def test_summary_counts_consistent(self):
        shipped = [
            _shipped('A match', date=TODAY, kid='Jack'),
            _shipped('A drop', date='2026-06-15', kid='Mia'),
        ]
        radar = [
            _shipped('A match', date=TODAY, kid='Jack'),
            _shipped('A phantom', date='2026-06-20', kid='Leo'),
        ]
        diff = diff_digests(radar, shipped)
        s = diff['summary']
        assert s['shipped_count'] == 2
        assert s['radar_count'] == 2
        assert s['matched'] == 1
        assert s['missing'] == len(diff['missing']) == 1
        assert s['extra'] == len(diff['extra']) == 1
        assert s['date_mismatch'] == len(diff['date_mismatch'])
        assert s['merged_differently'] == len(diff['merged_differently'])

    def test_output_is_json_serializable(self):
        import json
        shipped = [_shipped('Swim meet', date='2026-06-12', kid='Sam')]
        radar = [_shipped('Swim meet', date='2026-06-13', kid='Sam')]
        diff = diff_digests(radar, shipped)
        assert json.loads(json.dumps(diff)) == diff


# ============ GET /admin/radar/shadow-diff ============

class TestAdminShadowDiffEndpoint:
    def _seed_snapshot(self, temp_db, email='founder@example.com',
                       items=None):
        uid = temp_db.create_user(email, f'g-{uuid.uuid4().hex[:8]}',
                                  'Founder')
        if items is None:
            items = [
                {'kid': 'Jack', 'title': 'Field Day', 'date': TODAY,
                 'section': 'today', 'kind': 'event'},
                {'kid': 'Leo', 'title': 'Sign permission slip',
                 'date': '2026-06-12', 'section': 'this_week',
                 'kind': 'todo'},
            ]
        temp_db.add_radar_run_snapshot(
            snapshot_id='snap-sd1', user_id=uid, user_email=email,
            digest_json={'items': items, 'unmapped': [],
                         'meta': {'today': TODAY}})
        return uid

    def test_404_without_key(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get('/admin/radar/shadow-diff?email=f@x.com')
        assert resp.status_code == 404

    def test_404_with_wrong_key(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get('/admin/radar/shadow-diff?key=WRONG&email=f@x.com')
        assert resp.status_code == 404

    def test_404_when_admin_key_unset(self, client, monkeypatch):
        monkeypatch.delenv('ADMIN_KEY', raising=False)
        resp = client.get('/admin/radar/shadow-diff?key=&email=f@x.com')
        assert resp.status_code == 404

    def test_400_without_email(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get('/admin/radar/shadow-diff?key=k-test')
        assert resp.status_code == 400

    def test_404_when_no_snapshot(self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        resp = client.get(
            '/admin/radar/shadow-diff?key=k-test&email=nobody@example.com')
        assert resp.status_code == 404

    def test_empty_radar_reports_all_missing_with_note(
            self, client, temp_db, monkeypatch):
        """Pre-Phase-1 reality: radar_items is empty for everyone. The diff
        must report everything as missing AND say why."""
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        self._seed_snapshot(temp_db)
        resp = client.get(
            '/admin/radar/shadow-diff?key=k-test&email=founder@example.com')
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['summary']['missing'] == 2
        assert data['summary']['radar_count'] == 0
        assert data['summary']['matched'] == 0
        assert len(data['missing']) == 2
        assert 'note' in data
        assert 'unpopulated' in data['note']

    def test_populated_radar_matches_cleanly(
            self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        uid = self._seed_snapshot(temp_db)
        temp_db.add_radar_item(
            item_id='ri-1', user_id=uid, kind='dated', title='Field Day',
            date=TODAY, kids=['Jack'])
        temp_db.add_radar_item(
            item_id='ri-2', user_id=uid, kind='deadline',
            title='Sign permission slip', date='2026-06-12', kids=['Leo'])
        resp = client.get(
            '/admin/radar/shadow-diff?key=k-test&email=founder@example.com')
        assert resp.status_code == 200
        data = resp.get_json()
        assert data['summary']['matched'] == 2
        assert data['summary']['missing'] == 0
        assert data['summary']['extra'] == 0
        assert data['missing'] == []
        assert 'note' not in data

    def test_only_active_radar_items_compared(
            self, client, temp_db, monkeypatch):
        """Dismissed/done radar items must not count toward the projection."""
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        uid = self._seed_snapshot(temp_db)
        temp_db.add_radar_item(
            item_id='ri-3', user_id=uid, kind='dated', title='Field Day',
            date=TODAY, kids=['Jack'], status='dismissed')
        resp = client.get(
            '/admin/radar/shadow-diff?key=k-test&email=founder@example.com')
        data = resp.get_json()
        assert data['summary']['radar_count'] == 0
        assert data['summary']['missing'] == 2

    def test_response_carries_skew_note(self, client, temp_db, monkeypatch):
        """Temporal/status skew: snapshot is point-in-time at ship, radar
        side is CURRENT active items — post-send dismiss/done shows as
        missing. The response must say so."""
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        self._seed_snapshot(temp_db)
        resp = client.get(
            '/admin/radar/shadow-diff?key=k-test&email=founder@example.com')
        data = resp.get_json()
        assert 'skew_note' in data
        assert 'dismiss' in data['skew_note']

    def test_response_carries_snapshot_identity(
            self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'k-test')
        self._seed_snapshot(temp_db)
        resp = client.get(
            '/admin/radar/shadow-diff?key=k-test&email=founder@example.com')
        data = resp.get_json()
        assert data['snapshot_id'] == 'snap-sd1'
        assert data['user_email'] == 'founder@example.com'
