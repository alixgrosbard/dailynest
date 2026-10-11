"""One permanent ID per item (item_identity.py, 2026-10-10).

Every positive case is a repeat that shipped in a delivered letter
(Resend HTML, Oct 6 to 9): Alix's Austin flight told twice by two emails,
Family Friday from two copies, Becky G's school holiday printed once from
the school calendar and once as our own copy. Every must-stay-two case is
a pair that is really two things.
"""
import pytest

import item_identity as ii
from database import Database

FOUNDER = 'alixgrosbard@gmail.com'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'identity.db'))


def _user(db, email=FOUNDER):
    uid = 'u-' + email.split('@')[0]
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, google_id, email, is_active) VALUES (?, ?, ?, 1)",
            (uid, 'g-' + uid, email))
    return uid


def _event(db, uid, eid, title, day, **kw):
    """Insert a stored event directly: the store's own write-time dedup
    would fold some of these test pairs before the code under test runs."""
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time, "
            "child_name, source_email_id, source_subject, source_sender, "
            "school_calendar_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (eid, uid, title, day, kw.get('child'), kw.get('source', ''),
             kw.get('subject', ''), kw.get('sender', ''), kw.get('cal_key')))
    return eid


def _action(db, uid, aid, task, due, **kw):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline, "
            "child_name, source_email_id) VALUES (?, ?, ?, ?, ?, ?)",
            (aid, uid, task, due, kw.get('child'), kw.get('source', '')))
    return aid


@pytest.fixture(autouse=True)
def _pilot(monkeypatch):
    monkeypatch.delenv('ITEM_IDENTITY_ENABLED', raising=False)


# --------------------------------------------------------------------- switch

def test_switch_has_three_states(monkeypatch):
    for raw, expect in (('0', 'off'), ('off', 'off'), ('1', 'fleet'),
                        ('true', 'fleet'), ('', 'pilot'), ('banana', 'pilot')):
        monkeypatch.setenv('ITEM_IDENTITY_ENABLED', raw)
        assert ii.scope() == expect, raw


def test_pilot_is_the_founder_only(db, monkeypatch):
    alix, other = _user(db), _user(db, 'someone@example.com')
    assert ii.enabled(db, alix) is True
    assert ii.enabled(db, other) is False
    monkeypatch.setenv('ITEM_IDENTITY_ENABLED', '0')
    assert ii.enabled(db, alix) is False
    monkeypatch.setenv('ITEM_IDENTITY_ENABLED', '1')
    assert ii.enabled(db, other) is True


# ------------------------------------------------------- the Austin flight

def _austin_letter(delta_id, flight_id):
    """Oct 9: the AI repeat-spotter folded the Delta confirmation into the
    trip row; the twin stays in the list, hidden, with its stored id."""
    flight = {'title': 'Flight to Austin to visit Josh', 'date': '2026-10-09',
              'event_id': flight_id, '_fold_key': 'k1'}
    delta = {'title': 'Delta DL 1406 to Austin', 'date': '2026-10-09',
             'time': '7:00 AM', 'event_id': delta_id,
             '_check_hidden': 'same as: Flight to Austin',
             '_check_cls': 'duplicate_fold', '_folded_into_key': 'k1'}
    return {'events': [flight, delta], 'action_items': []}


def test_austin_flight_is_linked_for_good(db):
    uid = _user(db)
    delta = _event(db, uid, 'ev-delta', 'Delta DL 1406 to Austin', '2026-10-09 07:00',
                   source='g-delta')
    flight = _event(db, uid, 'ev-flight', 'Flight to Austin to visit Josh',
                    '2026-10-09', source='g-text')
    ii.after_persist(db, uid, _austin_letter(delta, flight))
    links = db.get_item_identity_links(uid)
    assert [(r['alias_id'], r['canonical_id'], r['reason']) for r in links] == [
        ('ev-delta', 'ev-flight', 'judged_same')]

    # Oct 10: the Delta email is still in the window, the writer writes it
    # again and the store hands back the same row. One row prints, no
    # second opinion needed.
    letter = {'events': [
        {'title': 'Delta DL 1406 to Austin', 'date': '2026-10-09', 'time': '7:00 AM',
         'event_id': delta},
        {'title': 'Flight to Austin to visit Josh', 'date': '2026-10-09',
         'event_id': flight}], 'action_items': []}
    ii.after_persist(db, uid, letter)
    assert [r['title'] for r in letter['events']] == ['Flight to Austin to visit Josh']
    assert letter['events'][0]['time'] == '7:00 AM'      # it took the clock


