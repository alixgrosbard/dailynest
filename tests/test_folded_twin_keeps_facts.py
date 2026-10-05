"""A fold keeps one row, and that row keeps what only its twin said.

Product review of the same-fact folds (2026-10-05): when two rows were the
same fact the survivor sometimes lost the facts only the folded twin had
("Light blue background" under the school's Picture Day, "second grade
should wear class color" on Field Day), an undated twin that named Julian
folded into a dated row and the kid-tag audit then left no pill, and a
merged closure span printed a dangling "Lower School closed;". Which rows
fold is unchanged; these tests pin what the surviving row says.
"""
import kid_tag
import letter_standard as ls
import oneshot_digest as od
import row_hygiene as rh
import same_fact_judge as sfj

# Julian's school is on file: while a sibling's school is unknown, a
# school-wide day is not folded onto one kid (PM review 2026-10-05).
JORDAN = [{'name': 'Julian', 'school': 'Brooklyn Free Preschool'},
          {'name': 'Mason', 'school': 'East Side Elementary School (PS 267)'}]
KIDS, ORGS = ['Julian', 'Mason'], rh.org_names_from_children(JORDAN)


def ev(title, date, time='', kid='', desc='', **kw):
    row = {'title': title, 'date': date, 'time': time, 'child': kid,
           'description': desc}
    row.update(kw)
    return row


def _fold(rows):
    events, _a, dropped = ls.one_fact_one_row(rows, [], KIDS, ORGS)
    return events, dropped


class TestDetailSurvivesTheFold:
    def test_picture_day_keeps_both_detail_lines(self):
        g = ev('Mason: picture day', '2026-10-05', '', 'Mason',
               'Dolma will make sure he knows what to wear.', gmail_id='g-g')
        h = ev('PS 267: Picture Day', '2026-10-05', '', '',
               'Light blue background; dress children however they are most '
               'comfortable.', gmail_id='g-h')
        kept, dropped = _fold([g, h])
        assert len(kept) == 1 and len(dropped) == 1
        text = kept[0]['description']
        assert 'Dolma will make sure he knows what to wear' in text
        assert 'Light blue background' in text
        assert 'comfortable' in text

    def test_field_day_keeps_the_class_color_line(self):
        a = ev('Field Day', '2026-10-09', '', 'Mason',
               'Bring a water bottle.', gmail_id='g-a')
        b = ev('PS 267: Field Day', '2026-10-09', '', '',
               'Second grade should wear class color; end of first quarter.',
               gmail_id='g-b')
        kept, _ = _fold([a, b])
        assert len(kept) == 1
        text = kept[0]['description'].lower()
        assert 'water bottle' in text and 'class color' in text

    def test_a_line_the_survivor_already_says_is_not_repeated(self):
        a = ev('Mason: picture day', '2026-10-05', '', 'Mason',
               'Wear the light blue shirt. Bring the form.', gmail_id='g-a')
        b = ev('PS 267: Picture Day', '2026-10-05', '', '',
               'Wear the light blue shirt.', gmail_id='g-b')
        kept, _ = _fold([a, b])
        assert kept[0]['description'].count('light blue') == 1

    def test_the_twins_date_echo_is_not_copied_over(self):
        survivor = ev('Mason: picture day', '2026-10-05', '8:30 AM', 'Mason',
                      'Bring the form.')
        twin = ev('PS 267: Picture Day', '2026-10-05', '8:30 AM', '',
                  'Monday, Oct 5 at 8:30 AM. Light blue background.')
        text = rh.merge_detail(survivor, twin, 'event')
        assert 'Light blue background' in text and 'Bring the form' in text
        assert '8:30' not in text and 'Oct 5' not in text

    def test_the_detail_stays_within_the_cap(self):
        survivor = ev('Mason: picture day', '2026-10-05', '', 'Mason', 'Short.')
        twin = ev('PS 267: Picture Day', '2026-10-05', '', '',
                  ''.join('Extra fact number %d is here. ' % i for i in range(30)))
        text = rh.merge_detail(survivor, twin, 'event')
        assert text.startswith('Short.') and 'Extra fact number 0' in text
        assert len(text) <= rh.DETAIL_HARD_CAP

    def test_merge_detail_replaces_a_detail_wholly_inside_the_twins(self):
        a = ev('x', '2026-10-05', desc='Bring cleats')
        b = ev('x', '2026-10-05', desc='Bring cleats and water')
        assert rh.merge_detail(a, b, 'event') == 'Bring cleats and water'

    def test_the_judges_merge_keeps_both_lines_too(self):
        a = ev('Mason: picture day', '2026-10-05', '', 'Mason', 'Wear blue.')
        b = ev('PS 267: Picture Day', '2026-10-05', '', '', 'Forms due Friday.')
        sfj._merge(a, b, 'event')
        assert 'Wear blue' in a['description'] and 'Forms due Friday' in a['description']

    def test_the_oneshot_exact_fold_keeps_both_lines(self):
        a = ev('Mason: picture day', '2026-10-05', '', 'Mason', 'Wear blue.')
        b = ev('Mason: picture day', '2026-10-05', '', 'Mason', 'Forms due Friday.')
        od._one_brain_merge_twin(a, b)
        assert 'Wear blue' in a['description'] and 'Forms due Friday' in a['description']


