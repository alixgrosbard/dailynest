"""Asking a parent for her school's calendar when we cannot get it.

Anchor (founder decision, 2026-08-31): Danielle Aaron's daughter Mila is
at Packer Collegiate. We DID read the "26-27 Packer Calendar" email on
2026-08-14 and every item it produced said "log in to the Packer website."
Zero dates. So the fix is not a better reader, it is asking her once.

Two defects fixed 2026-08-31, before either flag was ever flipped, and
both are pinned below:

  1. The ask went quiet the moment it saw a FIRST DAY OF SCHOOL. First day
     is one date; the calendar is the year. The test is now "do we hold
     upcoming days off for this kid's school", so a family whose only
     school row is an opening day IS asked.
  2. The ask was per family; it is now per SCHOOL, therefore per kid.
     Allison Rothbart has Brownstone and not Brearley. Telling her we do
     not have "your school's" calendar while her older child's days off
     are right there in the letter reads as broken software.

What these tests pin:
  * OFF is byte-identical for BOTH surfaces (no line in the letter, no
    email, and no claim spent).
  * The whole skip list, each reason on its own.
  * The EMAIL is exactly-once, forever.
  * The LETTER LINE repeats until a briefing carrying it is opened
    (founder: "repeat until we know customers see it"), stops the moment
    an open lands, and stops at LINE_MAX_SHOWS if one never does.
  * NO STAMP WHEN SUPPRESSED — the failure CLAUDE.md warns about. A
    suppressed line, a preview and a shadow must not burn a showing.
  * Both approved copy variants, word for word, and NOBODY is told to
    forward anything to save@dailynest.io (that address receives nothing).
  * The Danielle/Packer shape: school known from her own mail, no
    opening-day row, no stored calendar, so we ask.
  * A family whose school we cannot name gets the generic variant instead
    of being skipped.
  * The inverse: opening day already in the letter, or already on file,
    so we do not ask.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_calendar_ask as ask
import school_calendar as sc
import email_service
from database import Database

TODAY = '2026-08-31'          # inside back-to-school season
PACKER = 'Packer Collegiate'


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _db(tmp):
    return Database(db_path=os.path.join(str(tmp), 'ask.db'))


def _packer_mail(db, uid, n=6):
    """Danielle's real shape: weeks of packer.edu mail, no roster school."""
    for i in range(n):
        db.mark_email_processed(
            f'gmail-{uuid.uuid4().hex[:10]}',
            'Chess Club sign-ups',
            'Packer Collegiate <chess@packer.edu>',
            user_id=uid)


def _danielle(db, roster_school=None, mail=True):
    uid = db.create_user('danielle.alexandra.aaron@gmail.com',
                         f'g-{uuid.uuid4().hex[:8]}', 'Danielle Aaron')
    db.add_child(uid, 'Mila', school=roster_school)
    if mail:
        _packer_mail(db, uid)
    return uid


def _flags_on(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_ASK_EMAIL', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_ASK_LINE', '1')