def test_shadow_family_writes_nothing(db, capsys):
    uid = _user(db, 'someone@example.com')
    delta = _event(db, uid, 'ev-d', 'Delta DL 1406 to Austin', '2026-10-09')
    flight = _event(db, uid, 'ev-f', 'Flight to Austin to visit Josh', '2026-10-09')
    letter = _austin_letter(delta, flight)
    ii.after_persist(db, uid, letter)
    assert db.get_item_identity_links(uid) == []
    assert db.get_pending_event(delta).get('hidden_at') is None
    assert 'shadow would_link' in capsys.readouterr().out


# -------------------------------------------- a stored twin the fold dropped

def _fold_note(kind, twin_id, why, title, survivor_key='k2', **kw):
    note = {'kind': kind, 'id': twin_id, 'survivor_key': survivor_key,
            'require_persisted': False, 'why': why, 'title': title}
    note.update(kw)
    return note


def test_family_friday_exact_twin_is_tucked_away_with_undo(db):
    uid = _user(db)
    old = _event(db, uid, 'ev-ff-old', 'Ethical Culture Fieldston School: Family Friday',
                 '2026-10-09')
    kept = _event(db, uid, 'ev-ff', 'ECFS 2S: Family Friday', '2026-10-09 08:30',
                  child='Jack')
    letter = {'events': [{'title': 'ECFS 2S: Family Friday', 'date': '2026-10-09',
                          'event_id': kept, '_fold_key': 'k2'}],
              'action_items': [],
              '_folded_store_twins': [_fold_note(
                  'event', old, 'exact',
                  'Ethical Culture Fieldston School: Family Friday',
                  identity_only=True)]}
    ii.after_persist(db, uid, letter)
    stored = db.get_pending_event(old)
    assert stored['hidden_reason'] == 'same_item'
    entry = letter['_one_brain_hidden'][-1]
    assert entry['id'] == old and entry['kind'] == 'event'   # Undo link target

    # Undo: the parent takes it back. The link is undone and never written
    # again, even when tomorrow's letter makes the same fold.
    db.unhide_event(uid, old)
    assert ii.undo(db, uid, 'event', old) == 1
    letter2 = dict(letter, _folded_store_twins=list(letter['_folded_store_twins']),
                   _one_brain_hidden=[])
    ii.after_persist(db, uid, letter2)
    assert db.get_item_identity_links(uid) == []
    assert db.get_pending_event(old)['hidden_at'] is None


def test_same_source_paraphrase_links_but_word_fold_never_does(db):
    uid = _user(db)
    twin = _event(db, uid, 'ev-t', 'Pay HHS cafeteria balance', '2026-10-09', source='g1')
    keep = _event(db, uid, 'ev-k', "Pay Charlie's Harrison High cafeteria balance",
                  '2026-10-09', source='g1')
    letter = {'events': [{'title': "Pay Charlie's Harrison High cafeteria balance",
                          'date': '2026-10-09', 'event_id': keep, '_fold_key': 'k2'}],
              'action_items': [],
              '_folded_store_twins': [_fold_note('event', twin, 'paraphrase',
                                                 'Pay HHS cafeteria balance',
                                                 same_source=True)]}
    ii.after_persist(db, uid, letter)
    assert [r['reason'] for r in db.get_item_identity_links(uid)] == ['same_source']

    # Two emails, similar words only: two rows stay two in the store.
    uid2 = _user(db, 'two@example.com')
    a = _event(db, uid2, 'ev-a', 'Soccer: practice', '2026-10-09 16:00', source='g2')
    b = _event(db, uid2, 'ev-b', 'Soccer practice moved', '2026-10-09 17:00', source='g3')
    letter = {'events': [{'title': 'Soccer: practice', 'date': '2026-10-09',
                          'event_id': a, '_fold_key': 'k2'}],
              'action_items': [],
              '_folded_store_twins': [_fold_note('event', b, 'paraphrase',
                                                 'Soccer practice moved',
                                                 same_source=False)]}
    import os
    os.environ['ITEM_IDENTITY_ENABLED'] = '1'
    try:
        ii.after_persist(db, uid2, letter)
    finally:
        os.environ.pop('ITEM_IDENTITY_ENABLED', None)
    assert db.get_item_identity_links(uid2) == []
    assert db.get_pending_event(b)['hidden_at'] is None


