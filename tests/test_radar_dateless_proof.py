"""Tests for the Stage 1a proof harness (radar_dateless_proof).

Hermetic: seeds synthetic extract-observations on a temp DB, runs the proof,
and asserts it (a) reports identical dated events on vs off (the date-immunity
recall pass), (b) actually nests/drops dateless items when the pass is on, and
(c) never writes to the seeded store (read-only)."""

import uuid

import pytest

import radar_dateless_proof as P


@pytest.fixture
def user(temp_db):
    return temp_db.create_user("parent@example.com", "g-proof-1", "Parent")


def _obs(db, user_id, thing, source):
    db.add_observation(obs_id=str(uuid.uuid4()), user_id=user_id,
                       source_email_id=source, doc_ref='extract',
                       extracted=thing, spans=None, parse_version=1)


def _seed(db, user_id):
    # a dated camp event
    _obs(db, user_id, {'title': 'Camp Ramapo starts', 'kind': 'dated',
                       'date': '2026-06-29', 'org': 'Ramapo Day Camp',
                       'kids': ['Jack']}, 'em-camp')
    # a dateless note that BELONGS to that camp (same org + kid) -> should nest
    _obs(db, user_id, {'title': 'Packing list', 'kind': 'dateless',
                       'date': None, 'org': 'Ramapo Day Camp', 'kids': ['Jack'],
                       'details': [{'text': 'Label belongings'}]}, 'em-pack')
    # a dateless note with NO covering event -> should drop to the footer
    _obs(db, user_id, {'title': 'Volunteer sign-up sheet', 'kind': 'dateless',
                       'date': None, 'org': 'PTA', 'kids': ['Jack']}, 'em-pta')


def test_proof_reports_identical_dated_events(temp_db, user):
    _seed(temp_db, user)
    res = P.run_dateless_proof(temp_db, {'id': user, 'email': 'parent@example.com'},
                               today='2026-06-20')
    assert res['recall']['identical'] is True
    assert res['recall']['only_on'] == []
    assert res['recall']['only_off'] == []
    # exactly the one dated camp event, both ways
    assert res['recall']['dated_on'] == 1
    assert res['recall']['dated_off'] == 1


def test_pass_on_nests_and_drops_dateless(temp_db, user):
    _seed(temp_db, user)
    res = P.run_dateless_proof(temp_db, {'id': user, 'email': 'parent@example.com'},
                               today='2026-06-20')
    # ON settles the dateless pile -> fewer active rows than OFF (which keeps
    # the two dateless items as standalone "on your plate" rows).
    assert res['on']['active_count'] < res['off']['active_count']
    dropped = [d['title'] for d in res['on']['dropped_to_footer']]
    assert 'Volunteer sign-up sheet' in dropped     # uncovered -> footer
    assert 'Packing list' not in dropped            # covered -> nested, not dropped


def test_proof_is_read_only_on_the_seeded_store(temp_db, user):
    _seed(temp_db, user)
    before = temp_db.get_radar_items_for_user(user)   # should be empty (only obs)
    P.run_dateless_proof(temp_db, {'id': user, 'email': 'parent@example.com'},
                         today='2026-06-20')
    after = temp_db.get_radar_items_for_user(user)
    assert before == [] and after == []               # never wrote real items


def test_no_observations_is_a_clean_error(temp_db, user):
    res = P.run_dateless_proof(temp_db, {'id': user, 'email': 'parent@example.com'},
                               today='2026-06-20')
    assert 'error' in res and res['source_docs'] == 0


def test_source_coverage_passes_when_merge_collapses_duplicates(temp_db, user):
    # two per-kid session emails (same day, same camp) -> merge collapses to one
    # dated event, but BOTH source emails must remain covered (source coverage).
    temp_db.add_child(user, 'Jack')
    temp_db.add_child(user, 'Lucie')
    _obs(temp_db, user, {'title': "Jack's Camp Vega session", 'kind': 'dated',
                         'date': '2026-06-29', 'org': 'Camp Vega',
                         'kids': ['Jack']}, 'em-jack')
    _obs(temp_db, user, {'title': "Lucie's Camp Vega session", 'kind': 'dated',
                         'date': '2026-06-29', 'org': 'Camp Vega',
                         'kids': ['Lucie']}, 'em-lucie')
    res = P.run_dateless_proof(
        temp_db, {'id': user, 'email': 'parent@example.com'}, today='2026-06-20')
    sc = res['source_coverage']
    assert sc['ok'] is True                          # nothing real disappeared
    assert sc['missing_source_ids'] == []
    assert sc['merged_dated_events'] < sc['raw_dated_events']   # count dropped