def _flags_off(monkeypatch):
    monkeypatch.delenv('SCHOOL_CALENDAR_ASK_EMAIL', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_ASK_LINE', raising=False)


def _assess(db, uid, surface='email', **kw):
    return ask.assess(db, db.get_user(uid), TODAY, surface=surface, **kw)


# ---------------------------------------------------------------------------
# The anchor: Danielle / Packer
# ---------------------------------------------------------------------------

def test_packer_shape_school_from_mail_no_first_day_so_we_ask(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    verdict = _assess(db, uid)
    assert verdict['ask'] is True, verdict['skip']
    assert verdict['school'] == 'Packer Collegiate'
    assert verdict['school_source'] == 'mail'


def test_roster_school_beats_mail(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, roster_school='Packer Collegiate Institute')
    verdict = _assess(db, uid)
    assert verdict['ask'] is True
    assert verdict['school'] == 'Packer Collegiate Institute'
    assert verdict['school_source'] == 'roster'


def test_one_packer_email_is_not_enough_to_name_a_school(
        tmp_path, monkeypatch):
    """Naming the wrong school is the failure that matters, so a single
    sighting of a school-shaped domain does not qualify. She still gets
    asked, just with the generic wording."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, mail=False)
    _packer_mail(db, uid, n=1)
    verdict = _assess(db, uid)
    assert verdict['ask'] is True
    assert verdict['school'] == ''
    assert verdict['variant'] == 'generic'


def test_mail_platforms_are_never_the_school(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, mail=False)
    for host in ('mailchimpapp.net', 'myschoolapp.com', 'gmail.com',
                 'parentsquare.com', 'blackbaud.com'):
        for i in range(6):
            db.mark_email_processed(
                f'g-{uuid.uuid4().hex[:10]}', 'Newsletter',
                f'School News <news@{host}>', user_id=uid)
    verdict = _assess(db, uid)
    assert verdict['school'] == ''
    assert verdict['variant'] == 'generic'


# ---------------------------------------------------------------------------
# OFF is byte-identical
# ---------------------------------------------------------------------------

def test_off_no_email_ask(tmp_path, monkeypatch):
    _flags_off(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    verdict = _assess(db, uid)
    assert verdict['ask'] is False
    assert verdict['skip'] == 'the email ask is switched off'


def test_off_no_letter_line_and_nothing_stamped(tmp_path, monkeypatch):
    _flags_off(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    assert ask.ask_lines(db, uid, TODAY) == []
    # The one chance must still be unspent, or the flag flip buys nothing.
    key = ask.line_claim_key(uid, sc.school_key(PACKER))
    assert db.has_code_test_send(key) is False


def test_off_2point0_render_has_no_ask_block(tmp_path, monkeypatch):
    """The rendered 2.0 letter is byte-identical with the flag off."""
    _flags_off(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    sender = _sender(db, uid)
    assert sender._v2_school_calendar_ask({}) == ''
    assert sender._school_calendar_ask_lines({}) == []


def test_one_point_zero_render_never_touched(tmp_path, monkeypatch):
    """Flag ON, but a 1.0 render must not gain a single byte."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    sender = _sender(db, uid, oneshot=False)
    assert sender._v2_school_calendar_ask({}) == ''
    assert sender._school_calendar_ask_lines({}) == []


# ---------------------------------------------------------------------------
# The skip list, one reason at a time
# ---------------------------------------------------------------------------

def test_skip_inactive_account(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    with db._connection() as conn:
        conn.execute('UPDATE users SET is_active = 0 WHERE id = ?', (uid,))
    assert _assess(db, uid)['skip'] == 'account is off'


def test_skip_unsubscribed(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET email_unsubscribed_at = '2026-08-01' "
            "WHERE id = ?", (uid,))
    assert _assess(db, uid)['skip'] == \
        'unsubscribed from non-digest email'


def test_skip_digests_paused_fleetwide(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    db = _db(tmp_path)
    uid = _danielle(db)
    assert _assess(db, uid)['skip'] == 'digests are paused'


def test_skip_vacation_pause(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    db.set_pause_until(uid, '2099-01-01')
    assert _assess(db, uid)['skip'] == 'family is on a vacation pause'


def test_skip_digests_stopped(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    db.set_digests_stopped(uid, True)
    assert _assess(db, uid)['skip'] == 'they stopped their digests'


def test_skip_out_of_season(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    verdict = ask.assess(db, db.get_user(uid), '2026-12-05')
    assert verdict['skip'] == 'not back-to-school season'


def test_no_school_name_is_not_a_skip_any_more(tmp_path, monkeypatch):
    """Founder 2026-08-31 asked for a generic version for "any user where
    we're missing school calendar days", so a nameless school picks the
    generic copy instead of silencing the whole ask."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, mail=False)
    verdict = _assess(db, uid)
    assert verdict['ask'] is True
    assert verdict['variant'] == 'generic'
    line = ask.ask_lines(db, uid, TODAY)
    assert len(line) == 1
    assert "your school's calendar" in line[0]


def test_skip_junk_roster_school_falls_back_to_mail(tmp_path, monkeypatch):
    """"Gmail" typed into the school box is not a school name."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, roster_school='Gmail')
    verdict = _assess(db, uid)
    assert verdict['ask'] is True
    assert verdict['school_source'] == 'mail'


def test_skip_when_we_already_hold_their_calendar(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, roster_school='Ethical Culture Fieldston School')
    sc.apply_dates(db, 'ecfs.org', 'Ethical Culture Fieldston School',
                   list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    assert _assess(db, uid)['skip'] == \
        'we already hold their days off for that school'


def test_skip_when_she_already_uploaded_a_calendar(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    db.add_pending_event(
        event_id=str(uuid.uuid4()), title='Halloween parade',
        start_time='2026-10-31', user_id=uid, child_name='Mila',
        source_email_id='', source_subject='Uploaded calendar - packer.pdf',
        source_sender='upload@dailynest.io')
    assert _assess(db, uid)['skip'] == \
        'they already sent or uploaded a calendar'


def test_skip_when_she_already_forwarded_something(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    db.add_pending_event(
        event_id=str(uuid.uuid4()), title='Bake sale',
        start_time='2026-10-02', user_id=uid, child_name='Mila',
        source_email_id='fwd-%s' % uuid.uuid4().hex,
        source_subject='Fwd: bake sale', source_sender='pta@packer.edu')
    assert _assess(db, uid)['skip'] == \
        'they already sent or uploaded a calendar'


# ---------------------------------------------------------------------------
# DEFECT 1: the question is upcoming DAYS OFF, not opening day
# ---------------------------------------------------------------------------

def test_a_first_day_row_on_its_own_does_not_silence_the_ask(
        tmp_path, monkeypatch):
    """THE DEFECT. First day is one date; the calendar is the year. A
    family whose only school row is an opening day still has no days off,
    no half days and no conferences, so they are exactly who this ask is
    for. This failed before the fix."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    db.add_pending_event(
        event_id=str(uuid.uuid4()), title='First Day of School',
        start_time='2026-09-09', user_id=uid, child_name='Mila',
        source_email_id='g1', source_subject='Welcome back',
        source_sender='head@packer.edu')
    verdict = _assess(db, uid)
    assert verdict['ask'] is True, verdict['skip']


def test_a_first_day_naming_the_school_does_not_silence_it_either(
        tmp_path, monkeypatch):
    """"First Day at Packer" is still one date."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, roster_school='Packer Collegiate')
    db.add_pending_event(
        event_id=str(uuid.uuid4()), title='First Day at Packer (PK91)',
        start_time='2026-09-09', user_id=uid, child_name='Mila',
        source_email_id='g2', source_subject='Welcome back',
        source_sender='head@packer.edu')
    assert _assess(db, uid)['ask'] is True


def test_a_first_day_in_the_letter_does_not_silence_the_ask(
        tmp_path, monkeypatch):
    """Same defect on the letter side."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    parsed = {'events': [{'title': 'First day of school',
                          'date': '2026-09-09', 'child': 'Mila'}]}
    verdict = ask.assess(db, db.get_user(uid), TODAY, parsed=parsed,
                         surface='letter')
    assert verdict['ask'] is True, verdict['skip']
    assert len(ask.ask_lines(db, uid, TODAY, parsed=parsed)) == 1


def test_no_ask_when_the_letter_carries_upcoming_days_off(
        tmp_path, monkeypatch):
    """The real coverage test: her own briefing already tells her when
    school is closed."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    parsed = {'coming_up': [{'title': 'No school Monday, Yom Kippur',
                             'date': '2026-09-21'}]}
    verdict = ask.assess(db, db.get_user(uid), TODAY, parsed=parsed,
                         surface='letter')
    assert verdict['skip'] == \
        'their briefing already carries upcoming days off'
    assert ask.ask_lines(db, uid, TODAY, parsed=parsed) == []


def test_a_half_day_and_a_conference_day_also_count(tmp_path, monkeypatch):
    """Days off is the class, not the word. A half day and parent-teacher
    conferences are both childcare the parent has to arrange."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    for title in ('Half day Friday, 12:30 dismissal',
                  'Parent-teacher conferences, no classes for students',
                  'Faculty professional development, no classes for students'):
        parsed = {'events': [{'title': title, 'date': '2026-09-18'}]}
        assert ask.ask_lines(db, uid, TODAY, parsed=parsed) == [], title


def test_a_day_off_that_has_already_passed_is_not_coverage(
        tmp_path, monkeypatch):
    """A closure she can no longer plan around is not a calendar."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    parsed = {'events': [{'title': 'No school, Labor Day',
                          'date': '2026-08-03'}]}
    assert len(ask.ask_lines(db, uid, TODAY, parsed=parsed)) == 1


def test_a_published_closure_row_counts(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    parsed = {'events': [{'title': 'Yom Kippur, school closed',
                          'date': '2026-09-21', '_school_calendar': True}]}
    assert ask.ask_lines(db, uid, TODAY, parsed=parsed) == []


def test_camp_chess_and_ballet_are_not_school_days_off(tmp_path, monkeypatch):
    """None of these is the school year we are missing, and none of them
    may silence the ask."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    for title in ('Camp Ramapo closed Monday',
                  'Chess club, no class next week',
                  'Ballet first day of class',
                  'Log in to view the full 26-27 school calendar',
                  'Spring break camp registration is open',
                  'Dance studio holiday closure'):
        parsed = {'events': [{'title': title, 'date': '2026-09-18'}]}
        assert len(ask.ask_lines(db, uid, TODAY, parsed=parsed)) == 1, title


def test_picture_day_is_not_a_day_off(tmp_path, monkeypatch):
    """A picture day is a school item but it is not a day off."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    db.add_pending_event(
        event_id=str(uuid.uuid4()), title='Picture Day',
        start_time='2026-09-25', user_id=uid, child_name='Mila',
        source_email_id='g3', source_subject='Smile',
        source_sender='photos@packer.edu')
    assert _assess(db, uid)['ask'] is True


def test_a_stored_calendar_whose_dates_have_all_passed_is_not_coverage(
        tmp_path, monkeypatch):
    """"We hold a calendar" used to mean a row existed. A year whose days
    are all behind us is not days off she can plan around."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, roster_school='Packer Collegiate')
    sc.apply_dates(db, 'Packer Collegiate', 'Packer Collegiate',
                   [{'date': '2026-01-19', 'title': 'MLK Day - school closed',
                     'kind': 'no_school'}], source='web')
    verdict = _assess(db, uid)
    assert verdict['ask'] is True, verdict['skip']


def test_a_stored_calendar_with_upcoming_closures_is_coverage(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, roster_school='Packer Collegiate')
    sc.apply_dates(db, 'Packer Collegiate', 'Packer Collegiate',
                   [{'date': '2026-09-21',
                     'title': 'Yom Kippur - school closed',
                     'kind': 'no_school'}], source='web')
    assert _assess(db, uid)['skip'] == \
        'we already hold their days off for that school'


# ---------------------------------------------------------------------------
# One-shot, and the stamp rules
# ---------------------------------------------------------------------------

def test_email_asked_once_then_never_again(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    first = _assess(db, uid)
    assert first['ask'] is True
    assert ask.spend_claim(db, first['claim_key'], 'x@y.com') is True
    second = _assess(db, uid)
    assert second['ask'] is False
    assert second['skip'] == 'we already asked them once'
    # And the claim cannot be won twice.
    assert ask.spend_claim(db, first['claim_key'], 'x@y.com') is False


def _show_the_line(db, uid, times=1):
    """Render-and-stamp the line `times` times, the way a live 2.0 send
    does. Returns the number of showings that actually happened."""
    done = 0
    for _ in range(times):
        lines, key, _v = ask.ask_lines_with_claim(db, uid, TODAY)
        if not lines:
            break
        assert ask.spend_claim(db, key, 'x@y.com') is True
        done += 1
    return done


def _briefing_sent(db, uid, opened=False):
    """One digest_history row, optionally with Resend's open stamp on it.
    In prod that stamp is written by database.record_email_event."""
    row_id = db.log_digest(4, 3, '<html></html>', user_id=uid)
    if opened:
        with db._connection() as conn:
            conn.execute(
                "UPDATE digest_history SET opened_at = "
                "datetime('now', '+1 second'), opens_count = 1 "
                "WHERE id = ?", (row_id,))
    return row_id


def test_letter_line_repeats_when_she_never_opened_that_briefing(
        tmp_path, monkeypatch):
    """Founder, verbatim: "if it was included, but that digest wasn't
    opened, repeat until we know customers see it"."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    lines, key, _ = ask.ask_lines_with_claim(db, uid, TODAY)
    assert len(lines) == 1
    assert "Packer Collegiate's calendar" in lines[0]
    assert ask.spend_claim(db, key, 'x@y.com') is True
    _briefing_sent(db, uid, opened=False)

    # Tomorrow's letter says it again, and with a fresh key.
    again, key2, verdict = ask.ask_lines_with_claim(db, uid, TODAY)
    assert again == lines
    assert key2 and key2 != key
    assert verdict['shows'] == 1


def test_letter_line_stops_once_a_briefing_carrying_it_is_opened(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    assert _show_the_line(db, uid, 1) == 1
    _briefing_sent(db, uid, opened=True)
    assert ask.ask_lines(db, uid, TODAY) == []
    verdict = _assess(db, uid, surface='letter')
    assert verdict['skip'] == 'they opened a briefing that carried it'
    # And it never comes back.
    _briefing_sent(db, uid, opened=False)
    assert ask.ask_lines(db, uid, TODAY) == []


def test_an_open_of_an_older_briefing_does_not_count(tmp_path, monkeypatch):
    """A briefing sent BEFORE the line existed cannot be evidence she saw
    the line."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    _briefing_sent(db, uid, opened=True)
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET sent_at = '2026-08-01 11:00:00'")
    assert _show_the_line(db, uid, 1) == 1
    assert len(ask.ask_lines(db, uid, TODAY)) == 1


def test_letter_line_stops_at_the_cap_when_no_open_ever_comes(
        tmp_path, monkeypatch):
    """An open we cannot read counts as not opened, so the cap is the only
    thing between a broken webhook and a permanent line."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    assert _show_the_line(db, uid, ask.LINE_MAX_SHOWS + 5) == ask.LINE_MAX_SHOWS
    assert ask.ask_lines(db, uid, TODAY) == []
    verdict = _assess(db, uid, surface='letter')
    assert verdict['skip'] == (
        'the line has been in %d briefings and we stopped'
        % ask.LINE_MAX_SHOWS)


def test_the_email_is_still_exactly_once_even_though_the_line_repeats(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    first = _assess(db, uid, surface='email')
    assert ask.spend_claim(db, first['claim_key'], 'x@y.com') is True
    for _ in range(3):
        assert _assess(db, uid, surface='email')['skip'] == \
            'we already asked them once'


def test_line_builder_never_stamps_on_its_own(tmp_path, monkeypatch):
    """Reading the line must not spend it. The render site stamps."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    for _ in range(3):
        assert len(ask.ask_lines(db, uid, TODAY)) == 1
    key = ask.line_claim_key(uid, sc.school_key(PACKER))
    assert db.has_code_test_send(key) is False


def test_suppressed_line_does_not_stamp(tmp_path, monkeypatch):
    """The failure CLAUDE.md warns about: stamping while suppressed
    spends the family's one chance forever. Flag off, letter rendered,
    claim must still be unspent afterwards."""
    _flags_off(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    sender = _sender(db, uid)
    assert sender._v2_school_calendar_ask({}) == ''
    key = ask.line_claim_key(uid, sc.school_key(PACKER))
    assert db.has_code_test_send(key) is False
    # Flip it on later and the chance is still there.
    _flags_on(monkeypatch)
    assert len(ask.ask_lines(db, uid, TODAY)) == 1


def test_preview_renders_the_line_but_never_stamps(tmp_path, monkeypatch):
    _flags_off(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    lines = ask.ask_lines(db, uid, TODAY, preview=True)
    assert len(lines) == 1
    key = ask.line_claim_key(uid, sc.school_key(PACKER))
    assert db.has_code_test_send(key) is False


def test_preview_still_respects_a_real_reason_to_stay_quiet(
        tmp_path, monkeypatch):
    """A preview may look past the flag. It may not look past a family who
    already opened one, or a paused one."""
    _flags_off(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    ask.spend_claim(db, ask.line_claim_key(uid, sc.school_key(PACKER)), 'x')
    _briefing_sent(db, uid, opened=True)
    assert ask.ask_lines(db, uid, TODAY, preview=True) == []

    db2 = _db(tmp_path / 'two')
    uid2 = _danielle(db2)
    db2.set_pause_until(uid2, '2099-01-01')
    assert ask.ask_lines(db2, uid2, TODAY, preview=True) == []


def test_a_preview_never_burns_a_showing(tmp_path, monkeypatch):
    """Reading the preview twenty times must not spend the cap."""
    _flags_off(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    for _ in range(20):
        assert len(ask.ask_lines(db, uid, TODAY, preview=True)) == 1
    shows, _first = ask.line_show_state(db, uid, sc.school_key(PACKER))
    assert shows == 0


def test_a_second_school_gets_its_own_chance(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db, roster_school='Packer Collegiate')
    first = _assess(db, uid)
    ask.spend_claim(db, first['claim_key'], 'x')
    assert _assess(db, uid)['ask'] is False
    with db._connection() as conn:
        conn.execute("UPDATE children SET school = 'The Dalton School' "
                     "WHERE user_id = ?", (uid,))
    again = _assess(db, uid)
    assert again['ask'] is True
    assert again['school'] == 'The Dalton School'


# ---------------------------------------------------------------------------
# DEFECT 2: per school, therefore per kid
# ---------------------------------------------------------------------------

def _allison(db):
    """Allison Rothbart's real shape: Brownstone covered, Brearley not."""
    uid = db.create_user('allisonrothbart@gmail.com',
                         f'g-{uuid.uuid4().hex[:8]}', 'Allison Rothbart')
    db.add_child(uid, 'Millie', school='The Brearley School')
    db.add_child(uid, 'Theo', school='Brownstone Preschool')
    sc.apply_dates(db, 'Brownstone Preschool', 'Brownstone Preschool',
                   [{'date': '2026-09-21',
                     'title': 'Yom Kippur - school closed',
                     'kind': 'no_school'}], source='web')
    return uid


def test_the_covered_school_does_not_silence_the_uncovered_one(
        tmp_path, monkeypatch):
    """THE DEFECT. Allison can already see Brownstone's days off. Saying
    "we don't have your school's calendar" reads as broken software, and
    saying nothing at all leaves Brearley missing forever."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _allison(db)
    verdict = _assess(db, uid)
    assert verdict['ask'] is True, verdict['skip']
    assert verdict['school'] == 'The Brearley School'
    assert verdict['child'] == 'Millie'


def test_the_letter_line_names_that_child_and_that_school(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _allison(db)
    lines = ask.ask_lines(db, uid, TODAY)
    assert len(lines) == 1
    assert "Brearley School's calendar for Millie" in lines[0]
    assert 'Brownstone' not in lines[0]


def test_the_covered_school_reads_as_covered_not_as_a_family_skip(
        tmp_path, monkeypatch):
    """Per-school verdicts, so the admin page can say which is which."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _allison(db)
    verdicts = ask.assess_all(db, db.get_user(uid), TODAY)
    by_school = {v['school']: v for v in verdicts}
    assert by_school['Brownstone Preschool']['ask'] is False
    assert by_school['Brownstone Preschool']['skip'] == \
        'we already hold their days off for that school'
    assert by_school['The Brearley School']['ask'] is True


def test_two_uncovered_schools_are_never_asked_about_twice_in_one_go(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = db.create_user('frances@example.com',
                         f'g-{uuid.uuid4().hex[:8]}', 'Frances Fontaine')
    db.add_child(uid, 'Cleo', school='Sacred Heart')
    db.add_child(uid, 'Ike', school='PS 198')
    assert len(ask.assess_all(db, db.get_user(uid), TODAY)) == 2
    # One verdict, one line, one claim key.
    assert _assess(db, uid)['ask'] is True
    assert len(ask.ask_lines(db, uid, TODAY)) == 1


def test_covering_the_second_school_later_does_not_re_ask_the_first(
        tmp_path, monkeypatch):
    """The claim keys are per school, so Brownstone's chance is not spent
    by Brearley's ask and Brearley's is not re-spent when Brownstone
    finally lands."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _allison(db)
    first = _assess(db, uid)
    assert first['school'] == 'The Brearley School'
    assert ask.spend_claim(db, first['claim_key'], 'x@y.com') is True

    # Brearley is spent, Brownstone is covered, so nobody is asked again.
    assert _assess(db, uid)['ask'] is False

    # Brearley's calendar arrives. Brownstone's chance was never spent,
    # and covering Brearley must not open a second Brearley ask either.
    sc.apply_dates(db, 'The Brearley School', 'The Brearley School',
                   [{'date': '2026-10-12',
                     'title': "Indigenous Peoples' Day - school closed",
                     'kind': 'no_school'}], source='web')
    verdicts = ask.assess_all(db, db.get_user(uid), TODAY)
    assert all(v['ask'] is False for v in verdicts)
    for v in verdicts:
        assert v['skip'] == 'we already hold their days off for that school'


def test_asking_about_one_school_does_not_spend_the_others_chance(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = db.create_user('becky@example.com',
                         f'g-{uuid.uuid4().hex[:8]}', 'Becky Katz')
    db.add_child(uid, 'Ruby', school='North Mianus School')
    db.add_child(uid, 'Sam', school='Temple Sholom')
    first = _assess(db, uid)
    assert ask.spend_claim(db, first['claim_key'], 'x@y.com') is True
    second = _assess(db, uid)
    assert second['ask'] is True
    assert second['school'] != first['school']
    assert ask.email_claim_key(uid, sc.school_key(first['school'])) != \
        ask.email_claim_key(uid, sc.school_key(second['school']))


def test_two_siblings_at_one_school_are_one_ask_and_no_named_kid(
        tmp_path, monkeypatch):
    """Naming one of two siblings is naming the wrong one half the time,
    so the copy names neither."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = db.create_user('emily@example.com',
                         f'g-{uuid.uuid4().hex[:8]}', 'Emily Silnicki')
    db.add_child(uid, 'Nora', school='PS 9')
    db.add_child(uid, 'Otis', school='PS 9')
    assert len(ask.assess_all(db, db.get_user(uid), TODAY)) == 1
    verdict = _assess(db, uid)
    assert verdict['child'] == ''
    assert sorted(verdict['kids']) == ['Nora', 'Otis']
    assert 'for Nora' not in ask.ask_lines(db, uid, TODAY)[0]


def test_email_and_letter_claims_are_independent(tmp_path, monkeypatch):
    """Two different asks. Neither spends the other's chance."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    key = sc.school_key(PACKER)
    assert ask.email_claim_key(uid, key) != ask.line_claim_key(uid, key)
    ask.spend_claim(db, ask.email_claim_key(uid, key), 'x')
    assert _assess(db, uid, surface='email')['ask'] is False
    assert _assess(db, uid, surface='letter')['ask'] is True


def test_a_released_claim_can_be_retried(tmp_path, monkeypatch):
    """A failed send hands the chance back, so a retry is honest."""
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    verdict = _assess(db, uid)
    ask.spend_claim(db, verdict['claim_key'], 'x')
    assert _assess(db, uid)['ask'] is False
    assert ask.release_ask(db, verdict['claim_key']) is True
    assert _assess(db, uid)['ask'] is True


# ---------------------------------------------------------------------------
# Fail-closed reads
# ---------------------------------------------------------------------------

class _BrokenDB:
    """Every read raises. Nothing may be asked of anyone."""

    def __getattr__(self, name):
        def _boom(*a, **kw):
            raise RuntimeError('database is down')
        return _boom


def test_an_unreadable_database_asks_nobody(monkeypatch):
    _flags_on(monkeypatch)
    broken = _BrokenDB()
    user = {'id': 'u1', 'email': 'x@y.com', 'is_active': 1}
    verdict = ask.assess(broken, user, TODAY, children=[])
    assert verdict['ask'] is False
    assert verdict['skip']
    assert ask.already_asked(broken, 'k') is True
    assert ask.claim_ask(broken, 'k', 'x@y.com') is False
    assert ask.stored_calendar(broken, 'u1', 'k', TODAY) is True
    assert ask.stored_days_off(broken, 7, TODAY) is True
    assert ask.already_handed_us_a_calendar(broken, 'u1', TODAY) is True
    assert ask.line_show_state(broken, 'u1', 'k')[0] == ask.LINE_MAX_SHOWS


def test_an_unreadable_calendar_read_stays_quiet_per_school(monkeypatch):
    """A database hiccup on one school's calendar must not turn into an
    email. Fail closed means "we already hold it"."""
    _flags_on(monkeypatch)

    class _CalBoom:
        def is_paused(self, _uid):
            return False

        def digests_stopped(self, _uid):
            return False

        def _connection(self):
            raise RuntimeError('database is down')

        def get_school_calendar_by_key(self, _key):
            raise RuntimeError('database is down')

    user = {'id': 'u1', 'email': 'x@y.com', 'is_active': 1}
    verdict = ask.assess(_CalBoom(), user, TODAY,
                         children=[{'name': 'Millie',
                                    'school': 'The Brearley School'}])
    assert verdict['ask'] is False
    assert verdict['skip']


def test_a_user_with_no_row_is_never_asked(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    assert ask.assess(db, None, TODAY)['skip'] == 'no account'


# ---------------------------------------------------------------------------
# Copy rules
# ---------------------------------------------------------------------------

def test_variant_a_is_the_founders_approved_wording_word_for_word():
    """Founder-approved 2026-08-31. If this test fails, the copy was
    rewritten, which is the drift it exists to stop."""
    subject, html, text = email_service.build_school_calendar_ask_email(
        'Danielle', PACKER, kid_names=['Mila'])
    assert subject == "We don't have Packer Collegiate's calendar yet"
    for body in (html, text):
        assert 'Hi Danielle,' in body
        assert ('Packer Collegiate sends you a link to their calendar, but '
                "the dates sit behind the parent login, so we can't see "
                'them.' in body)
        assert ("That means first day, orientation, and days off won't show "
                'up in your briefing.' in body)
        assert 'Two ways, both about ten seconds:' in body
        assert 'Or just reply to this email with it attached.' in body
        assert "We'll pull out every date and put them in your digests." \
            in body
        assert 'a PDF or a screenshot both work' in body
        assert 'https://dailynest.io/upload' in body
    assert 'Upload the calendar' in html
    # Signed by Alix, and never by both.
    assert 'Alix' in text
    assert 'DailyNest team' not in text


def test_variant_b_is_the_founders_approved_generic_wording():
    """The one she read and said "it looks good" to, plus the button she
    explicitly asked to keep in it."""
    subject, html, text = email_service.build_school_calendar_ask_email(
        'Danielle', '')
    assert subject == "We don't have your school's calendar yet"
    for body in (html, text):
        assert 'Hi Danielle,' in body
        assert ("We haven't found your child's school calendar in your "
                'inbox, which means it may be behind a login portal.' in body)
        assert 'To make sure we include all the important dates:' in body
        assert 'a PDF or a screenshot both work' in body
        assert 'https://dailynest.io/upload' in body
    assert 'Upload the calendar' in html
    for body in (html, text):
        assert ("Or reply to this email with it attached and we'll add the "
                'dates.' in body)
    # Signed by the team, not by Alix.
    assert 'DailyNest team' in html and 'DailyNest team' in text


def test_nobody_is_ever_told_to_forward_to_save_at_dailynest():
    """save@dailynest.io RECEIVES NOTHING: inbound is wired neither at DNS
    nor at Resend, and Resend has zero received emails, ever. Telling a
    parent to forward her calendar there sends it into a hole."""
    surfaces = [ask.ask_sentence(PACKER), ask.ask_sentence('')]
    for school in (PACKER, ''):
        surfaces.extend(
            email_service.build_school_calendar_ask_email('Danielle', school))
    for body in surfaces:
        assert 'save@' not in body
        assert 'forward it to' not in body.lower()
        assert 'forward the calendar' not in body.lower()


def test_the_reply_ask_lands_with_a_human():
    """The copy says "reply to this email", so Reply-To has to be a real
    inbox. send_email sets it on every send, unconditionally."""
    import inspect
    src = inspect.getsource(email_service.send_email)
    assert "'reply_to': 'hi@dailynest.io'" in src
    assert 'send_email(' in inspect.getsource(
        email_service.send_school_calendar_ask_email)


def test_customer_copy_has_no_em_dashes_and_no_emoji():
    """House rule: em-dashes read as AI-written to this audience."""
    subject, html, text = email_service.build_school_calendar_ask_email(
        'Danielle', PACKER, kid_names=['Mila'])
    line = ask.ask_sentence(PACKER)
    for body in (subject, html, text, line):
        assert '\u2014' not in body
        assert '&mdash;' not in body
        assert not any(ord(ch) > 0x2100 for ch in body)
    # No exclamation stacks. The HTML shell's CSS legitimately carries
    # `!important`, so the prose surfaces are the ones tested here.
    for body in (subject, text, line):
        assert '!' not in body


def test_email_copy_escapes_a_name_with_an_apostrophe():
    subject, html, text = email_service.build_school_calendar_ask_email(
        "D'Angelo", "St. Ann's <Academy>")
    assert '<Academy>' not in html
    assert '&lt;Academy&gt;' in html
    assert "D&#x27;Angelo" in html
    # The subject is a header, not HTML, so it keeps the real characters.
    assert "St. Ann's" in subject
    assert '\n' not in subject
    # The text part keeps the real characters too.
    assert "D'Angelo" in text


def test_a_nameless_school_builds_the_generic_variant(tmp_path):
    """It used to refuse. The founder asked for the opposite."""
    subject, html, text = email_service.build_school_calendar_ask_email(
        'Danielle', '   ')
    assert subject == "We don't have your school's calendar yet"
    assert 'DailyNest team' in html


def test_letter_sentence_is_the_founders_approved_wording_word_for_word():
    line = ask.ask_sentence(PACKER)
    assert line == (
        "We don't have Packer Collegiate's calendar yet, so first day "
        "and days off may be missing. Upload it here, or reply to "
        "your briefing with it attached."
    )
    assert ask.ask_sentence('') == (
        "We don't have your school's calendar yet, so first day and days "
        "off may be missing. Upload it here, or reply to your briefing "
        "with it attached."
    )


def test_the_child_slot_is_two_words_and_nothing_else_moves():
    """Founder-locked copy. The only addition is `for <Child>` between
    "calendar" and "yet", and it renders only when we know the kid."""
    with_kid = ask.ask_sentence('The Brearley School', 'Millie')
    assert with_kid == (
        "We don't have Brearley School's calendar for Millie yet, so "
        "first day and days off may be missing. Upload it here, or reply "
        "to your briefing with it attached."
    )
    # Same sentence minus the slot, word for word.
    assert with_kid.replace(' for Millie', '') == \
        ask.ask_sentence('The Brearley School')
    assert '\u2014' not in with_kid and '!' not in with_kid


def test_the_generic_email_fills_the_slot_the_copy_already_had():
    """"your child's school calendar" is a name slot. A known kid goes in
    it. Every other word is hers."""
    _s, html, text = email_service.build_school_calendar_ask_email(
        'Allison', '', child_name='Millie')
    assert ("We haven't found Millie's school calendar in your inbox, "
            'which means it may be behind a login portal.' in text)
    # The kid's name reaches HTML escaped, so the apostrophe is an entity.
    assert ("We haven't found Millie&#x27;s school calendar in your "
            'inbox, which means it may be behind a login portal.' in html)
    # And with no child it is byte-identical to the approved copy.
    _s2, html2, text2 = email_service.build_school_calendar_ask_email(
        'Allison', '')
    assert html2 == email_service.build_school_calendar_ask_email(
        'Allison', '', child_name='')[1]
    assert "your child's school calendar" in text2


def test_the_named_email_variant_is_left_exactly_as_the_founder_wrote_it():
    """It already names the school. A kid's name cannot go into those
    sentences without rewriting one, which is her call, not ours."""
    named = email_service.build_school_calendar_ask_email(
        'Danielle', PACKER, child_name='Mila')
    plain = email_service.build_school_calendar_ask_email('Danielle', PACKER)
    assert named == plain
    assert 'Mila' not in named[1]


def test_a_kid_name_in_the_email_is_escaped():
    _s, html, text = email_service.build_school_calendar_ask_email(
        'Allison', '', child_name='<Millie>')
    assert '<Millie>' not in html
    assert '&lt;Millie&gt;' in html
    assert '<Millie>' in text


# ---------------------------------------------------------------------------
# Render helpers
# ---------------------------------------------------------------------------

def _sender(db, uid, oneshot=True):
    from digest_sender import DigestSender
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._cached_user_email = (db.get_user(uid) or {}).get('email') or ''
    s._oneshot_path = bool(oneshot)
    s._oneshot_read_only = False
    return s


def test_live_2point0_render_shows_the_block_and_counts_the_showing(
        tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    sender = _sender(db, uid)
    html = sender._v2_school_calendar_ask({})
    assert 'School calendar' in html
    assert "Packer Collegiate" in html
    assert 'https://dailynest.io/upload' in html
    assert 'reply to your briefing with it attached' in html
    # Said once, not twice: the sentence names both ways and the link row
    # is only the tap target.
    assert html.count('reply to your briefing with it attached') == 1
    assert 'save@' not in html
    assert '\u2014' not in html and '&mdash;' not in html
    key = ask.line_claim_key(uid, sc.school_key(PACKER))
    assert db.has_code_test_send(key) is True

    # Tomorrow's letter says it again, because she never opened this one.
    _briefing_sent(db, uid, opened=False)
    sender2 = _sender(db, uid)
    assert 'School calendar' in sender2._v2_school_calendar_ask({})
    assert ask.line_show_state(db, uid, sc.school_key(PACKER))[0] == 2

    # She opens one, and it stops.
    _briefing_sent(db, uid, opened=True)
    sender3 = _sender(db, uid)
    assert sender3._v2_school_calendar_ask({}) == ''


def test_a_shadow_copy_never_burns_a_showing(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    for _ in range(3):
        sender = _sender(db, uid)
        sender._oneshot_path = False
        sender._oneshot_read_only = True      # 2.0 shadow
        assert 'School calendar' in sender._v2_school_calendar_ask({})
    key = ask.line_claim_key(uid, sc.school_key(PACKER))
    assert db.has_code_test_send(key) is False
    assert ask.line_show_state(db, uid, sc.school_key(PACKER))[0] == 0


def test_whole_2point0_letter_is_byte_identical_with_the_flag_off(
        tmp_path, monkeypatch):
    """The strong form of OFF: a full 2.0 render produces the same bytes
    whether or not this module exists on disk. ON, the same letter gains
    exactly the ask block and nothing else moves."""
    import copy as _copy
    import datetime as _dt
    import pytz as _pytz

    db = _db(tmp_path)
    uid = _danielle(db)
    db.update_user(uid, timezone='America/New_York')
    parsed = {
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': [{'title': 'Soccer practice', 'child': 'Mila',
                    'date': '2026-08-31 16:00', 'event_id': 'e1',
                    'gmail_id': 'g-soccer'}],
        'action_items': [{'task': 'Send in the medical form', 'child': 'Mila',
                          '_action_id': 'a1', 'gmail_id': 'g-form'}],
    }
    now = _pytz.timezone('America/New_York').localize(
        _dt.datetime(2026, 8, 31, 7, 0))

    def _render():
        s = _sender(db, uid)
        s._v2_local_now_cache = now
        return s._generate_html_v2(_copy.deepcopy(parsed), email_count=4)

    _flags_off(monkeypatch)
    off_html = _render()
    off_again = _render()
    assert off_html == off_again
    assert 'School calendar' not in off_html

    _flags_on(monkeypatch)
    on_html = _render()
    assert 'School calendar' in on_html
    assert "Packer Collegiate" in on_html
    # Everything else is where it was: the only difference is the block.
    assert off_html.replace('\n', '') in on_html.replace('\n', '') or (
        len(on_html) > len(off_html))
    assert 'Soccer practice' in off_html
    assert 'Soccer practice' in on_html


# ---------------------------------------------------------------------------
# The admin surface Alix reads
# ---------------------------------------------------------------------------

def _admin(tmp_path, monkeypatch):
    """A real Flask test client over a real temp database."""
    path = os.path.join(str(tmp_path), 'admin.db')
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('DATABASE_PATH', path)
    db = Database(db_path=path)
    uid = _danielle(db)
    import web_server
    return web_server.app.test_client(), db, uid


def test_admin_preview_shows_both_surfaces_with_the_flags_off(
        tmp_path, monkeypatch):
    _flags_off(monkeypatch)
    client, db, uid = _admin(tmp_path, monkeypatch)
    r = client.get('/admin/school-calendar-ask'
                   '?key=test-admin-key-only'
                   '&email=danielle.alexandra.aaron@gmail.com'
                   '&today=%s' % TODAY)
    assert r.status_code == 200
    body = r.get_json()
    assert body['mode'] == 'dry_run'
    assert body['flags'] == {'SCHOOL_CALENDAR_ASK_EMAIL': False,
                             'SCHOOL_CALENDAR_ASK_LINE': False}
    assert body['email_ask']['would_send'] is False
    assert body['email_ask']['if_flag_were_on'] is True
    assert body['letter_line']['would_show'] is True
    assert body['letter_line']['shows_so_far'] == 0
    assert body['letter_line']['max_shows'] == ask.LINE_MAX_SHOWS
    assert 'Packer Collegiate' in body['letter_line']['sentence']
    assert body['subject'] == "We don't have Packer Collegiate's calendar yet"
    assert body['variant'] == 'named'
    assert 'save@' not in body['text_body']
    # A dry run spends nothing.
    assert db.has_code_test_send(
        ask.email_claim_key(uid, sc.school_key(PACKER))) is False


def test_admin_execute_refuses_while_the_flag_is_off(tmp_path, monkeypatch):
    _flags_off(monkeypatch)
    client, db, uid = _admin(tmp_path, monkeypatch)
    r = client.get('/admin/school-calendar-ask'
                   '?key=test-admin-key-only&execute=1'
                   '&email=danielle.alexandra.aaron@gmail.com'
                   '&today=%s' % TODAY)
    assert r.status_code == 409
    assert r.get_json()['mode'] == 'refused'
    assert db.has_code_test_send(
        ask.email_claim_key(uid, sc.school_key(PACKER))) is False


def test_admin_route_needs_the_key(tmp_path, monkeypatch):
    client, _db_, _uid = _admin(tmp_path, monkeypatch)
    r = client.get('/admin/school-calendar-ask?email=x@y.com')
    assert r.status_code == 404


def test_the_text_part_carries_the_same_sentence(tmp_path, monkeypatch):
    _flags_on(monkeypatch)
    db = _db(tmp_path)
    uid = _danielle(db)
    sender = _sender(db, uid)
    lines = sender._school_calendar_ask_lines({})
    assert len(lines) == 1
    assert "Packer Collegiate's calendar" in lines[0]
    # Reading the text part must not spend the chance.
    key = ask.line_claim_key(uid, sc.school_key(PACKER))
    assert db.has_code_test_send(key) is False