def test_our_own_rewrite_links_old_id_to_new(db):
    uid = _user(db)
    old = _action(db, uid, 'ac-old', 'RSVP to party', '2026-10-18')
    new = _action(db, uid, 'ac-new', "RSVP for Nora's fifth birthday party", '2026-10-18')
    letter = {'events': [], 'action_items': [
        {'task': "RSVP for Nora's fifth birthday party", 'deadline': '2026-10-18',
         '_carried_id': old, '_action_id': new, '_fold_key': 'k3'}],
        '_folded_store_twins': [{'kind': 'action', 'id': old, 'survivor_key': 'k3',
                                 'require_persisted': True, 'why': 'retitled',
                                 'title': 'RSVP to party'}]}
    ii.after_persist(db, uid, letter)
    assert [(r['alias_id'], r['canonical_id']) for r in
            db.get_item_identity_links(uid)] == [(old, new)]
    assert db.get_action_item(old)['hidden_reason'] == 'same_item'


# --------------------------------------------- a copy of the school calendar

def _calendar_letter(writer_id, cal_id, school='Northwestern Middle School'):
    return {'events': [
        {'title': 'Northwestern Middle School: Holiday', 'date': '2026-10-12',
         'child': 'Logan', 'location': school, 'description': 'Schools closed.',
         'source_subject': 'Holiday - schools closed (Northwestern Middle School)',
         'event_id': writer_id},
        {'title': 'Holiday - schools closed', 'date': '2026-10-12', 'child': 'Logan',
         'location': 'Northwestern Middle School', '_school_calendar': True,
         'event_id': cal_id}], 'action_items': []}


def test_becky_school_holiday_prints_once(db):
    uid = _user(db)
    w = _event(db, uid, 'ev-w', 'Northwestern Middle School: Holiday', '2026-10-12')
    c = _event(db, uid, 'ev-cal', 'Holiday - schools closed', '2026-10-12')
    letter = _calendar_letter(w, c)
    ii.after_persist(db, uid, letter)
    assert [r['title'] for r in letter['events']] == ['Holiday - schools closed']
    assert db.get_pending_event(w)['hidden_reason'] == 'same_item'
    assert [r['reason'] for r in db.get_item_identity_links(uid)] == ['calendar_copy']


def test_another_schools_day_off_stays_two(db):
    """Two kids, two schools, same holiday: the writer's row cites its own
    school's calendar entry, never the other school's."""
    uid = _user(db)
    w = _event(db, uid, 'ev-w2', 'PS 198: Indigenous Peoples Day', '2026-10-12')
    c = _event(db, uid, 'ev-cal2', 'Holiday - schools closed', '2026-10-12')
    letter = _calendar_letter(w, c, school='Sacred Heart')
    letter['events'][0]['source_subject'] = "Indigenous Peoples' Day (PS 198)"
    letter['events'][1]['location'] = 'Sacred Heart'
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 2
    assert db.get_item_identity_links(uid) == []


# ------------------------------------------------------- must stay two rows

def test_two_kids_same_form_never_link(db):
    """Two kids' identical health forms are two stored rows with different
    ids; nothing proves them one item, so nothing is linked or dropped."""
    uid = _user(db)
    a = _action(db, uid, 'ac-m', 'Submit health form', '2026-10-15', child='Millie')
    b = _action(db, uid, 'ac-o', 'Submit health form', '2026-10-15', child='Oliver')
    letter = {'events': [], 'action_items': [
        {'task': 'Submit health form', 'deadline': '2026-10-15', 'child': 'Millie',
         '_action_id': a},
        {'task': 'Submit health form', 'deadline': '2026-10-15', 'child': 'Oliver',
         '_action_id': b}]}
    ii.after_persist(db, uid, letter)
    assert len(letter['action_items']) == 2
    assert db.get_item_identity_links(uid) == []


def test_two_sessions_an_hour_apart_stay_two(db):
    uid = _user(db)
    a = _event(db, uid, 'ev-s1', 'Basketball tryout', '2026-10-14 18:00')
    b = _event(db, uid, 'ev-s2', 'Basketball tryout', '2026-10-14 19:00')
    letter = {'events': [
        {'title': 'Basketball tryout', 'date': '2026-10-14', 'time': '6:00 PM',
         'event_id': a},
        {'title': 'Basketball tryout', 'date': '2026-10-14', 'time': '7:00 PM',
         'event_id': b}], 'action_items': []}
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 2


