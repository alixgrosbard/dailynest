"""Defect 6 (2026-06-12 spot-check): comparator recalibration. The daily
old-vs-new comparator scored "NEW matched 3 of 29, 20 missing" (RED) largely
because the rebuilt engine RENAMES and CONSOLIDATES — six TRP fragments map
to one renamed radar row, which title alignment can never see.

Upgrade: compare_account takes `item_sources` (radar item_id -> set of the
linked observations' source_email_ids, fetched bounded via
db.get_source_ids_for_radar_items). A shipped item whose source_email_id
appears among ANY radar item's observation sources counts as COVERED
(covered_by_source) BEFORE title alignment; only un-source-covered shipped
items proceed to title matching and can be 'missing'. Report splits:
covered_by_source / title_matched / missing / merged.
"""

import uuid
from datetime import datetime

from radar_comparator import (
    compare_account,
    render_comparator_section,
    run_radar_comparison,
)

NOW = datetime(2026, 6, 12, 14, 0, 0)
TODAY = '2026-06-12'
FRESH = '2026-06-12 12:00:00'


def _shipped(title, kid='Mae', date='2026-06-14', kind='event', src=None):
    return {'kid': kid, 'title': title, 'section': 'this_week',
            'kind': kind, 'date': date, 'time': None,
            'source_email_id': src}


def _radar(title, kid='Mae', date='2026-06-14', kind='dated', item_id=None):
    return {'item_id': item_id or f'r-{title}', 'title': title,
            'kids': [kid], 'date': date, 'kind': kind, 'time': None}


def _snap(email, items, today=TODAY, created=FRESH, uid='u1', sid='s1'):
    return {'snapshot_id': sid, 'user_id': uid, 'user_email': email,
            'created_at': created,
            'digest_json': {'items': items, 'unmapped': [],
                            'meta': {'today': today}}}


# ---- compare_account with item_sources -------------------------------------------

class TestSourceCoverage:
    def test_trp_shape_six_fragments_one_renamed_radar_row_zero_missing(self):
        # Six shipped fragments from one source email; the radar consolidated
        # them into ONE renamed row whose observations share that source.
        fragments = [
            'TRP morning drop-off change', 'TRP welcome breakfast',
            'TRP supply list', 'TRP teacher meet', 'TRP parking note',
            'TRP early pickup Friday',
        ]
        items = [_shipped(t, src='src-trp') for t in fragments]
        rows = [_radar('Transition Readiness Program week', item_id='r-1')]
        r = compare_account(_snap('becky@e.com', items), rows,
                            item_sources={'r-1': {'src-trp'}})
        assert r['missing'] == 0
        assert r['covered_by_source'] == 6
        assert r['matched'] == 6
        assert r['shipped_count'] == 6
        assert r['missing_titles'] == []

    def test_truly_unsourced_shipped_item_still_missing(self):
        items = [_shipped('TRP supply list', src='src-trp'),
                 _shipped('Aquarium trip permission slip', kid='Jo',
                          date='2026-06-15', kind='todo', src='src-other')]
        rows = [_radar('TRP week (renamed)', item_id='r-1')]
        r = compare_account(_snap('becky@e.com', items), rows,
                            item_sources={'r-1': {'src-trp'}})
        assert r['covered_by_source'] == 1
        assert r['missing'] == 1
        assert any('aquarium' in t.lower() for t in r['missing_titles'])

    def test_shipped_item_without_source_id_falls_back_to_title(self):
        items = [_shipped('Soccer practice', src=None)]
        rows = [_radar('Soccer practice')]
        r = compare_account(_snap('b@e.com', items), rows,
                            item_sources={'r-Soccer practice': {'src-x'}})
        assert r['missing'] == 0
        assert r['title_matched'] == 1
        assert r['covered_by_source'] == 0

    def test_no_item_sources_is_pure_title_matching(self):
        # Back-compat: without the map the result reads exactly as before.
        items = [_shipped('Soccer practice', src='src-1'),
                 _shipped('Dentist appointment', kid='Jo',
                          date='2026-06-15', src='src-2')]
        rows = [_radar('Soccer practice')]
        r = compare_account(_snap('b@e.com', items), rows)
        assert r['covered_by_source'] == 0
        assert r['matched'] == 1
        assert r['missing'] == 1

    def test_source_covered_and_title_matched_not_double_counted(self):
        # An item covered by source is removed BEFORE alignment — it can't
        # also title-match.
        items = [_shipped('Soccer practice', src='src-1')]
        rows = [_radar('Soccer practice', item_id='r-1')]
        r = compare_account(_snap('b@e.com', items), rows,
                            item_sources={'r-1': {'src-1'}})
        assert r['covered_by_source'] == 1
        assert r['title_matched'] == 0
        assert r['matched'] == 1


