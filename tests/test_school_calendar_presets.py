"""A school-holiday preset must not match on a nickname.

FIX 2 (2026-09-01). The presets were keyed `eisenhower` and
`waverly-park`, so `preset_for_school('Eisenhower Middle School')` handed
the Hopkins, Minnesota calendar to any family anywhere, and the kid pin
put those closed days under their child's name. `find_calendar` folded
names the same way, so the stored shared row leaked the same way through
Remember / Coming Up.

One rule, `preset_applies(user_ctx, preset)`, used by BOTH lookups: a
generic preset applies only when (1) the family's inbox already carries
mail from the school's own sender domain, or (2) their stored timezone
matches the school's AND the typed name is the full name. Otherwise no
preset applies and nothing renders. Distinctive public names (ECFS) keep today's
behaviour. Avenues dates came from one parent's screenshot and stay
on that account.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_calendar as sc
import oneshot_digest
from database import Database


TODAY = '2026-08-31'
NY_NO_MAIL = {'timezone': 'America/New_York', 'sender_domains': set()}
HOPKINS_MAIL = {'timezone': 'America/New_York',
                'sender_domains': {'hopkinsschools.org'}}
EISENHOWER = sc.PRESETS['hopkins-eisenhower-2026-27']
WAVERLY = sc.PRESETS['fwisd-waverly-park-2026-27']
ECFS = sc.PRESETS['ecfs-2026-27']


def _db(tmp):
    return Database(db_path=os.path.join(tmp, 'presets.db'))


def _user(db, email='ny.family@example.com', tz='America/New_York',
          school='Eisenhower Middle School', kid='Sam'):
    uid = db.create_user(email, 'g-' + email, 'NY Family')
    try:
        db.update_user_timezone(uid, tz)
    except Exception:
        with db._connection() as conn:
            conn.execute('UPDATE users SET timezone = ? WHERE id = ?', (tz, uid))
            conn.commit()
    db.add_child(uid, kid, school=school)
    return uid


# ---------------------------------------------------------------------------
# preset shape
# ---------------------------------------------------------------------------

def test_generic_presets_are_marked_and_every_preset_has_domains():
    assert sc.preset_is_generic(EISENHOWER)
    assert not sc.preset_is_generic(WAVERLY)  # two-word distinctive name (2026-09-02)
    assert not sc.preset_is_generic(ECFS)
    assert not sc.preset_is_generic(sc.PRESETS['avenues-ny-2026-27'])
    for name, preset in sc.PRESETS.items():
        assert preset.get('domains'), name
        assert preset.get('timezone'), name
    # A single-word school_name is generic even without the marker.
    assert sc.preset_is_generic({'school_name': 'Lincoln', 'dates': ()})
    assert not sc.preset_is_generic({'school_name': 'Riverdale Country School'})


# ---------------------------------------------------------------------------
# preset_applies / preset_for_school
# ---------------------------------------------------------------------------

def test_eisenhower_typed_by_a_ny_family_with_no_hopkins_mail_is_no_preset():
    assert sc.preset_for_school('Eisenhower Middle School', user_ctx=NY_NO_MAIL) is None
    assert sc.preset_for_school('Eisenhower', user_ctx=NY_NO_MAIL) is None
    assert sc.preset_for_school('Eisenhower Elementary', user_ctx=NY_NO_MAIL) is None


def test_no_context_at_all_means_no_generic_preset():
    assert sc.preset_for_school('Eisenhower Middle School') is None
    # Waverly Park is a two-word distinctive name: not generic (2026-09-02).
    assert sc.preset_for_school('Waverly Park') is WAVERLY
    assert not sc.preset_applies(None, EISENHOWER)
    assert not sc.preset_applies({}, EISENHOWER)


def test_one_email_from_hopkinsschools_org_unlocks_the_preset():
    assert sc.preset_for_school('Eisenhower Middle School', user_ctx=HOPKINS_MAIL) is EISENHOWER
    sub = {'timezone': 'America/New_York',
           'sender_domains': {'mail.hopkinsschools.org'}}
    assert sc.preset_for_school('Eisenhower', user_ctx=sub) is EISENHOWER
    # A look-alike domain does not.
    fake = {'timezone': 'America/New_York',
            'sender_domains': {'hopkinsschools.org.evil.example', 'nothopkinsschools.org'}}
    assert sc.preset_for_school('Eisenhower', user_ctx=fake) is None


def test_matching_timezone_plus_full_name_unlocks_the_preset():
    chicago = {'timezone': 'America/Chicago', 'sender_domains': set()}
    assert sc.preset_for_school('Eisenhower Elementary Hopkins', user_ctx=chicago) is EISENHOWER
    assert sc.preset_for_school('Hopkins Eisenhower Elementary', user_ctx=chicago) is EISENHOWER
    # Nickname in the right timezone: still no (there is an Eisenhower in
    # Illinois too).
    assert sc.preset_for_school('Eisenhower Middle School', user_ctx=chicago) is None
    # Full name in the wrong timezone: no.
    assert sc.preset_for_school('Eisenhower Elementary Hopkins', user_ctx=NY_NO_MAIL) is None
    # Waverly Park, Fort Worth.
    assert sc.preset_for_school('Waverly Park Elementary FWISD', user_ctx=chicago) is WAVERLY
    assert sc.preset_for_school('Waverly Park', user_ctx=chicago) is WAVERLY


def test_ecfs_and_avenues_are_unchanged():
    assert sc.preset_for_school('ECFS') is ECFS
    assert sc.preset_for_school('Ethical Culture Fieldston School') is ECFS
    assert sc.preset_for_school('ecfs.org') is ECFS
    assert sc.preset_for_school('ECFS', user_ctx=NY_NO_MAIL) is ECFS
    assert sc.preset_for_school('Avenues The World School') is None
    assert sc.preset_for_school(
        'Avenues The World School',
        user_ctx={'email': 'grace.b.ormond@gmail.com',
                  'sender_domains': set()}) is sc.PRESETS['avenues-ny-2026-27']
    assert sc.preset_for_school('PS 87') is None


# ---------------------------------------------------------------------------
# find_calendar: the stored shared row obeys the same rule
# ---------------------------------------------------------------------------

def test_find_calendar_hides_a_generic_row_from_a_family_it_does_not_fit(tmp_path):
    db = _db(str(tmp_path))
    uid = _user(db, email='hopkins.family@example.com', school='Eisenhower Middle School')
    db.mark_email_processed(
        'm-hop', 'Welcome', 'office@hopkinsschools.org', user_id=uid)
    sc.apply_dates(
        db, 'Eisenhower Middle School', 'Eisenhower',
        [{'date': '2026-11-20', 'title': 'Own closure - school closed',
          'kind': 'no_school'}],
        source='web', feed_url='https://www.hopkinsschools.org/calendar',
        user_id=uid)
    assert db.get_school_calendar_by_key('eisenhower', uid) is not None
    # No account, no row — even for a context that would match the preset.
    assert sc.find_calendar(db, 'Eisenhower Middle School', user_ctx=NY_NO_MAIL) is None
    assert sc.find_calendar(db, 'Eisenhower') is None
    assert sc.find_calendar(db, 'Eisenhower Middle School', user_ctx=HOPKINS_MAIL) is None
    # The family whose inbox carries hopkinsschools.org mail reads its own copy.
    row = sc.find_calendar(
        db, 'Eisenhower Middle School', user_ctx=sc.user_context(db, uid))
    assert row and row['school_key'] == 'eisenhower'
    assert row['user_id'] == uid
    # A second family at a lookalike name does not see that copy.
    other = _user(db, email='other.ny@example.com', school='Eisenhower Middle School',
                  kid='Bea')
    assert sc.find_calendar(
        db, 'Eisenhower Middle School', user_ctx=sc.user_context(db, other)) is None
    # ECFS is still per account. No account sees nothing.
    assert sc.find_calendar(db, 'ECFS') is None
    assert sc.find_calendar(db, 'ECFS', user_ctx=NY_NO_MAIL) is None
    ecfs = _user(db, email='ecfs.family@example.com', school='ECFS', kid='Jack')
    sc.apply_dates(
        db, 'ECFS', 'Ethical Culture Fieldston School',
        [{'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
          'kind': 'no_school'}],
        source='web', feed_url='https://www.ecfs.org/ecfs-short-calendar/',
        user_id=ecfs)
    assert sc.find_calendar(
        db, 'ECFS', user_ctx=sc.user_context(db, ecfs)) is not None
    # The full name in the school's timezone gets its own copy, not theirs.
    chicago = _user(
        db, email='chicago.family@example.com', tz='America/Chicago',
        school='Eisenhower Elementary Hopkins', kid='June')
    sc.apply_dates(
        db, 'eisenhower', 'Eisenhower',
        [{'date': '2026-11-21', 'title': 'Chicago own closure - school closed',
          'kind': 'no_school'}],
        source='web', feed_url='https://www.hopkinsschools.org/chicago',
        user_id=chicago)
    own = sc.find_calendar(
        db, 'Eisenhower Elementary Hopkins', user_ctx=sc.user_context(db, chicago))
    assert own and own['school_key'] == 'eisenhower'
    assert own['id'] != row['id']
    assert sc.find_calendar(
        db, 'Eisenhower Elementary Hopkins', user_ctx=NY_NO_MAIL) is None


def test_seeder_still_sees_its_own_generic_row(tmp_path):
    db = _db(str(tmp_path))
    uid = _user(db, email='hopkins.boot@example.com', school='Eisenhower Middle School')
    db.mark_email_processed(
        'm-boot', 'Welcome', 'office@hopkinsschools.org', user_id=uid)
    assert sc.seed_presets_for_user(db, uid, db.get_user_children(uid)) == 0
    # A shared date list is not copied, so a second boot still writes nothing.
    assert sc.seed_all_presets(db) == 0


# ---------------------------------------------------------------------------
# End to end on a real SQLite: context read off the family's own tables
# ---------------------------------------------------------------------------

def test_user_context_reads_timezone_and_seen_sender_domains(tmp_path):
    db = _db(str(tmp_path))
    uid = _user(db)
    ctx = sc.user_context(db, uid)
    assert ctx['timezone'] == 'America/New_York'
    assert ctx['sender_domains'] == set()
    db.mark_email_processed('m1', 'Spirit week', 'Eisenhower Office <office@hopkinsschools.org>',
                            user_id=uid)
    ctx = sc.user_context(db, uid)
    assert 'hopkinsschools.org' in ctx['sender_domains']


def test_ny_family_gets_no_hopkins_holidays_until_the_school_writes(tmp_path):
    db = _db(str(tmp_path))
    uid = _user(db)
    children = db.get_user_children(uid)
    assert sc.seed_all_presets(db) == 0

    # Nothing seeds, nothing resolves, nothing merges, no kid is pinned.
    assert sc.seed_presets_for_user(db, uid, children) == 0
    assert sc.calendars_for_user(db, uid) == []
    assert db.list_school_calendars_for_user(uid) == []
    parsed = sc.merge_published_school_days(
        {'events': [], 'action_items': []}, children, TODAY,
        user_ctx=sc.user_context(db, uid))
    assert parsed['events'] == []
    parsed = oneshot_digest.recover_published_school_days(
        {'events': [], 'action_items': []}, children, TODAY,
        user_ctx=sc.user_context(db, uid))
    assert parsed['events'] == []
    # And with no context handed in at all (fail closed).
    parsed = sc.merge_published_school_days(
        {'events': [], 'action_items': []}, children, TODAY)
    assert parsed['events'] == []

    # One processed email from the school's own domain and the family is
    # a Hopkins family: the preset applies and the kid pin is theirs.
    db.mark_email_processed('m1', 'Welcome back', 'office@hopkinsschools.org', user_id=uid)
    ctx = sc.user_context(db, uid)
    assert sc.seed_presets_for_user(db, uid, children) == 0
    parsed = sc.merge_published_school_days(
        {'events': [], 'action_items': []}, children, TODAY, user_ctx=ctx)
    assert parsed['events'] == []
    sc.apply_dates(
        db, 'Eisenhower Middle School', 'Eisenhower',
        [{'date': '2026-09-07', 'title': 'Labor Day, no school',
          'kind': 'no_school'}],
        source='web', feed_url='https://www.hopkinsschools.org/calendar',
        user_id=uid)
    parsed = sc.merge_stored_school_days(
        db, uid, {'events': [], 'action_items': []}, children, TODAY)
    assert parsed['events']
    assert all(ev['child'] == 'Sam' for ev in parsed['events'])
    assert all(ev['_school_calendar'] for ev in parsed['events'])


def test_recover_published_school_days_defaults_to_no_context():
    """The oneshot seam without a family context adds nothing for a
    generic school (no db, no user) — never another state's holidays."""
    children = [{'name': 'Sam', 'school': 'Eisenhower Middle School'}]
    parsed = oneshot_digest.recover_published_school_days(
        {'events': [], 'action_items': []}, children, TODAY)
    assert parsed['events'] == []
    # ECFS is not copied from the shared list either. The family fetches it.
    parsed = oneshot_digest.recover_published_school_days(
        {'events': [], 'action_items': []},
        [{'name': 'Jack', 'school': 'ECFS'}], TODAY)
    assert parsed['events'] == []