def test_a_printing_id_is_never_tucked_away(db):
    uid = _user(db)
    a = _event(db, uid, 'ev-p', 'Picture day', '2026-10-20')
    letter = {'events': [{'title': 'Picture day', 'date': '2026-10-20',
                          'event_id': a, '_fold_key': 'k9'}],
              'action_items': [],
              '_folded_store_twins': [_fold_note('event', a, 'exact', 'Picture day',
                                                 survivor_key='k9')]}
    ii.after_persist(db, uid, letter)
    assert db.get_item_identity_links(uid) == []
    assert db.get_pending_event(a)['hidden_at'] is None


def test_a_curated_row_is_never_tucked_away(db):
    uid = _user(db)
    old = _event(db, uid, 'ev-cur', 'Hand-added recital', '2026-10-20',
                 sender='admin manual add')
    kept = _event(db, uid, 'ev-k2', 'Recital', '2026-10-20')
    letter = {'events': [{'title': 'Recital', 'date': '2026-10-20', 'event_id': kept,
                          '_fold_key': 'k4'}], 'action_items': [],
              '_folded_store_twins': [_fold_note('event', old, 'exact',
                                                 'Hand-added recital', survivor_key='k4')]}
    ii.after_persist(db, uid, letter)
    assert db.get_pending_event(old)['hidden_at'] is None


def test_another_familys_row_is_never_touched(db):
    uid, other = _user(db), _user(db, 'other@example.com')
    theirs = _event(db, other, 'ev-x', 'Family Friday', '2026-10-09')
    mine = _event(db, uid, 'ev-m', 'Family Friday', '2026-10-09')
    letter = {'events': [{'title': 'Family Friday', 'date': '2026-10-09',
                          'event_id': mine, '_fold_key': 'k5'}], 'action_items': [],
              '_folded_store_twins': [_fold_note('event', theirs, 'exact',
                                                 'Family Friday', survivor_key='k5')]}
    ii.after_persist(db, uid, letter)
    assert db.get_item_identity_links(uid) == []
    assert db.get_pending_event(theirs)['hidden_at'] is None


# ------------------------------------------------------------- resolution

def test_chains_resolve_and_loops_stop():
    m = {('event', 'a'): 'b', ('event', 'b'): 'c'}
    assert ii.canonical(m, 'event', 'a') == 'c'
    assert ii.canonical(m, 'event', 'z') == 'z'
    loop = {('event', 'a'): 'b', ('event', 'b'): 'a'}
    assert ii.canonical(loop, 'event', 'a') in ('a', 'b')


def test_fold_hides_switch_ignores_identity_only_notes(db, monkeypatch):
    """The exact-fold notes are for item identity alone: the older
    FOLD_HIDES_STORED_TWINS sweep keeps exactly its old behaviour."""
    import oneshot_digest as od
    uid = _user(db, 'x@example.com')
    old = _event(db, uid, 'ev-o', 'Picture day', '2026-10-20')
    monkeypatch.setenv('FOLD_HIDES_STORED_TWINS', '1')
    parsed = {'events': [], 'action_items': [],
              '_folded_store_twins': [_fold_note('event', old, 'exact', 'Picture day',
                                                 identity_only=True)]}
    od._hide_folded_store_twins(db, uid, parsed)
    assert db.get_pending_event(old)['hidden_at'] is None


def test_exact_fold_notes_a_stored_twin(monkeypatch):
    """The exact-title fold now records a stored twin it drops, so the
    identity can be kept; a writer-only twin leaves nothing behind."""
    import oneshot_digest as od
    parsed = {}
    od._note_folded_store_twin(parsed, 'event', {'title': 'Picture day'},
                               {'title': 'Picture day'}, why='exact',
                               identity_only=True)
    assert parsed == {}
    survivor = {'title': 'Picture day'}
    od._note_folded_store_twin(parsed, 'event',
                               {'title': 'Picture day', '_carried_id': 'ev-1'},
                               survivor, why='exact', identity_only=True)
    note = parsed['_folded_store_twins'][0]
    assert note['why'] == 'exact' and note['identity_only'] is True
    assert note['survivor_key'] == survivor['_fold_key']


