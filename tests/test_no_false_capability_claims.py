"""Guards against copy that promises something the code does not do.

July 2026: the SMS "it answers your questions" claim shipped on the dashboard
AND on the paid landing page while sms_inbound.REPLY_QUESTION actually replied
"I can't answer questions quite yet." Two separate tests were pinning the false
strings in place, so the suite was green the whole time.

This file asserts the ABSENCE of claims, so it fails when one comes back.
"""
import glob
import os
import re
import unittest

TEMPLATES = 'templates'


def _customer_facing_html():
    out = {}
    for path in glob.glob(os.path.join(TEMPLATES, '**', '*.html'), recursive=True):
        if os.sep + 'admin' in path or os.path.basename(path).startswith('admin'):
            continue
        with open(path, encoding='utf-8') as f:
            out[path] = f.read()
    return out


class TestNoSmsQuestionAnsweringClaim(unittest.TestCase):
    """SMS cannot answer questions yet. Nothing may say it can."""

    FORBIDDEN = [
        'answers from your family',
        'answers what you ask',
        'soccer practice this weekend',
        'ask it anything',
        'ask a question',
    ]

    def test_reply_is_still_a_refusal(self):
        """If this fails the capability shipped; update the copy AND this test."""
        import sms_inbound
        self.assertIn("can't answer questions", sms_inbound.REPLY_QUESTION.lower())

    def test_no_template_claims_question_answering(self):
        offenders = []
        for path, html in _customer_facing_html().items():
            low = html.lower()
            for phrase in self.FORBIDDEN:
                if phrase in low:
                    offenders.append(f'{path}: "{phrase}"')
        self.assertEqual(offenders, [], 'SMS question-answering claimed in: ' + '; '.join(offenders))

    def test_no_drip_or_email_claims_question_answering(self):
        offenders = []
        for mod in ('drip_emails.py', 'email_service.py', 'digest_sender.py'):
            with open(mod, encoding='utf-8') as f:
                low = f.read().lower()
            for phrase in self.FORBIDDEN:
                if phrase in low:
                    offenders.append(f'{mod}: "{phrase}"')
        self.assertEqual(offenders, [], 'SMS question-answering claimed in: ' + '; '.join(offenders))


class TestNoDeadControlInstructions(unittest.TestCase):
    """The live digest row renders + Calendar / Hide / See email. Nothing else.

    Copy must not instruct a customer to tap a control that renders nowhere.
    """

    def test_no_instruction_to_tap_the_assignment_picker(self):
        offenders = []
        pattern = re.compile(r'tap\s+["“\']?who\'?s got it', re.IGNORECASE)
        for path, html in _customer_facing_html().items():
            if pattern.search(html):
                offenders.append(path)
        self.assertEqual(offenders, [],
                         '"Tap Who\'s got it?" instructions in: ' + '; '.join(offenders))

    def test_live_row_controls_are_what_we_think(self):
        """Pins the actual rendered controls so drip copy can be trusted."""
        src = open('digest_sender.py', encoding='utf-8').read().split('\n')
        start = next(i for i, l in enumerate(src) if 'def _v2_render_action_row' in l)
        gate = next(i for i in range(start, start + 700)
                    if '_is_new_variant()' in src[i] and src[i].strip().startswith('if'))
        end = next(i for i in range(gate, gate + 400) if re.match(r'\s{12}return ', src[i]))
        seg = '\n'.join(src[gate:end + 1])
        self.assertIn('Calendar', seg)
        self.assertIn('Hide', seg)
        self.assertIn('See email', seg)
        # If either of these starts rendering, the drip copy can teach it again.
        self.assertNotIn("Who's got it", seg)


class TestSmsExamplesActuallyFire(unittest.TestCase):
    """A promised text that no qualifier matches is a promise we silently break."""

    def test_texting_signup_examples_map_to_real_triggers(self):
        html = open(os.path.join(TEMPLATES, 'texting_signup.html'), encoding='utf-8').read()
        import sms_moments
        # "Picture day" matched no qualifier and produced silence.
        self.assertNotIn('Picture day', html)
        m = re.search(r'we\'ll text you at 8pm the night before\.\s*(.+?)\.', html, re.S)
        self.assertIsNotNone(m, 'night-before example sentence not found')
        first = m.group(1).split(',')[0].strip()
        self.assertTrue(sms_moments._GEAR_PATTERNS.search(first),
                        f'"{first}" is advertised but matches no gear qualifier')


if __name__ == '__main__':
    unittest.main()
