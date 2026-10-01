"""Families we placed for weather by hand (Alix, 2026-09-27).

The seed fills an empty ZIP, marks it as our guess, and never touches a
ZIP the family typed.
"""
import pytest

import school_location
import weather_zip_seed
from database import Database

LISTED = 'ypearse@gmail.com'
STRANGER = 'stranger.parent@example.com'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'seed.db'))


def _user(db, email, **updates):
    uid = db.create_user(email, 'g-' + email, 'Sam')
    if updates:
        db.update_user(uid, **updates)
    return uid


def _stamp(db):
    with db._connection() as conn:
        weather_zip_seed.stamp_sqlite(conn)
        conn.commit()


def test_empty_zip_gets_the_seed_as_our_guess(db):
    uid = _user(db, LISTED)
    _stamp(db)
    user = db.get_user(uid)
    assert user['zip_code'] == '75034'
    assert user['zip_code_source'] == 'admin'
    assert school_location.resolve_zip(user) == ('75034', 'admin')


def test_a_typed_zip_is_never_overwritten(db):
    uid = _user(db, LISTED, zip_code='75035', zip_code_source='typed')
    _stamp(db)
    user = db.get_user(uid)
    assert user['zip_code'] == '75035'
    assert user['zip_code_source'] == 'typed'


def test_email_match_ignores_case(db):
    uid = _user(db, 'YPearse@Gmail.com')
    _stamp(db)
    assert db.get_user(uid)['zip_code'] == '75034'


def test_unlisted_family_untouched(db):
    uid = _user(db, STRANGER)
    _stamp(db)
    assert not db.get_user(uid).get('zip_code')


def test_runs_twice_without_change(db):
    uid = _user(db, LISTED)
    _stamp(db)
    _stamp(db)
    assert db.get_user(uid)['zip_code'] == '75034'


@pytest.mark.sqlite_only("re-runs the SQLite boot (_initialized_dbs) to prove the seed applies on restart")
def test_boot_applies_the_seed(tmp_path):
    path = str(tmp_path / 'boot.db')
    db = Database(db_path=path)
    uid = _user(db, LISTED)
    for key in [k for k in Database._initialized_dbs if path in str(k)]:
        Database._initialized_dbs.discard(key)
    Database(db_path=path)          # a restart (new process) runs boot again
    assert db.get_user(uid)['zip_code'] == '75034'


def test_every_seed_zip_is_five_digits():
    for email, zip_code in weather_zip_seed.FAMILY_ZIPS.items():
        assert email == email.lower()
        assert len(zip_code) == 5 and zip_code.isdigit(), email


def test_unusable_guess_is_replaced(db):
    uid = _user(db, LISTED, zip_code='75033', zip_code_source='admin')
    _stamp(db)
    assert db.get_user(uid)['zip_code'] == '75034'


def test_typed_zip_matching_old_guess_is_kept(db):
    uid = _user(db, LISTED, zip_code='75033', zip_code_source='typed')
    _stamp(db)
    assert db.get_user(uid)['zip_code'] == '75033'