# ------------------------------------------------------ through real persist

@pytest.fixture
def founder(temp_db, monkeypatch):
    monkeypatch.setattr('briefing_upgrades.enabled_for_user', lambda *_: False)
    uid = temp_db.create_user(FOUNDER, 'founder-google')
    return temp_db, uid


def _writer_austin(judged):
    flight = {'title': 'Flight to Austin to visit Josh', 'date': '2026-10-09',
              'child': '', 'gmail_id': '1a0000000000aaaa',
              'source_subject': 'Text from you'}
    delta = {'title': 'Delta DL 1406 to Austin', 'date': '2026-10-09', 'time': '7:00 AM',
             'child': '', 'gmail_id': '1a0000000000bbbb',
             'source_subject': 'Your flight receipt'}
    if judged:
        flight['_fold_key'] = 'kA'
        delta.update(_check_hidden='same as: Flight to Austin',
                     _check_cls='duplicate_fold', _folded_into_key='kA')
    return {'events': [flight, delta], 'action_items': []}


def test_real_persist_keeps_the_austin_decision(founder):
    import oneshot_digest as od
    db, uid = founder
    day1 = od.persist_one_brain_letter(db, uid, _writer_austin(judged=True),
                                       'https://dailynest.io')
    links = db.get_item_identity_links(uid)
    assert len(links) == 1 and links[0]['reason'] == 'judged_same'
    flight_id = next(r['event_id'] for r in day1['events']
                     if r['title'].startswith('Flight'))
    assert links[0]['canonical_id'] == flight_id

    # Day 2: no repeat-spotter verdict at all. The writer writes both again.
    day2 = od.persist_one_brain_letter(db, uid, _writer_austin(judged=False),
                                       'https://dailynest.io')
    printing = [r['title'] for r in day2['events'] if not r.get('_check_hidden')]
    assert printing == ['Flight to Austin to visit Josh']


def test_real_persist_without_pilot_changes_nothing(temp_db, monkeypatch):
    import oneshot_digest as od
    monkeypatch.setattr('briefing_upgrades.enabled_for_user', lambda *_: False)
    uid = temp_db.create_user('someone@example.com', 'g-someone')
    od.persist_one_brain_letter(temp_db, uid, _writer_austin(judged=True),
                                'https://dailynest.io')
    assert temp_db.get_item_identity_links(uid) == []
    day2 = od.persist_one_brain_letter(temp_db, uid, _writer_austin(judged=False),
                                       'https://dailynest.io')
    assert len([r for r in day2['events'] if not r.get('_check_hidden')]) == 2


def test_same_words_as_a_calendar_day_off_is_not_proof(db):
    """Review, 2026-10-10: Taylor's school (CORE) emails "Fall Break - no
    school" for the same district week Northwestern publishes, with no
    place on the email. Same words are not proof: two rows, nothing hidden."""
    uid = _user(db)
    w = _event(db, uid, 'ev-fb', 'Fall Break - no school', '2026-10-12')
    c = _event(db, uid, 'ev-fb-cal', 'Fall Break - no school', '2026-10-12',
               cal_key='nw')
    letter = {'events': [
        {'title': 'Fall Break - no school', 'date': '2026-10-12',
         'end_date': '2026-10-16', 'child': 'Taylor', 'event_id': w,
         'source_subject': 'Fall Break - no school'},
        {'title': 'Fall Break - no school', 'date': '2026-10-12',
         'end_date': '2026-10-16', '_school_calendar': True,
         'location': 'Northwestern Middle School', 'event_id': c}],
        'action_items': []}
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 2
    assert db.get_pending_event(w)['hidden_at'] is None
    assert db.get_item_identity_links(uid) == []


def test_meg_fall_break_cited_from_the_calendar_prints_once(db):
    """Meg R., Oct 6: the writer copied the published Fall Break entry
    (it cites the calendar's own label, school included): one row."""
    uid = _user(db)
    w = _event(db, uid, 'ev-fb2', 'Fall Break - no school', '2026-10-12')
    c = _event(db, uid, 'ev-fb2-cal', 'Fall Break - no school', '2026-10-12',
               cal_key='gms')
    letter = {'events': [
        {'title': 'Fall Break - no school', 'date': '2026-10-12',
         'end_date': '2026-10-16', 'event_id': w,
         'source_subject': 'Fall Break - no school (Grassland Middle School)'},
        {'title': 'Fall Break - no school', 'date': '2026-10-12',
         'end_date': '2026-10-16', '_school_calendar': True,
         'location': 'Grassland Middle School', 'event_id': c}],
        'action_items': []}
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 1 and letter['events'][0]['event_id'] == c
    assert db.get_pending_event(w)['hidden_reason'] == 'same_item'


