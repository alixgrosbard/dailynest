"""A wrong fold that loses a real item is worse than a repeat.

Engineering review of PR #584 (2026-10-05). Each must-stay-two pair below is
a pair a looser fold would have merged, losing one of the two; each positive
case beside it is a fold the approved answer key relies on and must keep.
"""
import letter_standard as ls
import oneshot_digest as od
import row_hygiene as rh

KIDS = ['Julian', 'Mason']
ORGS = rh.org_names_from_children([{'name': 'Julian'}, {'name': 'Mason'}])


def ev(title, date, time='', kid='', desc='', **kw):
    row = {'title': title, 'date': date, 'time': time, 'child': kid,
           'description': desc}
    row.update(kw)
    return row


class _Db:
    def __init__(self):
        self.hidden = []

    def mark_event_hidden(self, user_id, row_id, reason):
        self.hidden.append(('event', row_id, reason))

    def mark_action_hidden(self, user_id, row_id, reason):
        self.hidden.append(('action', row_id, reason))


# --- A. a fold never hides a stored row by default --------------------------

class TestFoldDoesNotHideTheStore:
    def _folded(self):
        a = ev('Greenwich Pediatric Dental: Oliver', '2026-10-16', '9:30 AM',
               'Oliver', 'Please call with questions.', gmail_id='g-d',
               _carried=True, _carried_id='dental-a')
        b = ev("Greenwich Pediatric Dental: Oliver's appointment", '2026-10-16',
               '9:30 AM', 'Oliver', 'Call the office with questions.',
               location='4 Dearfield Drive', gmail_id='g-d', _carried=True,
               _carried_id='dental-b')
        parsed = {'events': [a, b], 'action_items': []}
        od.finalize_one_brain_letter(parsed, [{'name': 'Oliver'}],
                                     today_iso='2026-10-05')
        assert len(parsed['events']) == 1
        survivor = parsed['events'][0]
        survivor['event_id'] = survivor['_carried_id']
        return parsed

    def test_off_by_default(self, monkeypatch):
        monkeypatch.delenv('FOLD_HIDES_STORED_TWINS', raising=False)
        assert od.fold_hides_stored_twins_enabled() is False

    def test_by_default_nothing_stored_is_hidden(self, monkeypatch, capsys):
        monkeypatch.delenv('FOLD_HIDES_STORED_TWINS', raising=False)
        parsed = self._folded()
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        od._persist_one_brain_hidden(db, 'u1', parsed)
        assert db.hidden == []
        assert 'stored twins left open' in capsys.readouterr().out

    def test_the_switch_restores_the_hide(self, monkeypatch):
        monkeypatch.setenv('FOLD_HIDES_STORED_TWINS', '1')
        parsed = self._folded()
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        assert len(db.hidden) == 1 and db.hidden[0][2] == 'duplicate_fold'

    def test_the_switch_is_a_registered_flag(self):
        import web_server
        assert 'FOLD_HIDES_STORED_TWINS' in [k[0] for k in web_server._KNOWN_FLAGS]


# --- B. a carried row folds only into what are_duplicates calls the same ----

class TestCarriedRewrite:
    def _pairs(self, carried, fresh, kind='event'):
        carried.update(_carried=True, _carried_id='c1')
        return rh.carried_rewrite_pairs([carried, fresh], kind, KIDS, ORGS)

    def test_pajama_day_and_crazy_hair_day_stay_two(self):
        c = ev('Spirit Week: Pajama Day', '2026-10-14', '', '', gmail_id='g1')
        f = ev('Spirit Week: Crazy Hair Day', '2026-10-14', '', '', gmail_id='g1')
        assert self._pairs(c, f) == []

    def test_book_fair_opens_and_family_night_stay_two(self):
        c = ev('Book Fair opens', '2026-10-14', '', '', gmail_id='g1')
        f = ev('Book Fair family night 6pm', '2026-10-14', '6:00 PM', '',
               gmail_id='g1')
        assert self._pairs(c, f) == []

    def test_a_rewrite_of_the_same_row_still_pairs(self):
        c = ev('Fourth Universalist: K-5 RE class', '2026-10-04', '9:30 AM',
               '', gmail_id='g1')
        f = ev('Fourth Universalist: K-5 RE class', '2026-10-04', '9:30 AM',
               '', 'Bring a Bible.', gmail_id='g1')
        pairs = self._pairs(c, f)
        assert len(pairs) == 1 and pairs[0][1] is f


