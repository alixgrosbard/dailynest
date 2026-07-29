"""Guard: the sign-in page must not claim a permission auth.py never requests.

2026-07-29: login.html told every visitor we would ask for Google Calendar
access. auth.py SCOPES has only gmail.readonly + userinfo.email +
userinfo.profile. Overstating the ask on the last page before the OAuth
consent screen is the most expensive place in the funnel to be wrong.
"""
import os, re, unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')


class TestLoginPageMatchesRealScopes(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, 'templates', 'login.html'), encoding='utf-8') as fh:
            raw = fh.read()
        # Strip Jinja comments so the guard reads what a VISITOR sees, not the
        # note explaining why the claim was removed.
        self.html = re.sub(r'\{#.*?#\}', '', raw, flags=re.S)
        import auth
        self.scopes = auth.SCOPES

    def test_calendar_is_not_promised_unless_it_is_requested(self):
        asks_calendar = any('calendar' in s.lower() for s in self.scopes)
        mentions = re.search(r'[Gg]oogle [Cc]alendar', self.html)
        if not asks_calendar:
            self.assertIsNone(
                mentions,
                'login.html mentions Google Calendar but auth.py SCOPES does '
                'not request it: %r' % (self.scopes,))

    def test_gmail_readonly_is_still_the_only_mail_scope(self):
        mail = [s for s in self.scopes if 'gmail' in s.lower()]
        self.assertEqual(mail, ['https://www.googleapis.com/auth/gmail.readonly'],
                         'mail scope changed; login.html copy must change with it')