# ---- run_radar_comparison fetches the map (fail-open) -----------------------------

class _FakeDB:
    def __init__(self, snaps=None, radar=None, sources=None):
        self.snaps = snaps or {}
        self.radar = radar or {}
        self.sources = sources
        self.persisted = []

    def get_latest_radar_run_snapshot(self, email):
        return self.snaps.get(email)

    def get_radar_items_for_user(self, user_id, status=None):
        return self.radar.get(user_id, [])

    def get_source_ids_for_radar_items(self, item_ids):
        if isinstance(self.sources, Exception):
            raise self.sources
        return self.sources or {}

    def add_radar_compare_result(self, run_date, user_email, result):
        self.persisted.append((run_date, user_email, result))


class TestRunGlue:
    def test_consolidated_account_rolls_up_green(self):
        items = [_shipped(f'TRP fragment {i}', src='src-trp')
                 for i in range(6)]
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com', items)},
            radar={'u1': [_radar('TRP week', item_id='r-1')]},
            sources={'r-1': {'src-trp'}})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert result['rollup']['status'] == 'GREEN'
        assert result['rollup']['total_missing'] == 0

    def test_source_fetch_failure_degrades_to_title_matching(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice',
                                                  src='src-1')])},
            radar={'u1': [_radar('Soccer practice')]},
            sources=RuntimeError('join exploded'))
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        assert len(result['accounts']) == 1
        assert result['rollup']['status'] == 'GREEN'   # title still matches

    def test_db_without_accessor_still_compares(self):
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com',
                                        [_shipped('Soccer practice')])},
            radar={'u1': [_radar('Soccer practice')]})
        del _FakeDB.get_source_ids_for_radar_items
        try:
            result = run_radar_comparison(db, now_utc=NOW,
                                          allowlist=['becky@e.com'])
        finally:
            _FakeDB.get_source_ids_for_radar_items = \
                lambda self, item_ids: (self.sources or {})
        assert result['rollup']['status'] == 'GREEN'

    def test_render_line_reports_the_split(self):
        items = [_shipped(f'TRP fragment {i}', src='src-trp')
                 for i in range(6)]
        db = _FakeDB(
            snaps={'becky@e.com': _snap('becky@e.com', items)},
            radar={'u1': [_radar('TRP week', item_id='r-1')]},
            sources={'r-1': {'src-trp'}})
        result = run_radar_comparison(db, now_utc=NOW,
                                      allowlist=['becky@e.com'])
        text = "\n".join(render_comparator_section(result))
        assert 'matched 6 of 6 shipped items' in text
        assert '6 by source' in text
        assert '0 missing' in text


# ---- the DB accessor (real SQLite) -------------------------------------------------

class TestGetSourceIdsForRadarItems:
    def _link(self, db, item_id, source_email_id, user='u1'):
        obs_id = str(uuid.uuid4())
        db.add_observation(obs_id, user, source_email_id, 'email', {}, [], 1)
        db.add_obs_link(str(uuid.uuid4()), obs_id, item_id, 'attach')

    def test_maps_items_to_observation_sources(self, temp_db):
        self._link(temp_db, 'item-1', 'src-a')
        self._link(temp_db, 'item-1', 'src-b')
        self._link(temp_db, 'item-2', 'src-c')
        out = temp_db.get_source_ids_for_radar_items(['item-1', 'item-2'])
        assert out['item-1'] == {'src-a', 'src-b'}
        assert out['item-2'] == {'src-c'}

    def test_only_requested_items_returned(self, temp_db):
        self._link(temp_db, 'item-1', 'src-a')
        self._link(temp_db, 'item-9', 'src-z')
        out = temp_db.get_source_ids_for_radar_items(['item-1'])
        assert 'item-9' not in out

    def test_empty_input_safe(self, temp_db):
        assert temp_db.get_source_ids_for_radar_items([]) == {}
        assert temp_db.get_source_ids_for_radar_items(None) == {}

    def test_null_source_ids_skipped(self, temp_db):
        obs_id = str(uuid.uuid4())
        temp_db.add_observation(obs_id, 'u1', None, 'email', {}, [], 1)
        temp_db.add_obs_link(str(uuid.uuid4()), obs_id, 'item-1', 'attach')
        out = temp_db.get_source_ids_for_radar_items(['item-1'])
        assert out.get('item-1') is None
