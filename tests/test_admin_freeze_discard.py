"""Reject a parked letter without restarting the site.

docs/DIGEST_NORTHSTAR.md §10, second corollary:

    There must be a way to reject a parked letter and rebuild it without
    restarting the site. Today that requires an environment change, i.e.
    a restart -- at exactly the hour when a restart kills other families'
    letters mid-write. A parked letter you cannot discard is a parked
    letter you will ship against your judgement.

The env path (FREEZE_DISCARD_HOLDS) still exists and still works; it just
costs a restart, and parked letters exist precisely when a restart is
forbidden. This is the same operation through the door instead.

Discard is deliberately NOT delete: the row is marked superseded, so the
next freeze tick rebuilds the letter (and if the lead window has closed,
the slot builds it normally). The family is never left with nothing --
north star Q1, could this remove something real.
"""
from unittest import mock

import pytest

import first_letter_freeze as flf
import web_server


KEY = 'test-admin-key'


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


def _freeze_row(hold_id='268', email='mimi@example.com'):
    return {'id': hold_id, 'user_email': email, 'status': 'held',
            'reasons': flf.REASON_PREFIX + '|{"release_at": "x"}'}


@pytest.fixture
def db(monkeypatch):
    d = mock.MagicMock()
    d.list_held_digests.return_value = [_freeze_row()]
    d.transition_held_digest_status.return_value = True
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: d)
    return d


class TestAuth:
    def test_no_key_is_404(self, client, db):
        r = client.post('/admin/freeze/discard', data={'id': '268'})
        assert r.status_code == 404
        db.transition_held_digest_status.assert_not_called()

    def test_wrong_key_is_404(self, client, db):
        r = client.post('/admin/freeze/discard?key=nope', data={'id': '268'})
        assert r.status_code == 404
        db.transition_held_digest_status.assert_not_called()

    def test_unset_admin_key_fails_closed(self, client, db, monkeypatch):
        monkeypatch.delenv('ADMIN_KEY', raising=False)
        r = client.post('/admin/freeze/discard?key=', data={'id': '268'})
        assert r.status_code == 404
        db.transition_held_digest_status.assert_not_called()

    def test_header_auth_works(self, client, db):
        r = client.post('/admin/freeze/discard', data={'id': '268'},
                        headers={'X-Admin-Key': KEY})
        assert r.status_code == 200


class TestDiscard:
    def test_supersedes_the_row(self, client, db):
        r = client.post(f'/admin/freeze/discard?key={KEY}',
                        data={'id': '268'})
        assert r.status_code == 200
        assert r.get_json()['ok'] is True
        db.transition_held_digest_status.assert_called_once_with(
            '268', 'held', 'superseded')

    def test_never_deletes(self, client, db):
        """Superseded, not deleted: the next tick rebuilds."""
        client.post(f'/admin/freeze/discard?key={KEY}', data={'id': '268'})
        for name in ('delete_held_digest', 'delete_hold'):
            if hasattr(db, name):
                getattr(db, name).assert_not_called()
        args = db.transition_held_digest_status.call_args[0]
        assert args[1:] == ('held', 'superseded')

    def test_id_is_required(self, client, db):
        r = client.post(f'/admin/freeze/discard?key={KEY}', data={})
        assert r.status_code == 400
        db.transition_held_digest_status.assert_not_called()

    def test_unknown_id_is_404(self, client, db):
        r = client.post(f'/admin/freeze/discard?key={KEY}',
                        data={'id': '999'})
        assert r.status_code == 404
        db.transition_held_digest_status.assert_not_called()


class TestRefusesNonFreezeRows:
    def test_a_non_freeze_hold_is_refused(self, client, db):
        """Send-hold review rows and Betty-class holds are not ours."""
        db.list_held_digests.return_value = [
            {'id': '268', 'user_email': 'x@y.com', 'status': 'held',
             'reasons': 'size_warn|title_repeat'}]
        r = client.post(f'/admin/freeze/discard?key={KEY}',
                        data={'id': '268'})
        assert r.status_code == 409
        db.transition_held_digest_status.assert_not_called()

    def test_an_automatic_advance_snapshot_can_be_emergency_stopped(
            self, client, db):
        db.list_held_digests.return_value = [{
            'id': '268', 'user_email': 'x@y.com', 'status': 'held',
            'reasons': flf.ADVANCE_SNAPSHOT_PREFIX
                       + '|{"release_at":"later"}',
        }]
        r = client.post(f'/admin/freeze/discard?key={KEY}',
                        data={'id': '268'})
        assert r.status_code == 200
        db.transition_held_digest_status.assert_called_once_with(
            '268', 'held', 'superseded')

    def test_already_released_is_409_not_500(self, client, db):
        db.transition_held_digest_status.return_value = False
        r = client.post(f'/admin/freeze/discard?key={KEY}',
                        data={'id': '268'})
        assert r.status_code == 409

    def test_db_error_is_reported_not_swallowed(self, client, db):
        db.list_held_digests.side_effect = RuntimeError('db down')
        r = client.post(f'/admin/freeze/discard?key={KEY}',
                        data={'id': '268'})
        assert r.status_code == 500
        assert 'discard failed' in r.get_json()['error']


class TestAdvanceSnapshotVisibility:
    def test_list_shows_advance_metadata_without_a_view_or_edit_door(
            self, client, db):
        db.list_held_digests.return_value = [{
            'id': '900', 'user_email': 'alixgrosbard@gmail.com',
            'subject': 'DailyNest', 'status': 'held',
            'created_at': '2026-09-01 02:00:00',
            'reasons': flf.ADVANCE_SNAPSHOT_PREFIX
                       + '|{"release_at":"2026-09-01T11:01:00+00:00"}',
        }]

        response = client.get(f'/admin/freeze?key={KEY}')

        assert response.status_code == 200
        row = response.get_json()['frozen'][0]
        assert row['id'] == '900'
        assert row['automatic_advance_snapshot'] is True
        assert row['view'] is None
        assert row['editable'] is False
        assert row['discard'] == '/admin/freeze/discard?id=900'

    def test_advance_snapshot_stays_out_of_view_and_edit(self, client, db):
        row = {
            'id': '900', 'user_email': 'alixgrosbard@gmail.com',
            'status': 'held', 'html': '<p>private snapshot</p>',
            'reasons': flf.ADVANCE_SNAPSHOT_PREFIX
                       + '|{"release_at":"later"}',
        }
        db.get_held_digest.return_value = row

        view = client.get(f'/admin/freeze/view?key={KEY}&id=900')
        edit = client.post(
            f'/admin/freeze/edit?key={KEY}',
            data={'id': '900', 'html': '<p>changed</p>'})

        assert view.status_code == 404
        assert edit.status_code == 409
