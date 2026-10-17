"""School-items gap finder: families whose briefings lack school items."""
import os
import uuid
from datetime import date

from database import Database
import school_items_gap as g
import school_calendar as sc


AS_OF = date(2026, 8, 16)


def _db(tmp):
    return Database(db_path=os.path.join(tmp, 'gap.db'))


def _uid(db, email, school, child='Sam', google=None):
    uid = db.create_user(email, google or ('g-' + uuid.uuid4().hex[:10]), 'Pat')
    db.add_child(uid, child, school=school)
    return uid


def _mail(db, uid, n=3):
    for i in range(n):
        db.mark_email_processed(
            'm-%s-%s' % (uid[:8], i), 'Hello', 'teacher@school.org', uid)


def _digest(db, uid, html='<p>Soccer practice Thursday</p>'):
    db.log_digest(2, 1, html, user_id=uid, subject='DailyNest')


def _event(db, uid, title, start='2026-09-10'):
    eid = 'e-' + uuid.uuid4().hex[:12]
    db.add_pending_event(eid, title, start, user_id=uid, child_name='Sam')
    return eid


def _action(db, uid, task, deadline='2026-09-08'):
    iid = 'a-' + uuid.uuid4().hex[:12]
    db.add_action_item(iid, task, uid, deadline=deadline, child_name='Sam')
    return iid


def _by_email(report, email):
    for r in report['families']:
        if r['email'] == email:
            return r
    return None


def test_lexicon_hits_first_day_not_soccer():
    assert g.is_schoolish('First day of school')
    assert g.is_schoolish('Phase-in Wednesday')
    assert g.is_schoolish('No school — Yom Kippur')
    assert g.is_schoolish('Early dismissal 12:30')
    assert not g.is_schoolish('Soccer practice at the park')
    assert not g.is_schoolish('Holiday party RSVP')
    assert not g.is_schoolish('Spring break camp deposit')


def test_school_name_token_match():
    toks = g.school_tokens('Ethical Culture Fieldston School')
    assert 'fieldston' in toks
    assert 'school' not in toks
    assert g.is_schoolish('Fieldston picnic on the lawn', toks)
    assert not g.is_schoolish('Soccer practice', toks)


def test_junk_school_names():
    assert g.is_junk_school('elementary')
    assert g.is_junk_school('Donald')
    assert g.is_junk_school('Jack', child_first_names=['Jack', 'Lucie'])
    assert g.is_junk_school('Gmail')
    assert g.is_junk_school('ab')
    assert not g.is_junk_school('The Dalton School')
    assert not g.is_junk_school('PS 87')
    assert not g.is_junk_school('ECFS')


def test_window_is_school_year_through_plus_90():
    start, end = g.window_bounds(AS_OF)
    assert start == '2026-08-01'
    assert end == '2026-11-14'


def test_act_family_has_mail_and_no_school_items(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'act@example.com', 'The Dalton School')
    _mail(db, uid)
    _digest(db, uid)
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'act@example.com')
    assert row['bucket'] == 'act'
    assert report['act_on'] == ['act@example.com']
    assert row['calendar_covered'] is False


def test_ok_when_first_day_is_visible(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'ok@example.com', 'The Dalton School')
    _mail(db, uid)
    _digest(db, uid)
    _event(db, uid, 'First day of school', '2026-09-10')
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'ok@example.com')
    assert row['bucket'] == 'ok'
    assert row['ok_reason'] == 'visible_mail'
    assert row['n_visible_schoolish'] == 1


def test_ok_via_digest_html_without_persisted_row(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'html@example.com', 'The Dalton School')
    _mail(db, uid)
    _digest(db, uid, '<h1>First day of school is Sept 10</h1>')
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'html@example.com')
    assert row['bucket'] == 'ok'
    assert row['ok_reason'] == 'digest_html'
    assert row['n_visible_schoolish'] == 0


def test_watch_when_fall_rows_are_sports_only(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'watch@example.com', 'The Dalton School')
    _mail(db, uid)
    _digest(db, uid)
    _event(db, uid, 'Soccer practice', '2026-09-08')
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'watch@example.com')
    assert row['bucket'] == 'watch'
    assert row['n_visible_any'] >= 1
    assert row['n_visible_schoolish'] == 0


def test_act_hid_when_first_day_was_hidden(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'hid@example.com', 'The Dalton School')
    _mail(db, uid)
    _digest(db, uid)
    eid = _event(db, uid, 'First day of school', '2026-09-10')
    assert db.mark_event_hidden(uid, eid, 'judge_relevance')
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'hid@example.com')
    assert row['bucket'] == 'act_hid'
    assert row['n_hidden_schoolish'] == 1
    assert row['n_visible_schoolish'] == 0
    assert report['act_hid'] == ['hid@example.com']


def test_skip_junk_school(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'junk@example.com', 'elementary', child='Donald')
    _mail(db, uid)
    _digest(db, uid)
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'junk@example.com')
    assert row['bucket'] == 'skip_junk_school'


def test_mixed_junk_and_real_school_is_not_skipped(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'mix@example.com', 'elementary', child='Donald')
    db.add_child(uid, 'Sam', school='The Dalton School')
    _mail(db, uid)
    _digest(db, uid)
    _event(db, uid, 'First day of school', '2026-09-10')
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'mix@example.com')
    assert row['bucket'] == 'ok'


def test_skip_new_has_no_digest(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'new@example.com', 'The Dalton School')
    _mail(db, uid)
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'new@example.com')
    assert row['bucket'] == 'skip_new'


def test_skip_no_mail_has_digest_but_no_scans(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'nomail@example.com', 'The Dalton School')
    _digest(db, uid)
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'nomail@example.com')
    assert row['bucket'] == 'skip_no_mail'


def test_coverage_ledger_does_not_pick_the_bucket(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'ledger@example.com', 'ECFS', child='Jack')
    _mail(db, uid)
    _digest(db, uid)
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    report = g.find_gaps(db, as_of=AS_OF)
    row = _by_email(report, 'ledger@example.com')
    assert row['calendar_covered'] is True
    assert row['bucket'] == 'act'
    assert row['email'] in report['act_on']


def test_inactive_user_is_out_of_population(tmp_path):
    db = _db(str(tmp_path))
    uid = _uid(db, 'gone@example.com', 'The Dalton School')
    db.update_user(uid, is_active=0)
    _mail(db, uid)
    _digest(db, uid)
    report = g.find_gaps(db, as_of=AS_OF)
    assert _by_email(report, 'gone@example.com') is None


def test_email_filter(tmp_path):
    db = _db(str(tmp_path))
    a = _uid(db, 'a@example.com', 'The Dalton School')
    b = _uid(db, 'b@example.com', 'The Dalton School')
    for uid in (a, b):
        _mail(db, uid)
        _digest(db, uid)
    report = g.find_gaps(db, as_of=AS_OF, email='a@example.com')
    assert report['n'] == 1
    assert report['families'][0]['email'] == 'a@example.com'
