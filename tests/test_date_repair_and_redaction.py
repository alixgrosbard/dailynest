"""Founder P1s from the 2026-08-14 manual QA, fixed the same night.

1. BROKEN DATES (retro_cleanup.fix_dates): real items with wrong dates hide
   in the far future instead of surfacing when needed.
     - impossible years: a deadline of "269-06-06" shipped in prod -> NULL;
     - deadline mono-culture: a tutor email whose 8 unrelated to-dos all got
       stamped with the March 2027 SSAT date -> deadlines NULL, tasks render
       as undated to-dos now.
   Nulling a date never deletes an item.

2. SENSITIVE-ID REDACTION (digest_sender): "Aetna Star Kids, ID 826195380"
   rendered verbatim in a digest co-parents and nannies receive. Contextual
   long numbers mask to their last two digits; bare digit runs (phones,
   dates, prices) never change. Flag SENSITIVE_ID_REDACTION_ENABLED,
   OFF = byte-identical.
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds
import retro_cleanup as rc
from database import Database


class RedactionUnit(unittest.TestCase):
    def test_contextual_ids_mask_to_last_two(self):
        s = "Confirm insurance (Aetna Star Kids, ID 826195380) is current"
        out = ds._redact_sensitive_ids(s)
        self.assertNotIn("826195380", out)
        self.assertIn("\u2022\u2022\u202280", out)  # masked to last two

    def test_policy_account_and_member_id_shapes(self):
        for s in ("policy # 12345678", "account no. 99887766",
                  "Member ID: 445566778899", "acct 123456"):
            self.assertNotRegex(ds._redact_sensitive_ids(s), r"\d{6,}")

    def test_phones_dates_prices_untouched(self):
        for s in ("Call (678) 208-4998 to reserve",
                  "Practice on 2026-08-14 at 5:30",
                  "Pay the $640 charge by June 15",
                  "Room 204, bus 1234"):
            self.assertEqual(ds._redact_sensitive_ids(s), s)

    def test_html_text_nodes_only(self):
        html = ('<a href="https://x.io/t?id=123456789">See email</a>'
                '<div>Aetna member id 826195380</div>')
        out = ds._redact_sensitive_ids_in_text_nodes(html)
        self.assertIn('id=123456789', out)          # href untouched
        self.assertNotIn('826195380', out)           # text node masked

    def test_flag_off_is_default(self):
        os.environ.pop('SENSITIVE_ID_REDACTION_ENABLED', None)
        self.assertFalse(ds._sensitive_id_redaction_enabled())


class FixDatesDB(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
        self.db = Database(self.tmp.name)
        self.uid = 'u-datefix'
        with self.db._connection() as conn:
            conn.execute(
                "INSERT INTO users (id, google_id, email, created_at) "
                "VALUES (?,?,?,?)",
                (self.uid, 'g-datefix', 'datefix@example.com',
                 '2026-08-01 00:00:00'))

    def tearDown(self):
        os.unlink(self.tmp.name)

    def _add_action(self, task, deadline, src='msg-1'):
        with self.db._connection() as conn:
            conn.execute(
                "INSERT INTO action_items (item_id, user_id, task, deadline, "
                "source_email_id, done) VALUES (?,?,?,?,?,0)",
                (f"a-{task}", self.uid, task, deadline, src))

    def _deadlines(self):
        with self.db._connection() as conn:
            return [r[0] for r in conn.execute(
                "SELECT deadline FROM action_items WHERE user_id = ? "
                "ORDER BY task", (self.uid,)).fetchall()]

    def _add_event(self, title, start_time, created_at='2026-08-10 00:00:00'):
        with self.db._connection() as conn:
            conn.execute(
                "INSERT INTO pending_events (event_id, user_id, title, "
                "start_time, created_at) VALUES (?,?,?,?,?)",
                (f"e-{title}", self.uid, title, start_time, created_at))

    def _event(self, title):
        with self.db._connection() as conn:
            return dict(zip(('start_time', 'hidden_at', 'hidden_reason'),
                        conn.execute(
                "SELECT start_time, hidden_at, hidden_reason FROM "
                "pending_events WHERE event_id = ?",
                (f"e-{title}",)).fetchone()))

    def test_impossible_year_event_hidden_recoverably(self):
        # start_time is NOT NULL by schema, so a broken-date EVENT is hidden
        # recoverably instead of un-dated.
        self._add_event('loan payment', '2031-07-30 00:00:00')
        rep = rc.fix_dates(self.db, execute=True)
        self.assertGreaterEqual(rep['impossible_year'], 1)
        ev = self._event('loan payment')
        self.assertIsNotNone(ev['hidden_at'])
        self.assertEqual(ev['hidden_reason'], 'retro_broken_date')

    def test_first_day_wrong_year_reanchored_to_twin(self):
        # The date_reader roll-forward shape: "First day of dance" from an
        # Aug 2026 email stamped 2027-06-10 (~10 months out). Twin 2026-06-10
        # is BEFORE created_at, so ambiguous -> hidden recoverably.
        self._add_event('First day of dance', '2027-06-10 00:00:00')
        # Announced-forward control: twin lands after created_at -> re-anchor.
        self._add_event('First day of tennis', '2027-08-20 00:00:00')
        rep = rc.fix_dates(self.db, execute=True)
        self.assertGreaterEqual(rep.get('first_day_wrong_year', 0), 2)
        dance = self._event('First day of dance')
        self.assertIsNotNone(dance['hidden_at'])
        tennis = self._event('First day of tennis')
        self.assertEqual(tennis['start_time'][:10], '2026-08-20')
        self.assertIsNone(tennis['hidden_at'])

    def test_camp_and_named_year_rows_exempt_from_retro_heal(self):
        # Sleepaway camps genuinely announce next summer a year out.
        self._add_event('First Day of Camp Central', '2027-06-28 00:00:00')
        self._add_event('Camp Walden First Session (Summer 2027)',
                        '2027-06-24 00:00:00')
        rc.fix_dates(self.db, execute=True)
        for t in ('First Day of Camp Central',
                  'Camp Walden First Session (Summer 2027)'):
            ev = self._event(t)
            self.assertIsNone(ev['hidden_at'], t)
            self.assertEqual(ev['start_time'][:4], '2027', t)

    def test_plausible_first_day_untouched(self):
        self._add_event('First day of golf', '2026-08-31 00:00:00')
        rc.fix_dates(self.db, execute=True)
        ev = self._event('First day of golf')
        self.assertEqual(ev['start_time'][:10], '2026-08-31')
        self.assertIsNone(ev['hidden_at'])

    def test_impossible_year_nulled_item_survives(self):
        self._add_action('a check spam folder', '269-06-06')
        rep = rc.fix_dates(self.db, execute=True)
        self.assertGreaterEqual(rep['impossible_year'], 1)
        with self.db._connection() as conn:
            row = conn.execute(
                "SELECT task, deadline FROM action_items WHERE user_id=?",
                (self.uid,)).fetchone()
        self.assertEqual(row[0], 'a check spam folder')  # item survives
        self.assertIsNone(row[1])

    def test_monoculture_deadlines_nulled(self):
        # The tutor-email shape: 8 unrelated tasks, one far-future date.
        for i in range(8):
            self._add_action(f'tutor task {i}', '2027-03-06', src='tutor-1')
        # Control: a real pair sharing a NEAR deadline stays.
        self._add_action('z near 1', '2026-08-20', src='school-1')
        self._add_action('z near 2', '2026-08-20', src='school-1')
        rep = rc.fix_dates(self.db, execute=True)
        self.assertEqual(rep['monoculture_deadlines'], 8)
        ds_ = self._deadlines()
        self.assertEqual(ds_.count(None), 8)
        self.assertEqual(ds_.count('2026-08-20'), 2)

    def test_small_same_deadline_groups_stay(self):
        # The Camp OTX shape (fleet dry-run lesson): 4 enrollment steps
        # genuinely due Feb 1 2027 - a real shared deadline, below mono_min=5.
        for i in range(4):
            self._add_action(f'trio {i}', '2027-03-06', src='tutor-2')
        rep = rc.fix_dates(self.db, execute=True)
        self.assertEqual(rep['monoculture_deadlines'], 0)
        self.assertNotIn(None, self._deadlines())

    def test_dry_run_writes_nothing(self):
        self._add_action('a broken', '269-06-06')
        rep = rc.fix_dates(self.db, execute=False)
        self.assertTrue(rep['dry_run'])
        self.assertEqual(self._deadlines(), ['269-06-06'])


if __name__ == '__main__':
    unittest.main()