class TestKidSurvivesTheFold:
    def _rows(self):
        dated = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', 'Julian',
                   gmail_id='g-i')
        undated = ev('Dribbl makeup — Julian', '', '10:30 AM', 'Julian',
                     location='Dalton (Dribbl)', gmail_id='g-j')
        return dated, undated

    def test_the_survivor_keeps_julian_through_the_kid_tag_audit(self):
        dated, undated = self._rows()
        kept, dropped = _fold([dated, undated])
        assert kept == [dated] and len(dropped) == 1
        assert rh.row_kid(kept[0]) == 'Julian'
        assert kid_tag.decide(kept[0], JORDAN, 'title') is None  # pill kept
        parsed = {'events': kept}
        assert kid_tag.audit_letter(parsed, JORDAN) == 0
        assert rh.row_kid(parsed['events'][0]) == 'Julian'

    def test_without_the_carried_words_the_audit_would_have_blanked_it(self):
        dated, undated = self._rows()
        assert kid_tag.decide(dated, JORDAN, 'title') == kid_tag.BLANK

    def test_a_twin_that_proves_nothing_does_not_prove_the_kid(self):
        # The twin's own words name no kid; its pill was a guess the audit
        # would have blanked on the twin itself, and still does.
        dated = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', '')
        twin = ev('Dribbl makeup', '', '10:30 AM', 'Julian')
        rh.absorb_twin(dated, twin, 'event')
        assert kid_tag.decide(dated, JORDAN, 'title') == kid_tag.BLANK

    def test_a_named_survivor_is_never_renamed(self):
        dated = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', 'Julian')
        twin = ev('Dribbl makeup — Mason', '', '10:30 AM', 'Mason')
        rh.absorb_twin(dated, twin, 'event')
        assert rh.row_kid(dated) == 'Julian'
        assert 'Mason' not in str(dated.get('_kid_evidence', ''))

    def test_the_hygiene_pass_carries_the_kid_too(self):
        dated, undated = self._rows()
        kept, folded = rh.fold_duplicates([dated, undated], 'event', KIDS, ORGS)
        assert len(folded) == 1
        for twin, survivor in folded:
            rh.absorb_twin(survivor, twin, 'event')
        assert rh.row_kid(kept[0]) == 'Julian'
        assert kid_tag.decide(kept[0], JORDAN, 'title') is None


class TestSpanDetailIsClean:
    def _days(self, a_desc, b_desc):
        a = ev('Fall Break (no school)', '2026-10-12', '', '', a_desc,
               gmail_id='g1', location='PS 267')
        b = ev('Fall Break (no school)', '2026-10-13', '', '', b_desc,
               gmail_id='g2', location='PS 267')
        return a, b

    def test_a_dangling_semicolon_is_closed(self):
        a, b = self._days('Lower School closed; first day.',
                          'Lower School closed; second day.')
        out, dropped = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert len(out) == 1 and out[0]['end_date'] == '2026-10-13'
        assert out[0]['description'] == 'Lower School closed.'

    def test_a_lowercase_fragment_is_sentence_cased(self):
        a, b = self._days('school closed.', 'school closed.')
        out, _ = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert out[0]['description'] == 'School closed.'

    def test_nothing_shared_leaves_no_detail_line(self):
        a, b = self._days('Lower School closed.', 'Upper School closed.')
        out, _ = rh.merge_consecutive_closure_days([a, b], KIDS, ORGS)
        assert len(out) == 1 and not out[0]['description']

    def test_clean_detail_never_adds_or_drops_words(self):
        assert rh.clean_detail(' ; closed for the day;') == 'Closed for the day.'
        assert rh.clean_detail('') == ''
