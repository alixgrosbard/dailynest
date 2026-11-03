"""Fold K-12 tails so one saved calendar reaches both roster strings.

Kristen typed Walnut Acres Elementary School; Patricia typed Walnut Acres.
Little Acres is the children's center — a different calendar. No new flag.
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database
import database_pg
import school_calendar as sc
from database import Database


THANKSGIVING = {
    'date': '2026-11-26',
    'title': 'Thanksgiving - school closed',
    'kind': 'no_school',
}
WINTER = {
    'date': '2026-12-24',
    'title': 'Winter break - school closed',
    'kind': 'no_school',
}


def _db(tmp):
    return Database(db_path=os.path.join(tmp, 'cal.db'))


def test_walnut_acres_elementary_folds_to_walnut_acres():
    assert sc.school_key('Walnut Acres Elementary School') == 'walnut-acres'
    assert sc.school_key('Walnut Acres') == 'walnut-acres'
    assert sc.school_key('walnut-acres-elementary-school') == 'walnut-acres'


def test_little_acres_is_childrens_center_not_elementary():
    center = sc.school_key("Walnut Acres Children's Center")
    little = sc.school_key('Little Acres')
    elem = sc.school_key('Walnut Acres Elementary School')
    assert little == center
    assert elem != center
    assert sc.school_key('Walnut Acres') != little


def test_ais_is_not_ain():
    ais = sc.school_key('Atlanta International School')
    ain = sc.school_key('Atlanta International Nursery')
    assert ais != ain
    assert ais == sc.school_key('Atlanta International School (AIS)')
    assert ain == sc.school_key('Atlanta International Nursery (AIN)')
    assert 'nursery' in ain
    assert 'nursery' not in ais


def test_germantown_academy_stays_academy():
    assert sc.school_key('Germantown Academy') == 'germantown-academy'
    assert sc.school_key('Germantown Academy') != 'germantown'


def test_st_pauls_day_school_does_not_become_st_paul():
    key = sc.school_key("St Paul's Day School")
    assert key != 'st-paul'
    assert 'day' in key
    assert key == 'st-pauls-day-school'


def test_fold_false_keeps_legacy_ecfs_slug():
    assert sc.school_key('ECFS', fold=False) == 'ethical-culture-fieldston-school'
    assert sc.school_key('ECFS') == 'ethical-culture-fieldston'
    keys = sc.roster_calendar_keys('ECFS')
    assert 'ethical-culture-fieldston' in keys
    assert 'ethical-culture-fieldston-school' in keys


def test_guess_domain_ecfs():
    assert sc.guess_domain('ECFS') == 'ecfs.org'
    assert sc.guess_domain('Ethical Culture Fieldston School') == 'ecfs.org'
    assert sc.guess_domain('The Dalton School') == 'dalton.org'
    assert sc.guess_domain('Horace Mann School') == 'horacemann.org'


def test_kristen_and_patricia_keep_separate_calendars(tmp_path):
    """The same folded school name is still two calendars."""
    db = _db(str(tmp_path))
    kristen = db.create_user('kwalsh686@example.com', 'g-k', 'Kristen')
    patricia = db.create_user('patryfa@example.com', 'g-p', 'Patricia')
    db.add_child(kristen, 'Eloise', school='Walnut Acres Elementary School')
    db.add_child(patricia, 'Ellie', school='Walnut Acres')
    cal_id = db.upsert_school_calendar(
        school_key='walnut-acres-elementary-school',
        school_name='Walnut Acres Elementary School',
        source='web', status='active', user_id=kristen)
    db.replace_school_calendar_events(
        cal_id, [THANKSGIVING, WINTER], merge=False)
    kinds = sorted(sc.STRUCTURE_KINDS)
    ek = db.get_school_calendar_events_for_user(kristen, kinds=kinds)
    ep = db.get_school_calendar_events_for_user(patricia, kinds=kinds)
    assert len(ek) == 2
    assert ep == []
    cals_k = db.list_school_calendars_for_user(kristen)
    cals_p = db.list_school_calendars_for_user(patricia)
    assert len(cals_k) == 1 and cals_p == []
    assert cals_k[0]['id'] == cal_id
    assert cals_k[0]['user_id'] == kristen


def test_little_acres_does_not_share_elementary_calendar(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-parent', 'Parent')
    ctx = {'user_id': uid}
    sc.apply_dates(
        db, 'Walnut Acres Elementary School',
        'Walnut Acres Elementary School', [THANKSGIVING], source='web',
        user_id=uid)
    sc.apply_dates(
        db, 'Little Acres', "Walnut Acres Children's Center",
        [WINTER], source='web', user_id=uid)
    elem = sc.find_calendar(db, 'Walnut Acres Elementary School', user_ctx=ctx)
    center = sc.find_calendar(db, 'Little Acres', user_ctx=ctx)
    assert elem['id'] != center['id']
    assert sc.find_calendar(db, 'Walnut Acres', user_ctx=ctx)['id'] == elem['id']


def test_coverage_same_key_as_lists_the_other_roster_string(tmp_path):
    db = _db(str(tmp_path))
    kristen = db.create_user('kwalsh686@example.com', 'g-k2', 'Kristen')
    patricia = db.create_user('patryfa@example.com', 'g-p2', 'Patricia')
    db.add_child(kristen, 'Eloise', school='Walnut Acres Elementary School')
    db.add_child(patricia, 'Ellie', school='Walnut Acres')
    sc.apply_dates(
        db, 'Walnut Acres Elementary School',
        'Walnut Acres Elementary School', [THANKSGIVING], source='web',
        user_id=kristen)
    rows = db.school_calendar_coverage()
    by_school = {r['school']: r for r in rows}
    assert (by_school['Walnut Acres Elementary School']['school_key']
            == by_school['Walnut Acres']['school_key'])
    assert 'Walnut Acres' in by_school[
        'Walnut Acres Elementary School']['same_key_as']
    assert 'Walnut Acres Elementary School' in by_school[
        'Walnut Acres']['same_key_as']


def test_apply_dates_rekeys_old_slug_to_canonical(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-rekey', 'Parent')
    old = 'walnut-acres-elementary-school'
    cal_id = db.upsert_school_calendar(
        school_key=old, school_name='Walnut Acres Elementary School',
        source='web', status='active', user_id=uid)
    cal = sc.apply_dates(
        db, 'Walnut Acres Elementary School',
        'Walnut Acres Elementary School', [THANKSGIVING], source='web',
        user_id=uid)
    assert cal['school_key'] == 'walnut-acres'
    assert cal['id'] == cal_id
    assert db.get_school_calendar_by_key(old, uid) is None
    assert db.get_school_calendar_by_key('walnut-acres', uid)['id'] == cal_id


def test_apply_dates_does_not_clobber_existing_canonical(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-clobber', 'Parent')
    canon_id = db.upsert_school_calendar(
        school_key='walnut-acres', school_name='Walnut Acres',
        source='web', status='active', user_id=uid)
    old_id = db.upsert_school_calendar(
        school_key='walnut-acres-elementary-school',
        school_name='Walnut Acres Elementary School',
        source='web', status='active', user_id=uid)
    cal = sc.apply_dates(
        db, 'Walnut Acres Elementary School',
        'Walnut Acres Elementary School', [THANKSGIVING], source='web',
        user_id=uid)
    assert cal['id'] == canon_id
    assert cal['id'] != old_id
    leftover = db.get_school_calendar_by_key(
        'walnut-acres-elementary-school', uid)
    assert leftover and leftover['id'] == old_id


def test_find_calendar_old_edgemont_slug(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-edge', 'Parent')
    cal_id = db.upsert_school_calendar(
        school_key='edgemont-elementary-school',
        school_name='Edgemont Elementary School', status='active',
        user_id=uid)
    hit = sc.find_calendar(db, 'Edgemont', user_ctx={'user_id': uid})
    assert hit and hit['id'] == cal_id


def test_list_user_ids_for_school_either_slug(tmp_path):
    db = _db(str(tmp_path))
    kristen = db.create_user('kwalsh686@example.com', 'g-k3', 'Kristen')
    patricia = db.create_user('patryfa@example.com', 'g-p3', 'Patricia')
    db.add_child(kristen, 'Eloise', school='Walnut Acres Elementary School')
    db.add_child(patricia, 'Ellie', school='Walnut Acres')
    ids_a = set(db.list_user_ids_for_school('walnut-acres'))
    ids_b = set(db.list_user_ids_for_school('walnut-acres-elementary-school'))
    ids_c = set(db.list_user_ids_for_school('Walnut Acres'))
    assert ids_a == ids_b == ids_c == {kristen, patricia}


def test_both_backends_list_school_calendars_for_user_uses_shared_helper():
    assert 'calendars_for_user' in inspect.getsource(
        database.Database.list_school_calendars_for_user)
    assert 'calendars_for_user' in inspect.getsource(
        database_pg.PostgresDatabase.list_school_calendars_for_user)


def test_roster_calendar_keys_includes_stored_old_slug():
    stored = [{
        'school_key': 'walnut-acres-elementary-school',
        'school_name': 'Walnut Acres Elementary School',
    }]
    keys = sc.roster_calendar_keys('Walnut Acres', stored_calendars=stored)
    assert 'walnut-acres' in keys
    assert 'walnut-acres-elementary-school' in keys