def test_undo_holds_whichever_way_round_the_pair_comes_back(db):
    """Review, 2026-10-10: after Undo on X -> Y, tomorrow's fold may keep X
    and drop Y. That is the same pair; it must not collapse again."""
    uid = _user(db)
    x = _event(db, uid, 'ev-x', 'Family Friday', '2026-10-09')
    y = _event(db, uid, 'ev-y', 'Family Friday', '2026-10-09', child='Jack')
    db.add_item_identity_link(uid, 'event', x, y, 'exact', 'test')
    db.undo_item_identity_links(uid, 'event', x)
    letter = {'events': [{'title': 'Family Friday', 'date': '2026-10-09',
                          'event_id': x, '_fold_key': 'kx'}],
              'action_items': [],
              '_folded_store_twins': [dict(_fold_note(
                  'event', y, 'exact', 'Family Friday', identity_only=True),
                  survivor_key='kx')]}
    ii.after_persist(db, uid, letter)
    assert db.get_item_identity_links(uid) == []
    assert db.get_pending_event(y)['hidden_at'] is None


def test_same_words_same_day_from_two_emails_is_not_linked(db):
    """Review, 2026-10-10: "Picture Day" at PS 198 and at Sacred Heart fold
    in today's letter (same words, day, clock) but nothing ties them to
    one email or one place, so no saved row is tucked away."""
    uid = _user(db)
    a = _event(db, uid, 'ev-pa', 'Picture Day', '2026-10-15', source='g1')
    b = _event(db, uid, 'ev-pb', 'Picture Day', '2026-10-15', source='g2', child='Lucie')
    letter = {'events': [{'title': 'Picture Day', 'date': '2026-10-15',
                          'event_id': a, '_fold_key': 'ka'}],
              'action_items': [],
              '_folded_store_twins': [dict(_fold_note(
                  'event', b, 'exact_fact', 'Picture Day', identity_only=True),
                  survivor_key='ka')]}
    ii.after_persist(db, uid, letter)
    assert db.get_item_identity_links(uid) == []
    assert db.get_pending_event(b)['hidden_at'] is None


def test_a_different_span_is_not_a_copy(db):
    """Same words, but one is the whole week and one is a single day: two
    rows (a partial row beside its published span is a product call)."""
    uid = _user(db)
    w = _event(db, uid, 'ev-d1', 'Fall Break - no school', '2026-10-12')
    c = _event(db, uid, 'ev-d2', 'Fall Break - no school', '2026-10-12',
               cal_key='gms')
    letter = {'events': [
        {'title': 'Fall Break - no school', 'date': '2026-10-12', 'event_id': w},
        {'title': 'Fall Break - no school', 'date': '2026-10-12',
         'end_date': '2026-10-16', '_school_calendar': True, 'event_id': c}],
        'action_items': []}
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 2


def test_another_kids_identical_day_off_is_not_a_copy(db):
    uid = _user(db)
    w = _event(db, uid, 'ev-k1', 'Holiday - schools closed', '2026-10-12')
    c = _event(db, uid, 'ev-k2', 'Holiday - schools closed', '2026-10-12', cal_key='nw')
    letter = {'events': [
        {'title': 'Holiday - schools closed', 'date': '2026-10-12', 'child': 'Taylor',
         'location': 'CORE Community School', 'event_id': w},
        {'title': 'Holiday - schools closed', 'date': '2026-10-12', 'child': 'Logan',
         'location': 'Northwestern Middle School', '_school_calendar': True,
         'event_id': c}], 'action_items': []}
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 2
    assert db.get_item_identity_links(uid) == []


def test_a_published_calendar_row_is_never_tucked_away(db):
    uid = _user(db)
    cal = _event(db, uid, 'ev-pc', 'Columbus Day - no school', '2026-10-12', cal_key='s')
    keep = _event(db, uid, 'ev-em', 'Columbus Day (school closed)', '2026-10-12')
    letter = {'events': [{'title': 'Columbus Day (school closed)', 'date': '2026-10-12',
                          'event_id': keep, '_fold_key': 'k7'}], 'action_items': [],
              '_folded_store_twins': [_fold_note('event', cal, 'exact',
                                                 'Columbus Day - no school',
                                                 survivor_key='k7')]}
    ii.after_persist(db, uid, letter)
    assert db.get_pending_event(cal)['hidden_at'] is None