# --- C. an undated row folds into a dated one only at main's bar ------------

class TestUndatedIntoDated:
    def _same(self, a, b):
        return rh.are_duplicates(a, b, 'event', KIDS, ORGS)

    def test_piano_lesson_is_not_the_recital(self):
        a = ev('Piano lesson', '', '4:00 PM', 'Julian')
        b = ev('Piano lesson recital', '2026-10-13', '4:00 PM', 'Julian')
        assert not self._same(a, b) and not self._same(b, a)

    def test_soccer_practice_is_not_team_photos(self):
        a = ev('Soccer practice', '', '4:00 PM', 'Mason')
        b = ev('Soccer practice team photos', '2026-10-13', '4:00 PM', 'Mason')
        assert not self._same(a, b) and not self._same(b, a)

    def test_three_words_but_a_new_fact_is_not_a_place(self):
        a = ev('Dribbl makeup class', '', '10:30 AM', 'Julian')
        b = ev('Dribbl makeup class recital', '2026-10-10', '10:30 AM', 'Julian')
        assert not self._same(a, b)

    def test_dribbl_makeup_julian_still_folds_into_the_dated_row(self):
        a = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', 'Julian')
        b = ev('Dribbl makeup — Julian', '', '10:30 AM', 'Julian')
        assert self._same(a, b) and self._same(b, a)
        events, _actions, dropped = ls.one_fact_one_row([a, b], [], KIDS, ORGS)
        assert events == [a] and len(dropped) == 1


# --- D. a day row beneath a span is absorbed only if it adds nothing --------

class TestDayInsideASpan:
    def _span(self):
        return ev('Camp Ramapo', '2026-10-12', '9:00 AM', 'Julian',
                  end_date='2026-10-16', gmail_id='g-span')

    def test_a_field_trip_day_stays(self):
        day = ev('Camp Ramapo', '2026-10-14', '9:00 AM', 'Julian',
                 'Field trip to the aquarium; bring a bag lunch.',
                 gmail_id='g-day')
        kept, dropped = rh.drop_days_inside_published_span(
            [self._span(), day], KIDS, ORGS)
        assert day in kept and not dropped

    def test_a_plain_restatement_is_still_absorbed(self):
        day = ev('Camp Ramapo', '2026-10-14', '9:00 AM', 'Julian', '',
                 gmail_id='g-day')
        span = self._span()
        kept, dropped = rh.drop_days_inside_published_span([span, day], KIDS, ORGS)
        assert kept == [span] and len(dropped) == 1


# --- E. closure days merge only when something ties them to one place -------

class TestClosureDaysMerge:
    def test_two_schools_bare_no_school_days_stay_two(self):
        a = ev('No school', '2026-10-12', '', '', source_sender='Office <office@ps267.org>',
               gmail_id='m1')
        b = ev('No school', '2026-10-13', '', '', source_sender='Office <office@ps321.org>',
               gmail_id='m2')
        kept, dropped = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert len(kept) == 2 and not dropped

    def test_the_same_sender_domain_merges(self):
        a = ev('No school', '2026-10-12', '', '', source_sender='A <a@ps267.org>',
               gmail_id='m1')
        b = ev('No school', '2026-10-13', '', '', source_sender='B <b@ps267.org>',
               gmail_id='m2')
        kept, _ = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert len(kept) == 1 and kept[0]['end_date'] == '2026-10-13'

    def test_a_shared_location_merges(self):
        a = ev('No school', '2026-10-12', '', '', location='PS 267', gmail_id='m1')
        b = ev('No school', '2026-10-13', '', '', location='PS 267', gmail_id='m2')
        kept, _ = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert len(kept) == 1

    def test_a_shared_kid_merges(self):
        a = ev('No school', '2026-10-12', '', 'Mason', gmail_id='m1')
        b = ev('No school', '2026-10-13', '', 'Mason', gmail_id='m2')
        kept, _ = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert len(kept) == 1

    def test_pace_fall_break_still_merges(self):
        a = ev('Pace: No school — Fall Break', '2026-10-12', '', '', gmail_id='m1')
        b = ev('Pace: No school — Fall Break', '2026-10-13', '', '', gmail_id='m2')
        kept, dropped = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert len(kept) == 1 and kept[0]['end_date'] == '2026-10-13'
        assert len(dropped) == 1
