"""Grade-band vs roster grade, and the Nordy Club retail needle.

Anchors are the two embarrassing rows from the delivered 2026-08-27
morning wave (founder: "There will always be mistakes. But anything
embarrassing?"):

- Mark Anfang: subject led on "New Student Orientation (10th–12th
  Grade)" pilled on 9th-grader Jay, and a library row asserted
  "Grades 2–5 (Jay's eligible age band)" about the same 9th grader.
- Heather Soffer: Nordstrom's "Nordy Club ... A Month of Beauty"
  shipped as an open to-do pilled on five-year-old Luca.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from letter_grader import (  # noqa: E402
    check_grade_band_mismatch,
    check_wrong_kid_pill,
    _grade_mentions,
    _grade_ord,
    grade_letter,
)
import oneshot_digest as od  # noqa: E402


def _row(title, pill, details=None, kind='event', rid='id-1'):
    return {'title': title, 'pills': [pill] if pill else [],
            'details': details or [], 'kind': kind, 'id': rid}


def _parsed(*rows):
    return {'rows': list(rows), 'subject': '', 'preheader': '',
            'undated': []}


ROSTER = [{'name': 'Jay', 'grade': '9'},
          {'name': 'Taylor', 'grade': 'Pre-K'}]


class TestGradeOrd(unittest.TestCase):
    def test_shapes(self):
        self.assertEqual(_grade_ord('Pre-K'), -1)
        self.assertEqual(_grade_ord('prek'), -1)
        self.assertEqual(_grade_ord('K'), 0)
        self.assertEqual(_grade_ord('Kindergarten'), 0)
        self.assertEqual(_grade_ord('3'), 3)
        self.assertEqual(_grade_ord('3rd'), 3)
        self.assertEqual(_grade_ord('Grade 9'), 9)
        self.assertEqual(_grade_ord(9), 9)
        self.assertIsNone(_grade_ord(''))
        self.assertIsNone(_grade_ord(None))
        self.assertIsNone(_grade_ord('unknown'))


class TestGradeMentions(unittest.TestCase):
    def test_ordinal_range(self):
        m = _grade_mentions('New Student Orientation (10th–12th Grade)')
        self.assertEqual(m, [{10, 11, 12}])

    def test_grades_range(self):
        m = _grade_mentions('Summer Reading Challenge ends for Grades 2–5')
        self.assertEqual(m, [{2, 3, 4, 5}])

    def test_slash_pair(self):
        m = _grade_mentions('Modified sports for 7th/8th graders at 2:45 PM')
        self.assertEqual(m, [{7, 8}])

    def test_ampersand_pair(self):
        m = _grade_mentions('2nd & 3rd grade slot, 9-10 AM')
        self.assertEqual(m, [{2, 3}])

    def test_adults_listing_is_universal(self):
        # Mark's library TITLE names several bands and Adults — that is
        # everyone's mail and must not parse as one audience.
        m = _grade_mentions(
            'Summer Reading Challenge ends, Babies/Toddlers, PreK–1st '
            'Grade, Grades 2–5 and Adults')
        self.assertEqual(m, [])

    def test_birthday_and_session_never_parse(self):
        self.assertEqual(_grade_mentions("Mattheo's 8th birthday party"), [])
        self.assertEqual(_grade_mentions('Session 13 / Basketball Camp'), [])
        self.assertEqual(_grade_mentions('Summer camp: Week 11 ends'), [])

    def test_prek_and_kindergarten_cluster(self):
        m = _grade_mentions('Pre-K and Kindergarten families welcome')
        self.assertEqual(m, [{-1, 0}])

    def test_kindergarten_single(self):
        m = _grade_mentions('Kindergarten Transition Schedule')
        self.assertEqual(m, [{0}])


class TestGradeBandMismatch(unittest.TestCase):
    def test_mark_orientation_fires(self):
        parsed = _parsed(_row(
            'Scarsdale High School PTA: New Student Orientation '
            '(10th–12th Grade)', 'Jay',
            details=['Orientation for the Class of 2030.']))
        f = check_grade_band_mismatch(parsed, ROSTER)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]['check'], 'grade_band_mismatch')
        self.assertEqual(f[0]['severity'], 'fail')
        self.assertIn('Jay', f[0]['detail'])

    def test_mark_library_detail_fires(self):
        # The title lists every audience (skipped); the DETAIL asserts a
        # single band about Jay, and that is the fabrication.
        parsed = _parsed(_row(
            'Scarsdale Public Library Summer Reading Challenge ends, '
            'Babies/Toddlers, PreK–1st Grade, Grades 2–5 and Adults',
            'Jay',
            details=["Summer Reading Challenge ends for Grades 2–5 "
                     "(Jay's eligible age band)."]))
        f = check_grade_band_mismatch(parsed, ROSTER)
        self.assertEqual(len(f), 1)

    def test_heather_shape_kindergarten_on_older_sibling(self):
        roster = [{'name': 'Charles', 'grade': '3'},
                  {'name': 'Luca', 'grade': 'K'}]
        parsed = _parsed(_row(
            'Kindergarten Transition Schedule, Ethical Culture Fieldston '
            'School', 'Charles'))
        f = check_grade_band_mismatch(parsed, roster)
        self.assertEqual(len(f), 1)

    def test_band_that_fits_does_not_fire(self):
        roster = [{'name': 'Meyer', 'grade': '2'}]
        parsed = _parsed(_row(
            'Hoops 101: Saturday Clinic', 'Meyer',
            details=['2nd & 3rd grade slot, 9-10 AM; final clinic.']))
        self.assertEqual(check_grade_band_mismatch(parsed, roster), [])

    def test_matching_single_grade_does_not_fire(self):
        parsed = _parsed(_row('9th Grade Orientation', 'Jay'))
        self.assertEqual(check_grade_band_mismatch(parsed, ROSTER), [])

    def test_unknown_grade_never_fires(self):
        parsed = _parsed(_row(
            'Register Della for CYO Girls Basketball', 'Della',
            details=['Grades 3–8 travel basketball.']))
        # Della has no grade on file.
        self.assertEqual(
            check_grade_band_mismatch(parsed, [{'name': 'Della'}]), [])

    def test_names_only_roster_is_inert(self):
        parsed = _parsed(_row(
            'New Student Orientation (10th–12th Grade)', 'Jay'))
        self.assertEqual(
            check_grade_band_mismatch(parsed, ['Jay', 'Taylor']), [])

    def test_family_pill_skipped(self):
        parsed = _parsed(_row(
            'New Student Orientation (10th–12th Grade)', 'Family'))
        self.assertEqual(check_grade_band_mismatch(parsed, ROSTER), [])

    def test_multi_kid_pill_skipped(self):
        parsed = _parsed({'title': 'Grades 2–5 fun day',
                          'pills': ['Jay', 'Taylor'], 'details': [],
                          'kind': 'event', 'id': 'x'})
        self.assertEqual(check_grade_band_mismatch(parsed, ROSTER), [])

    def test_not_in_repair_whitelists(self):
        # Report-only by construction: letter_repair must never act on
        # this check unless someone deliberately whitelists it.
        import letter_repair
        self.assertNotIn('grade_band_mismatch', letter_repair.HIDE_CHECKS)
        self.assertNotIn('grade_band_mismatch', letter_repair.FOLD_CHECKS
                         if hasattr(letter_repair, 'FOLD_CHECKS') else ())
        self.assertNotIn('grade_band_mismatch',
                         letter_repair.RELABEL_CHECKS)


class TestDictRosterBackCompat(unittest.TestCase):
    def test_wrong_kid_pill_accepts_dict_roster(self):
        parsed = _parsed(_row('Pick up Taylor from rehearsal', 'Jay'))
        f = check_wrong_kid_pill(parsed, ROSTER)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]['check'], 'wrong_kid_pill')


class TestNordyClubNeedle(unittest.TestCase):
    ROW = ("As a Nordy Club member, you're first in line to RSVP for "
           "events during A Month of Beauty")

    def test_needle_matches_the_delivered_row(self):
        blob = self.ROW.lower()
        hit = next((n for n in od.RETAIL_MARKETING_NEEDLES if n in blob),
                   None)
        self.assertEqual(hit, 'nordy club')

    def test_junk_floor_hides_fresh_copy(self):
        os.environ['ONESHOT_JUNK_NEEDLES_FLOOR'] = '1'
        try:
            parsed = {'events': [], 'action_items': [
                {'task': self.ROW, 'child': 'Luca'}]}
            f = od.junk_needle_findings(parsed, children=['Charles', 'Luca'])
            self.assertEqual(len(f), 1)
            self.assertEqual(f[0]['action'], 'hide')
        finally:
            os.environ.pop('ONESHOT_JUNK_NEEDLES_FLOOR', None)

    def test_stored_copy_needs_the_store_flag(self):
        # Heather's actual state: the row is already in her store. The
        # needle alone must not touch it (store floor); needle + flag
        # hides it recoverably.
        os.environ['ONESHOT_JUNK_NEEDLES_FLOOR'] = '1'
        try:
            parsed = {'events': [], 'action_items': [
                {'task': self.ROW, 'child': 'Luca', '_conserved': True}]}
            os.environ.pop('JUNK_FLOOR_BEATS_STORE', None)
            self.assertEqual(
                od.junk_needle_findings(parsed, children=['Luca']), [])
            os.environ['JUNK_FLOOR_BEATS_STORE'] = '1'
            f = od.junk_needle_findings(parsed, children=['Luca'])
            self.assertEqual(len(f), 1)
        finally:
            os.environ.pop('ONESHOT_JUNK_NEEDLES_FLOOR', None)
            os.environ.pop('JUNK_FLOOR_BEATS_STORE', None)

    def test_school_email_never_matches(self):
        for text in (
                'Hyman Fine Health Office: Medication & Supply Drop-Off',
                'Register Meyer for the Hoop Lab Tryout Prep Intensive',
                'Club meeting for the beauty of nature photography'):
            blob = text.lower()
            self.assertIsNone(
                next((n for n in od.RETAIL_MARKETING_NEEDLES
                      if n in blob), None), text)


if __name__ == '__main__':
    unittest.main()
