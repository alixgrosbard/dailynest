"""BODY_TRUTH_SURFACES — the opening sentence, the inbox preview, and the
plain-text twin all come from the letter the HTML actually rendered.

Graded off the Resend HTML that shipped 2026-08-30 (house rule: the letter is
the HTML body Gmail shows, never the plain-text part of the same payload):

  * Felicia (first ever briefing, Resend c2a5d957): the hidden preheader read
    "Adaleigh's Cocke County Middle FFA meeting is on the calendar for
    Tuesday, September 8 at 3:30 PM in the Innovation" and the HTML body had
    three to-dos and no events section at all. The HTML rendered NO narrative
    paragraph; the preheader and the plain text both reached past the render
    into parsed_data['summary'].
  * Allison Grant (Resend 937e9143): her entire opening paragraph shipped in
    the plain text and appears nowhere in the HTML.

Pins:
  - the plain-text intro is the HTML's narrative text, applied after every
    legacy intro branch, so the two parts cannot diverge;
  - an EMPTY snapshot (HTML rendered no paragraph) means no plain-text
    paragraph either, and no blank line where it used to sit;
  - a None snapshot (no narrative composed this render) is byte-identical to
    the legacy path, and so is the flag set to an off-value;
  - the preheader quotes the rendered narrative, falls back to the first
    RENDERED ROW, and only then to the greeting -- it never quotes the raw
    summary;
  - _surface_text is the one "what does this block say" comparator, and it
    distinguishes '' (nothing rendered) from a caller's own None.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds
from digest_sender import DigestSender


# Felicia's real summary, the string that reached three surfaces and was
# honoured by only one of them.
FELICIA_SUMMARY = (
    "Adaleigh\u2019s Cocke County Middle FFA meeting is on the calendar for "
    "Tuesday, September 8 at 3:30 PM in the Innovation Center Ag Room. Still "
    "on your list: review Color Sort on Riott\u2019s tablet, pick up his "
    "birth-certificate copy at Edgemont, and get school supplies from the "
    "posted lists for Adaleigh, Paisley, and Riott."
)

NARRATIVE_HTML = (
    '<div style="border-left:3px solid #E8726A;">'
    '<p style="font-size:16px;">Two forms and a pickup, then you&#x27;re '
    'clear.</p></div>'
)


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def _parsed(events=None, actions=None, changes=None, summary="x"):
    return {
        'summary': summary,
        'events': list(events or []),
        'action_items': list(actions or []),
        'schedule_changes': list(changes or []),
        'items_to_bring': [],
        'reminders': [],
        'coming_up': [],
    }


class FlagHelper(unittest.TestCase):
    def test_default_on(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('BODY_TRUTH_SURFACES', None)
            self.assertTrue(ds._body_truth_surfaces_enabled())

    def test_off_values(self):
        for v in ('0', 'false', 'no', 'off', ' Off '):
            with mock.patch.dict(os.environ, {'BODY_TRUTH_SURFACES': v}):
                self.assertFalse(ds._body_truth_surfaces_enabled())

    def test_on_values(self):
        for v in ('1', 'true', 'yes', 'on', ''):
            with mock.patch.dict(os.environ, {'BODY_TRUTH_SURFACES': v}):
                self.assertTrue(ds._body_truth_surfaces_enabled())


class SurfaceText(unittest.TestCase):
    def test_strips_tags_decodes_entities_collapses_space(self):
        self.assertEqual(
            ds._surface_text(NARRATIVE_HTML),
            "Two forms and a pickup, then you're clear.")

    def test_empty_in_empty_out(self):
        for v in ('', None, 0):
            self.assertEqual(ds._surface_text(v), '')

    def test_nothing_rendered_is_empty_not_none(self):
        """'' and None must stay distinguishable at the call site: '' means
        the HTML rendered nothing, None means we never looked."""
        self.assertIsInstance(ds._surface_text(''), str)


class TextIntroIsBodyTruth(unittest.TestCase):
    """_generate_text's opening paragraph is a copy of the HTML's."""

    def _text(self, snapshot, summary=FELICIA_SUMMARY, env=None):
        s = _sender()
        if snapshot is not ...:
            s._v2_rendered_narrative_text = snapshot
        with mock.patch.dict(os.environ, env or {}, clear=False):
            for k in ('BODY_TRUTH_SURFACES', 'TRUTH_LIST_TEXT_ENABLED'):
                if not (env or {}).get(k):
                    os.environ.pop(k, None)
            return s._generate_text(
                _parsed(actions=[{'task': 'Pick up birth certificate copy',
                                  'child': 'Riott'}], summary=summary), 4)

    def test_rendered_narrative_wins_over_raw_summary(self):
        text = self._text("Two forms and a pickup, then you're clear.")
        self.assertIn("Two forms and a pickup", text)
        self.assertNotIn('Cocke County Middle FFA', text)

    def test_empty_snapshot_drops_the_paragraph(self):
        """Felicia's shape: the HTML rendered no narrative, so the plain text
        gets none -- the FFA meeting is not announced by a part of the email
        the body does not back up."""
        text = self._text('')
        self.assertNotIn('Cocke County Middle FFA', text)
        self.assertNotIn('September 8', text)

    def test_empty_snapshot_leaves_no_blank_gap(self):
        text = self._text('')
        self.assertNotIn('\n\n\n', text)

    def test_none_snapshot_keeps_legacy_summary(self):
        text = self._text(None)
        self.assertIn('Cocke County Middle FFA', text)

    def test_flag_off_is_byte_identical(self):
        off = {'BODY_TRUTH_SURFACES': '0'}
        with_snapshot = self._text('', env=off)
        no_snapshot = self._text(None, env=off)
        self.assertEqual(with_snapshot, no_snapshot)
        self.assertIn('Cocke County Middle FFA', with_snapshot)

    def test_em_dash_house_rule_applies_to_the_copied_paragraph(self):
        text = self._text('Two forms \u2014 then you are clear.')
        self.assertNotIn('\u2014', text)


class LeadRowText(unittest.TestCase):
    def test_first_emitted_row_wins(self):
        s = _sender()
        s._v2_rendered_op_items = [
            ('action', {'task': 'Get Edgemont school supplies'}),
            ('event', {'title': 'FFA meeting'}),
        ]
        self.assertEqual(s._body_truth_lead_row_text(),
                         'Get Edgemont school supplies')

    def test_skips_untitled_rows_and_decodes_entities(self):
        s = _sender()
        s._v2_rendered_op_items = [
            ('action', {'task': '   '}),
            ('event', {'title': 'Central&#x27;s picnic'}),
        ]
        self.assertEqual(s._body_truth_lead_row_text(), "Central's picnic")

    def test_fails_open_to_empty(self):
        s = _sender()
        s._v2_rendered_op_items = None
        self.assertEqual(s._body_truth_lead_row_text(), '')


class PreheaderNeverOutrunsTheBody(unittest.TestCase):
    """End to end through the real _generate_html_v2, on Felicia's shape: a
    summary naming a dated event, a body with only to-dos."""

    def _render(self, env=None):
        import shutil
        import tempfile
        from datetime import date, timedelta
        from database import Database
        d = tempfile.mkdtemp()
        try:
            db = Database(db_path=d + '/t.db')
            uid = db.create_user('felicia@example.com', 'g-x', 'Felicia')
            s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
            soon = (date.today() + timedelta(days=2)).isoformat()
            parsed = _parsed(
                actions=[{'task': 'Get Edgemont school supplies from the '
                                  'posted lists', 'deadline': soon,
                          'child': 'Adaleigh', 'source_email_id': 'g1',
                          'parent_actionable': 1},
                         {'task': 'Pick up birth certificate copy at '
                                  'Edgemont', 'deadline': soon,
                          'child': 'Riott', 'source_email_id': 'g2',
                          'parent_actionable': 1}],
                summary=FELICIA_SUMMARY)
            with mock.patch.dict(os.environ, env or {}, clear=False):
                if not (env or {}).get('BODY_TRUTH_SURFACES'):
                    os.environ.pop('BODY_TRUTH_SURFACES', None)
                html = s._generate_html_v2(dict(parsed), email_count=4)
            return s, html
        finally:
            shutil.rmtree(d, ignore_errors=True)

    @staticmethod
    def _preheader(html):
        """The hidden inbox-preview span is the first display:none div."""
        import re
        m = re.search(r'display:none[^>]*>(.*?)</div>', html, re.S)
        return ds._surface_text(m.group(1)) if m else ''

    def test_preview_line_never_names_an_absent_meeting(self):
        s, html = self._render()
        pre = self._preheader(html)
        body = ds._surface_text(html)
        self.assertNotIn('Cocke County Middle FFA', pre)
        # And the body genuinely does not contain it, which is what made the
        # old preview line a lie rather than a paraphrase.
        self.assertNotIn('Cocke County Middle FFA', body)

    def test_preview_line_comes_from_the_letter(self):
        s, html = self._render()
        pre = self._preheader(html)
        self.assertTrue(pre.strip(), 'preheader must not be empty')
        rendered = ds._surface_text(html)
        # Every preheader we can now emit is either the rendered narrative,
        # a rendered row, or the greeting -- all three are in the letter.
        self.assertTrue(
            pre.rstrip('.').split('.')[0][:40] in rendered
            or pre.split(',')[0] in rendered,
            f'preheader {pre!r} is not grounded in the rendered body')

    def test_narrative_snapshot_is_set_and_agrees_with_the_html(self):
        s, html = self._render()
        snap = getattr(s, '_v2_rendered_narrative_text', 'MISSING')
        self.assertIsInstance(snap, str)
        if snap:
            self.assertIn(snap[:40], ds._surface_text(html))

    def test_flag_off_restores_the_raw_summary_preview(self):
        """The defect, pinned: with the switch off the preview line quotes the
        pre-render summary again."""
        s, html = self._render(env={'BODY_TRUTH_SURFACES': '0'})
        self.assertIn('Cocke County Middle FFA', self._preheader(html))


class SnapshotSurvivorCheck(unittest.TestCase):
    """The finalize-time presence test: a paragraph counts as rendered only
    if its exact HTML is still in the final body (the discarded
    compact/hard-fit inner-render case)."""

    def test_absent_narrative_resolves_to_empty(self):
        s = _sender()
        s._v2_narrative_html_str = NARRATIVE_HTML
        # Simulate the finalize block's own logic on an html that dropped it.
        html_out = '<html><body>rows only</body></html>'
        nar = s._v2_narrative_html_str
        result = (ds._surface_text(nar)
                  if nar and nar in html_out else '')
        self.assertEqual(result, '')

    def test_present_narrative_resolves_to_its_text(self):
        html_out = '<html>' + NARRATIVE_HTML + '</html>'
        nar = NARRATIVE_HTML
        result = (ds._surface_text(nar)
                  if nar and nar in html_out else '')
        self.assertEqual(result,
                         "Two forms and a pickup, then you're clear.")


class FourOutputsAgree(unittest.TestCase):
    """One bug, four outputs: subject, hidden preview line, plain-text part,
    footer count. Heather Carraway's letter, 2026-08-30, showed eleven items,
    recorded ten, said "+ 9 more" (ten) in the subject, listed nineteen in the
    plain text and counted fourteen in that part's footer.

    The eleventh item was in the "Date to confirm" section, which rendered a
    visible row and recorded nothing in the two survivor ledgers -- so the
    count-accuracy arrangement was not failing, a producer was rendering
    outside it.
    """

    def _render(self):
        import shutil
        import tempfile
        from datetime import date, timedelta
        from database import Database
        d = tempfile.mkdtemp()
        try:
            db = Database(db_path=d + '/t.db')
            uid = db.create_user('heather@example.com', 'g-h', 'Heather')
            s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
            soon = (date.today() + timedelta(days=3)).isoformat()
            parsed = _parsed(
                events=[
                    {'title': 'GKIDS Parent Report sent home', 'date': soon,
                     'child': 'Family', 'source_email_id': 'h1'},
                    # The date-provenance guard stripped a guessed date, so
                    # this renders under "Date to confirm" -- visible, and
                    # until now invisible to every count.
                    {'title': "Spirit Night at Willy's Mexicana Grill",
                     'date': '', '_date_stripped': True,
                     'child': 'Family', 'source_email_id': 'h2'},
                ],
                actions=[
                    {'task': 'Purchase Cambridge Athletics All-Sports Pass',
                     'deadline': soon, 'child': 'Family',
                     'source_email_id': 'h3', 'parent_actionable': 1},
                    {'task': 'Review Cambridge High School club list',
                     'deadline': soon, 'child': 'Family',
                     'source_email_id': 'h4', 'parent_actionable': 1},
                ],
                summary='Two to-dos and a picnic.')
            with mock.patch.dict(os.environ, {}, clear=False):
                for k in ('BODY_TRUTH_SURFACES', 'TRUTH_LIST_TEXT_ENABLED'):
                    os.environ.pop(k, None)
                html = s._generate_html_v2(dict(parsed), email_count=6)
                text = s._generate_text(dict(parsed), 6)
            return s, html, text
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_undated_row_is_recorded_as_a_survivor(self):
        s, html, _ = self._render()
        self.assertIn('Date to confirm', html)
        titles = [(it.get('title') or it.get('task') or '')
                  for _k, it in (s._v2_truth_items or [])]
        self.assertIn("Spirit Night at Willy's Mexicana Grill", titles)

    def test_ledgers_stay_parallel(self):
        s, _, _ = self._render()
        self.assertEqual(len(s._v2_rendered_op_rows),
                         len(s._v2_rendered_op_items))
        self.assertIsInstance(s._v2_truth_items, list)

    def test_text_item_lines_match_the_rendered_row_count(self):
        s, _, text = self._render()
        # Item lines are indented two spaces; a dated event's date sub-line is
        # indented four.
        items = [ln for ln in text.splitlines()
                 if ln.startswith('  ') and not ln.startswith('    ')]
        self.assertEqual(len(items), s._v2_rendered_op_row_count)

    def test_footer_count_matches_the_rendered_row_count(self):
        import re
        s, _, text = self._render()
        m = re.search(r'DailyNest found (\d+) thing', text)
        self.assertIsNotNone(m, 'footer count line missing')
        self.assertEqual(int(m.group(1)), s._v2_rendered_op_row_count)

    def test_undated_row_reaches_the_plain_text(self):
        _, _, text = self._render()
        self.assertIn("Spirit Night at Willy's Mexicana Grill", text)

    def test_undated_row_can_never_lead_the_subject(self):
        """It has no date by definition, so subject_voice drops it -- which is
        why recording it is safe for the count without touching the lead."""
        import subject_voice as sv
        from datetime import datetime
        self.assertIsNone(
            sv._rel_of('', datetime.now().date()))


class OneBrainPreheader(unittest.TestCase):
    def test_leads_with_a_row_not_the_summary(self):
        import shutil
        import tempfile
        from datetime import date
        from database import Database
        d = tempfile.mkdtemp()
        try:
            db = Database(db_path=d + '/t.db')
            uid = db.create_user('ob@example.com', 'g-ob', 'Pat')
            s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
            parsed = _parsed(
                actions=[{'task': 'Return Outdoor Ed forms',
                          'deadline': date.today().isoformat(),
                          'child': 'Charles', 'source_email_id': 'g9'}],
                summary=FELICIA_SUMMARY)
            parsed['_one_brain_two_layer'] = True
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop('BODY_TRUTH_SURFACES', None)
                html = s._generate_html_v2_one_brain(dict(parsed), 4)
            self.assertNotIn('Cocke County Middle FFA', html)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class LeadRowSkipsDemoted(unittest.TestCase):
    """_subject_demoted's contract: an uncertain row stays in the body but
    never leads the subject or the preview. This picker feeds the preview."""

    def test_uncertain_row_does_not_lead(self):
        s = _sender()
        s._v2_rendered_op_items = [
            ('event', {'title': 'Maybe a gala', '_check_uncertain': True}),
            ('action', {'task': 'Return the field-trip form'}),
        ]
        self.assertEqual(s._body_truth_lead_row_text(),
                         'Return the field-trip form')

    def test_plain_first_row_still_leads(self):
        s = _sender()
        s._v2_rendered_op_items = [
            ('action', {'task': 'Return the field-trip form'}),
        ]
        self.assertEqual(s._body_truth_lead_row_text(),
                         'Return the field-trip form')

    def test_all_demoted_falls_open_to_empty(self):
        s = _sender()
        s._v2_rendered_op_items = [
            ('event', {'title': 'Maybe a gala', '_check_uncertain': True}),
        ]
        self.assertEqual(s._body_truth_lead_row_text(), '')


class V1FallbackDropsV2Snapshot(unittest.TestCase):
    """When v2 raises after writing its snapshots, v1 HTML ships and the
    discarded v2 paragraph must not open the plain-text part."""

    SUMMARY = "the raw writer paragraph the v1 HTML will actually show."
    DISCARDED = "Next up: Mia's Picture day. Nothing needs you before then."

    def _parsed(self):
        return _parsed(actions=[{'task': 'Sign the form', 'child': 'Mia'}],
                       summary=self.SUMMARY)

    def test_text_opens_with_the_v1_summary(self):
        s = _sender()
        s._use_v2_layout = True

        def boom(_parsed, _n):
            s._v2_narrative_html_str = f'<p>{self.DISCARDED}</p>'
            s._v2_rendered_narrative_text = self.DISCARDED
            s._v2_truth_items = [('event', {'title': "Mia's Picture day"})]
            s._v2_rendered_count_available = True
            raise RuntimeError('late v2 explosion')

        with mock.patch.object(s, '_generate_html_v2', side_effect=boom):
            html = s._generate_html(self._parsed(), 4)
        self.assertIn(self.SUMMARY, html)
        self.assertNotIn("Mia's Picture day", html)
        self.assertIsNone(s._v2_rendered_narrative_text)
        self.assertIsNone(s._v2_truth_items)
        self.assertFalse(s._v2_rendered_count_available)
        text = s._generate_text(self._parsed(), 4)
        self.assertIn(self.SUMMARY, text)
        self.assertNotIn("Mia's Picture day", text)


class SurfaceParityCountsItemsNotIndent(unittest.TestCase):
    def test_coming_up_lines_are_not_items(self):
        s = _sender()
        s._v2_truth_items = None
        parsed = _parsed(
            actions=[{'task': 'Sign the form'}],
            summary='One to-do.')
        parsed['coming_up'] = [
            {'title': 'Far picnic', 'start_time': '2026-12-01',
             'child_name': 'Family'},
        ]
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '0'}):
            text = s._generate_text(parsed, 3)
        self.assertIn('Far picnic', text)
        # Footer counts events+actions+changes+bring, not coming_up.
        self.assertEqual(s._v2_text_item_count, 1)
        self.assertIn('DailyNest found 1 thing', text)


if __name__ == '__main__':
    unittest.main()
