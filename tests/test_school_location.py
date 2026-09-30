"""Where a family is when they have not typed a ZIP (2026-09-20).

Founder, told that a school name is a name and not a place: "you can
deduce the location by school, consider it home." So a registered
school's ZIP places the family for the weather line.

What these tests hold, which is the whole reason the module is allowed
to make this deduction at all:

  1. A typed ZIP always wins and the school is never consulted.
  2. A school we cannot place contributes nothing. No geocoding a bare
     school name -- "Riverside Elementary" exists in dozens of states.
  3. A one-word name is a word, not an institution.
  4. A school on the other side of the country wearing the same name is
     refused, not used.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_location as sl


def _scratch_overlay(tmpdir):
    """Point the admin overlay at a scratch dir and forget what we read."""
    os.environ['DATABASE_PATH'] = os.path.join(str(tmpdir), 'x.db')
    sl._OVERLAY_MEMO['loaded'] = False
    sl._OVERLAY_MEMO['data'] = {}


# ---- a typed ZIP is the whole answer ------------------------------------

def test_a_typed_zip_wins_and_the_school_is_never_read(tmpdir):
    _scratch_overlay(tmpdir)
    user = {'zip_code': '10024', 'timezone': 'America/New_York'}
    kids = [{'school': 'Ethical Culture Fieldston School'}]
    assert sl.resolve_zip(user, kids) == ('10024', 'typed')


def test_a_malformed_typed_zip_falls_through_to_the_school(tmpdir):
    _scratch_overlay(tmpdir)
    user = {'zip_code': 'not a zip', 'timezone': 'America/New_York'}
    kids = [{'school': 'Ethical Culture Fieldston School'}]
    assert sl.resolve_zip(user, kids) == ('10023', 'school')


# ---- placing a school ---------------------------------------------------

def test_a_known_school_places_the_family(tmpdir):
    _scratch_overlay(tmpdir)
    assert sl.zip_for_school('Ethical Culture Fieldston School') == '10023'
    # Through the alias table we already own, so what a parent typed
    # ("ECFS", "Ethical Culture") lands on the same campus.
    assert sl.zip_for_school('ECFS') == '10023'
    assert sl.zip_for_school('ethical culture') == '10023'


def test_a_school_we_have_not_placed_contributes_nothing(tmpdir):
    _scratch_overlay(tmpdir)
    for unknown in ('Munsey Park Elementary', 'Keewaydin Elementary',
                    'Sacred Heart', 'PS 198', '', None):
        assert sl.zip_for_school(unknown) is None


def test_a_one_word_name_is_a_word_not_a_place(tmpdir):
    _scratch_overlay(tmpdir)
    sl.remember_school_zip('Riverside', '10024')
    assert sl.is_distinctive('Riverside') is False
    # No timezone to agree with it, so it cannot place anybody.
    assert sl.zip_for_school('Riverside') is None
    # A family whose own timezone agrees is the one way through.
    assert sl.zip_for_school('Riverside', timezone='America/New_York') == '10024'
    assert sl.zip_for_school('Riverside', timezone='America/Los_Angeles') is None


def test_a_school_in_the_wrong_timezone_is_refused(tmpdir):
    _scratch_overlay(tmpdir)
    # Breck is in Minnesota. A family on Pacific time who typed that name
    # is a collision, not a commute.
    assert sl.zip_for_school('Breck School') == '55422'
    assert sl.zip_for_school('Breck School',
                             timezone='America/Chicago') == '55422'
    assert sl.zip_for_school('Breck School',
                             timezone='America/Los_Angeles') is None


def test_an_unknown_timezone_never_blocks_a_distinctive_school(tmpdir):
    _scratch_overlay(tmpdir)
    assert sl.zip_for_school('Ethical Culture Fieldston School',
                             timezone='Europe/London') == '10023'
    assert sl.zip_for_school('Ethical Culture Fieldston School',
                             timezone='') == '10023'


# ---- the household ------------------------------------------------------

def test_the_first_school_we_can_place_settles_it(tmpdir):
    _scratch_overlay(tmpdir)
    user = {'timezone': 'America/New_York'}
    kids = [{'school': 'Some School Nobody Placed'},
            {'school': 'Ethical Culture Fieldston School'}]
    assert sl.resolve_zip(user, kids) == ('10023', 'school')


def test_a_family_with_no_placeable_school_gets_nothing(tmpdir):
    _scratch_overlay(tmpdir)
    user = {'timezone': 'America/New_York'}
    assert sl.resolve_zip(user, [{'school': 'Keewaydin Elementary'}]) == (None, '')
    assert sl.resolve_zip(user, [{'school': ''}]) == (None, '')
    assert sl.resolve_zip(user, []) == (None, '')
    assert sl.resolve_zip({}, None) == (None, '')


# ---- placing one by hand ------------------------------------------------

def test_a_school_can_be_placed_without_a_deploy(tmpdir):
    _scratch_overlay(tmpdir)
    assert sl.zip_for_school('Keewaydin Elementary') is None
    assert sl.remember_school_zip('Keewaydin Elementary', '55410')
    assert sl.zip_for_school('Keewaydin Elementary') == '55410'
    # And it survives the process forgetting.
    sl._OVERLAY_MEMO['loaded'] = False
    sl._OVERLAY_MEMO['data'] = {}
    assert sl.zip_for_school('Keewaydin Elementary') == '55410'


def test_a_malformed_zip_is_never_stored(tmpdir):
    _scratch_overlay(tmpdir)
    for junk in ('1234', 'abcde', '', None, '100245'):
        assert sl.remember_school_zip('Keewaydin Elementary', junk) is None
    assert sl.zip_for_school('Keewaydin Elementary') is None


def test_an_overlay_entry_beats_the_built_in_list(tmpdir):
    _scratch_overlay(tmpdir)
    sl.remember_school_zip('Ethical Culture Fieldston School', '10471')
    assert sl.zip_for_school('Ethical Culture Fieldston School') == '10471'


def test_a_corrupt_overlay_file_is_survivable(tmpdir):
    _scratch_overlay(tmpdir)
    import app_state
    app_state.set(sl.OVERLAY_KEY, '{ not json at all')
    sl._OVERLAY_MEMO['loaded'] = False
    assert sl.zip_for_school('Ethical Culture Fieldston School') == '10023'


# ---- the letter ---------------------------------------------------------

def test_the_letter_places_a_family_by_their_school(tmpdir, monkeypatch):
    import weather_line as wl
    from digest_sender import DigestSender
    from database import Database

    monkeypatch.setenv(wl.FLAG, '1')
    monkeypatch.delenv(wl.ACCOUNTS_ENV, raising=False)
    _scratch_overlay(tmpdir)

    db = Database(db_path=os.path.join(tempfile.mkdtemp(), 'school.db'))
    email = 'alixgrosbard@gmail.com'
    user_id = db.create_user(email, 'google-school', 'A')
    db.add_child(user_id=user_id, name='Lucie',
                 school='Ethical Culture Fieldston School')

    asked = {}

    def _fake_line(zip_code, day, evening=False, **kw):
        asked['zip'] = zip_code
        return 'Today: 58° at drop-off, 71° by pickup, dry. Jacket.'

    monkeypatch.setattr(wl, 'line_for', _fake_line)
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = email

    assert sender._one_brain_weather_sentence().startswith('Today: ')
    assert asked['zip'] == '10023'


# ---- the overlay lives in the database, not on the disk -------------------

def test_the_overlay_is_one_app_state_row_and_no_file(tmpdir):
    import app_state
    _scratch_overlay(tmpdir)
    assert sl.remember_school_zip('Keewaydin Elementary', '55410')
    stored = app_state.get_json(sl.OVERLAY_KEY)
    assert stored['keewaydin elementary']['zip'] == '55410'
    assert not os.path.exists(sl._legacy_overlay_path())


def test_a_legacy_overlay_file_is_carried_across_once_then_ignored(tmpdir):
    import json
    import app_state
    _scratch_overlay(tmpdir)
    with open(sl._legacy_overlay_path(), 'w') as fh:
        json.dump({'keewaydin elementary': '55410'}, fh)
    assert sl.zip_for_school('Keewaydin Elementary') == '55410'
    assert app_state.get_json(sl.OVERLAY_KEY) == {
        'keewaydin elementary': '55410'}
    # The file changes, the memo is dropped: the database row still wins.
    with open(sl._legacy_overlay_path(), 'w') as fh:
        json.dump({'keewaydin elementary': '99999'}, fh)
    sl._OVERLAY_MEMO['loaded'] = False
    assert sl.zip_for_school('Keewaydin Elementary') == '55410'


def test_an_unreadable_database_is_an_empty_overlay_and_is_not_remembered(
        tmpdir, monkeypatch):
    import app_state
    _scratch_overlay(tmpdir)
    sl.remember_school_zip('Keewaydin Elementary', '55410')
    sl._OVERLAY_MEMO['loaded'] = False
    real = app_state.get_json

    def boom(*a, **k):
        raise RuntimeError('database is locked')
    monkeypatch.setattr(app_state, 'get_json', boom)
    assert sl.zip_for_school('Keewaydin Elementary') is None
    monkeypatch.setattr(app_state, 'get_json', real)
    assert sl.zip_for_school('Keewaydin Elementary') == '55410'


def test_a_failed_overlay_write_returns_false(tmpdir, monkeypatch):
    import app_state
    _scratch_overlay(tmpdir)

    def boom(*a, **k):
        raise RuntimeError('database is locked')
    monkeypatch.setattr(app_state, 'set_json', boom)
    assert sl.remember_school_zip('Keewaydin Elementary', '55410') is None
    assert sl.remember_school_location('Keewaydin Elementary', '55410') is False


def test_an_unreadable_overlay_is_never_overwritten_by_one_new_school(
        tmpdir, monkeypatch):
    """A writer that cannot read the overlay must save nothing: saving just
    the new school would wipe every other school placed by hand."""
    import app_state
    _scratch_overlay(tmpdir)
    sl.remember_school_zip('Keewaydin Elementary', '55410')
    real = app_state.get_json

    def boom(*a, **k):
        raise RuntimeError('database is locked')
    monkeypatch.setattr(app_state, 'get_json', boom)
    assert sl.remember_school_zip('Riverside School', '10024') is None
    assert sl.remember_school_location('Breck School', '55422') is False
    monkeypatch.setattr(app_state, 'get_json', real)
    sl._OVERLAY_MEMO['loaded'] = False
    assert sl.zip_for_school('Keewaydin Elementary') == '55410'


def test_a_writer_reads_fresh_not_a_stale_memo(tmpdir):
    """Another box may have placed a school since this process memoized the
    overlay; a write here must keep it."""
    import app_state
    _scratch_overlay(tmpdir)
    sl.remember_school_zip('Keewaydin Elementary', '55410')
    sl.zip_for_school('Keewaydin Elementary')  # memo loaded
    stored = app_state.get_json(sl.OVERLAY_KEY)
    stored['breck school'] = {'zip': '55422', 'city': '', 'state': '',
                              'source': 'admin', 'school': 'Breck School'}
    app_state.set_json(sl.OVERLAY_KEY, stored)  # the "other box"
    sl.remember_school_zip('Riverside School', '10024')
    after = app_state.get_json(sl.OVERLAY_KEY)
    assert {'keewaydin elementary', 'breck school'} <= set(after)