def test_same_source_copy_is_listed_with_undo(db):
    uid = _user(db)
    twin = _event(db, uid, 'ev-t2', 'Pay HHS cafeteria balance', '2026-10-09', source='g1')
    keep = _event(db, uid, 'ev-k2', "Pay Charlie's Harrison High cafeteria balance",
                  '2026-10-09', source='g1')
    letter = {'events': [{'title': "Pay Charlie's Harrison High cafeteria balance",
                          'date': '2026-10-09', 'event_id': keep, '_fold_key': 'k2'}],
              'action_items': [],
              '_folded_store_twins': [_fold_note('event', twin, 'paraphrase',
                                                 'Pay HHS cafeteria balance',
                                                 same_source=True)]}
    ii.after_persist(db, uid, letter)
    entry = letter['_one_brain_hidden'][-1]
    assert entry['id'] == twin and entry['kind'] == 'event'   # Undo link target


def test_a_row_with_no_link_keeps_its_id():
    letter = {'events': [{'title': 'Picture day', 'event_id': 'ev-1'}],
              'action_items': []}
    assert ii.one_id_one_row(letter, {}) == 0
    assert letter['events'][0]['event_id'] == 'ev-1'
    assert '_identity_alias_id' not in letter['events'][0]


def test_same_calendar_link_is_not_proof(db):
    """Codex review, 2026-10-10: one published calendar page can list
    several schools' days. Sharing its link and the dates is not proof the
    writer's row is a copy of this school's entry: two rows, nothing hidden."""
    uid = _user(db)
    link = 'https://district.example.org/calendar'
    w = _event(db, uid, 'ev-ln', 'Staff development - no school', '2026-10-16')
    c = _event(db, uid, 'ev-ln-cal', 'Staff development - no school', '2026-10-16',
               cal_key='nw')
    letter = {'events': [
        {'title': 'Staff development - no school', 'date': '2026-10-16',
         'child': 'Taylor', 'event_id': w, 'source_url': link},
        {'title': 'Staff development - no school', 'date': '2026-10-16',
         '_school_calendar': True, 'location': 'Northwestern Middle School',
         'event_id': c, 'source_url': link}],
        'action_items': []}
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 2
    assert db.get_pending_event(w)['hidden_at'] is None
    assert db.get_item_identity_links(uid) == []


def test_citing_the_calendar_label_is_not_enough_if_the_event_differs(db):
    """Codex re-review, 2026-10-11: a row whose cited subject is the
    calendar entry's own label, on the same day, but which is a different
    item (a medication form) must not be tucked away as a calendar copy."""
    uid = _user(db)
    w = _event(db, uid, 'ev-med', 'Return medication form', '2026-10-12')
    c = _event(db, uid, 'ev-med-cal', 'Holiday - schools closed', '2026-10-12',
               cal_key='nw')
    letter = {'events': [
        {'title': 'Return medication form', 'date': '2026-10-12',
         'event_id': w,
         'source_subject': 'Holiday - schools closed (Northwestern Middle School)'},
        {'title': 'Holiday - schools closed', 'date': '2026-10-12',
         '_school_calendar': True, 'location': 'Northwestern Middle School',
         'event_id': c}],
        'action_items': []}
    ii.after_persist(db, uid, letter)
    assert len(letter['events']) == 2
    assert db.get_pending_event(w)['hidden_at'] is None
    assert db.get_item_identity_links(uid) == []


def test_same_school_other_event_on_a_holiday_is_not_a_copy():
    """A school's own row that adds a word the calendar entry never says
    ("concert") is another event, even citing the label on that day."""
    assert not ii._same_calendar_title(
        'Northwestern Middle School: Holiday concert',
        'Holiday - schools closed', 'Northwestern Middle School')
    assert ii._same_calendar_title(
        'Northwestern Middle School: Holiday',
        'Holiday - schools closed', 'Northwestern Middle School')
    assert not ii._same_calendar_title(
        'Return medication form', 'Holiday - schools closed',
        'Northwestern Middle School')
