"""A date we cannot find is not a date we have disproved.

Alix, 2026-08-26: "we need to be very careful to make sure we're not
deleting a date that is buried somewhere, even if trash."

These tests are the proof of that sentence, and they are deliberately
about the Gmail call itself rather than about the outcome only. The first
cut of the guard re-read the emails the LETTER was written from and
called the absence of proof there a disproof. Three holes, one test class
each below:

  * `messages.list` hides SPAM and TRASH unless `includeSpamTrash=True`,
    and before this change NOT ONE `messages().list` call anywhere in
    DailyNest passed it. So a deleted camp email did not exist to us.
  * the letter's window is about two days; a camp announces its last day
    in June.
  * the scanner's query drops `category:social` and caps at the newest
    N messages, which is right for choosing what to PUT IN a briefing
    and wrong for asking whether a date exists at all.

`FakeGmail` is a whole mailbox, not an inbox: every message carries
labels, and it refuses to return TRASH or SPAM unless the caller asked
for them the way the real API requires. That is what lets a test prove
"we looked in the trash" instead of asserting it in a comment.
"""
import pytest

import roundup_corroboration as rc


# --------------------------------------------------------------------------
# A whole mailbox, with the real API's Trash/Spam rule enforced.
# --------------------------------------------------------------------------

class FakeMessages:
    def __init__(self, mailbox, calls, fail_list=None, fail_get=None):
        self._mailbox = mailbox
        self.calls = calls
        self._fail_list = fail_list
        self._fail_get = fail_get

    def list(self, userId=None, q=None, maxResults=None,
             includeSpamTrash=False, pageToken=None):
        self.calls.append({
            'userId': userId, 'q': q, 'maxResults': maxResults,
            'includeSpamTrash': includeSpamTrash,
        })
        fail = self._fail_list
        mailbox = self._mailbox

        def _run():
            if fail is not None:
                raise fail
            hits = []
            for mid, em in mailbox.items():
                labels = {str(x).upper() for x in (em.get('labels') or [])}
                if (labels & {'TRASH', 'SPAM'}) and not includeSpamTrash:
                    # The real API's default. This is the hole.
                    continue
                blob = ' '.join(str(em.get(k) or '') for k in
                                ('sender', 'subject', 'body')).lower()
                if _match(q, blob):
                    hits.append({'id': mid})
            return {'messages': hits[:(maxResults or 100)]}

        return _Executable(_run)

    def get(self, userId=None, id=None, format=None, metadataHeaders=None):
        fail = self._fail_get
        mailbox = self._mailbox

        def _run():
            if fail is not None:
                raise fail
            return mailbox.get(id) or {}

        return _Executable(_run)


class _Executable:
    def __init__(self, run):
        self._run = run

    def execute(self):
        return self._run()


def _match(q, blob):
    """Enough of Gmail's query language for these tests: the OR group,
    and `in:anywhere` (which the parameter already handled)."""
    body = (q or '').replace('in:anywhere', '').strip()
    body = body.strip('()')
    terms = [t.strip().lower() for t in body.split(' OR ') if t.strip()]
    return any(t in blob for t in terms)


class FakeGmail:
    """A Gmail client over a dict of {gmail_id: email}. `labels` on an
    email is what decides whether the default listing can see it."""

    def __init__(self, mailbox=None, fail_list=None, fail_get=None):
        self._mailbox = dict(mailbox or {})
        self.calls = []
        self._messages = FakeMessages(self._mailbox, self.calls,
                                      fail_list, fail_get)
        self.service = self

    # service.users().messages()
    def users(self):
        return self

    def messages(self):
        return self._messages

    def _get_email_details(self, mid):
        # Routed through messages().get() on purpose, so a test that
        # wires a hydration failure actually exercises one.
        em = self._messages.get(userId='me', id=mid,
                               format='full').execute()
        if not em:
            return None
        out = dict(em)
        out.setdefault('gmail_id', mid)
        return out


TRASHED_CAMP_EMAIL = {
    'sender': 'info@ramapocountydaycamp.com',
    'subject': 'Summer 2026 wrap-up',
    'body': 'Our last day of camp is Friday, August 21. Buses run as '
            'usual. See you next summer!',
    'labels': ['TRASH'],
}


# -------------------------------------------------- it asks for the trash

def test_the_search_asks_gmail_for_trash_and_spam():
    """The one parameter this whole change is about. If this assertion
    ever goes away, "no proof found" silently means "we did not look.\""""
    g = FakeGmail()
    rc.search_everywhere(g, 'in:anywhere (ramapo)')
    assert g.calls, 'it must actually call Gmail'
    assert g.calls[-1]['includeSpamTrash'] is True


def test_the_query_also_carries_the_anywhere_operator():
    """Belt and braces: the parameter and the operator are two different
    mechanisms for the same thing, both cheap."""
    assert rc.build_search_query('Ramapo Country Day Camp: last day') \
        .startswith('in:anywhere (')


def test_a_date_only_in_the_trash_is_found():
    g = FakeGmail({'trash-1': TRASHED_CAMP_EMAIL})
    ok, how = rc.find_support('2026-08-21',
                              'Ramapo Country Day Camp: last day', gmail=g)
    assert ok is True
    assert how == 'anywhere:trash-1'


def test_the_same_mail_is_invisible_without_the_flag():
    """Proves FakeGmail is enforcing the real default, so the test above
    is testing something. Ask with the flag off and the trashed camp
    email cannot be seen."""
    g = FakeGmail({'trash-1': TRASHED_CAMP_EMAIL})
    resp = g.service.users().messages().list(
        userId='me', q='in:anywhere (ramapo)', includeSpamTrash=False,
    ).execute()
    assert resp['messages'] == []


def test_a_date_only_in_spam_is_found():
    g = FakeGmail({'spam-1': dict(TRASHED_CAMP_EMAIL, labels=['SPAM'])})
    ok, _ = rc.find_support('2026-08-21',
                            'Ramapo Country Day Camp: last day', gmail=g)
    assert ok is True


def test_archived_mail_was_never_the_hole():
    """Archive just means no INBOX label; a `q=` search already covers
    it. Pinned so nobody "fixes" it with a label list that then EXCLUDES
    everything not enumerated."""
    g = FakeGmail({'arch-1': dict(TRASHED_CAMP_EMAIL, labels=[])})
    ok, _ = rc.find_support('2026-08-21',
                            'Ramapo Country Day Camp: last day', gmail=g)
    assert ok is True


# ------------------------------------------- it does not inherit a window

def test_the_search_has_no_date_bound_at_all():
    """A camp email from June legitimately supports a September date, so
    the query must not carry after:/before:/newer_than:. Searching by
    CONTENT is not a guess about how far back the proof might be; any
    window, however generous, is."""
    q = rc.build_search_query('Ramapo Country Day Camp: last day')
    for op in ('after:', 'before:', 'newer_than:', 'older_than:'):
        assert op not in q


def test_the_search_carries_none_of_the_scanners_filters():
    q = rc.build_search_query('Ramapo Country Day Camp: last day')
    assert 'category:social' not in q
    assert '-category' not in q


def test_a_june_email_supports_a_september_date():
    g = FakeGmail({'june-1': {
        'sender': 'info@ramapocountydaycamp.com',
        'subject': 'Summer 2026 calendar',
        'date': 'Mon, 2 Jun 2026 09:00:00 -0400',
        'body': 'Camp runs June 29 through September 4, 2026.',
        'labels': ['INBOX'],
    }})
    ok, how = rc.find_support('2026-09-04',
                              'Ramapo Country Day Camp: last day', gmail=g)
    assert ok is True and how == 'anywhere:june-1'


# ------------------------------------------------------------- fail SAFE

@pytest.mark.parametrize('boom', [
    RuntimeError('token has been expired or revoked'),
    TimeoutError('deadline exceeded'),
    OSError('connection reset'),
    Exception('HttpError 429 rateLimitExceeded'),
])
def test_a_search_that_cannot_run_keeps_the_date(boom):
    """Every way a Gmail search can fail, in one place. An unverifiable
    date is not a disproven date."""
    g = FakeGmail({'x': TRASHED_CAMP_EMAIL}, fail_list=boom)
    ok, how = rc.find_support('2026-09-04',
                              'Ramapo Country Day Camp: last day', gmail=g)
    assert ok is True, 'a failed search must never authorise a strip'
    assert how.startswith('search_error:list:')


def test_a_hydration_that_fails_keeps_the_date():
    """The list succeeded, so we know candidates exist; failing to read
    them is the worst possible moment to conclude absence."""
    g = FakeGmail({'trash-1': TRASHED_CAMP_EMAIL},
                  fail_get=RuntimeError('backend error'))
    ok, how = rc.find_support('2026-09-04',
                              'Ramapo Country Day Camp: last day', gmail=g)
    assert ok is True
    assert how.startswith('search_error:get:')


def test_no_gmail_at_all_keeps_the_date():
    ok, how = rc.find_support('2026-09-04', 'Ramapo Country Day Camp',
                              gmail=None)
    assert ok is True and how.startswith('search_error:')


def test_a_client_with_no_service_keeps_the_date():
    class _Dead:
        service = None
    ok, how = rc.find_support('2026-09-04', 'Ramapo Country Day Camp',
                              gmail=_Dead())
    assert ok is True and how.startswith('search_error:')


def test_open_gmail_returns_none_rather_than_raising():
    """A stale/absent token must not blow up the briefing, and None is
    read by every caller as "could not search" -> keep."""
    assert rc.open_gmail('no-such-user-id') is None


def test_running_out_of_budget_keeps_the_date():
    g = FakeGmail({'trash-1': TRASHED_CAMP_EMAIL})
    ok, how = rc.find_support(
        '2026-09-04', 'Ramapo Country Day Camp: last day', gmail=g,
        budget=rc.Budget(hydrations=0, rows=5))
    assert ok is True and how == 'budget'


def test_no_searchable_words_keeps_the_date():
    """A title made entirely of calendar furniture gives us nothing to
    search on, which is our problem, not a reason to strip."""
    ok, how = rc.find_support('2026-09-04', 'Last day of camp',
                              gmail=FakeGmail())
    assert ok is True and how == 'no_query'


def test_only_a_completed_empty_search_permits_a_strip():
    """The single path to False in the whole module."""
    ok, how = rc.find_support('2026-09-04',
                              'Ramapo Country Day Camp: last day',
                              gmail=FakeGmail({}))
    assert ok is False
    assert how.startswith('searched_none')


# -------------------------------------------- generous toward keeping

@pytest.mark.parametrize('text', [
    'Last day is September 4',
    'Last day is Sep 4',
    'Last day is Sep. 4th',
    'Last day is 9/4',
    'Last day is 9/4/2026',
    'Last day is 9-4-26',
    'Last day is 2026-09-04',
    'Last day is 4 September',
    'Last day is Friday the 4th',
    'Last day is Friday, September 4th, 2026',
])
def test_every_way_a_parent_writes_a_date_counts(text):
    assert rc.text_states_date_near('2026-09-04', text) is True


def test_a_near_miss_keeps_rather_than_strips():
    """Founder instruction: a near-match KEEPS. A real email saying Sep 1
    against a row saying Sep 4 is our parse being loose, not a
    fabricated event."""
    assert rc.text_states_date_near('2026-09-04',
                                    'Last day is September 1') is True


def test_a_date_far_away_is_not_support():
    assert rc.text_states_date_near('2026-09-04',
                                    'Last day is June 21') is False


def test_the_formal_name_matches_what_the_parent_typed():
    assert rc.text_names_row('Welcome to Camp Ramapo!',
                             'Ramapo Country Day Camp: last day') is True


def test_an_inflected_word_still_matches():
    assert rc.text_names_row('gymnastic showcase',
                             'NYC Elite Gymnastics: session ends') is True


def test_an_acronym_in_the_mail_matches_the_spelled_out_row():
    assert rc.text_names_row(
        'ECFS building access',
        'Ethical Culture Fieldston School photo ID') is True


def test_an_acronym_in_the_row_matches_the_spelled_out_mail():
    """The direction that actually happens: the parent types the short
    name, the school writes its long one."""
    assert rc.text_names_row(
        'Ethical Culture Fieldston School building access',
        'ECFS parent photo ID') is True


def test_one_distinctive_word_is_enough():
    assert rc.text_names_row('news from Ramapo', 'Ramapo pickup') is True


def test_calendar_furniture_alone_is_not_a_match():
    """Otherwise every email that says "camp" or "practice" vouches for
    every row, and the escape hatch becomes a rubber stamp."""
    assert rc.text_names_row('summer camp practice reminder',
                             'Ramapo Country Day Camp: last day') is False


def test_support_needs_the_thing_AND_the_day():
    """An email naming the camp but silent on the date does not vouch for
    the date. (This row still keeps in production — a named row is not
    even eligible — but the comparator must stay honest.)"""
    g = FakeGmail({'m1': {
        'sender': 'info@ramapo.com', 'subject': 'Ramapo newsletter',
        'body': 'Ramapo Country Day Camp photo gallery is up.',
        'labels': ['INBOX'],
    }})
    ok, _ = rc.find_support('2026-09-04',
                            'Ramapo Country Day Camp: last day', gmail=g)
    assert ok is False


# --------------------------------------------------------- cheap first

def test_mail_already_in_hand_costs_no_api_call():
    g = FakeGmail({})
    ok, how = rc.find_support(
        '2026-09-04', 'Ramapo Country Day Camp: last day',
        in_hand=[{'gmail_id': 'w1',
                  'body': 'Ramapo last day September 4'}], gmail=g)
    assert ok is True and how == 'in_hand:w1'
    assert g.calls == [], 'the free pass must run before the paid one'


def test_the_roundup_itself_cannot_be_the_witness():
    """A derivative source is not allowed to be its own second witness,
    in hand or in the search results."""
    roundup = {'gmail_id': 'ru-1',
               'body': 'Ramapo Country Day Camp last day September 4'}
    g = FakeGmail({'ru-1': dict(roundup, labels=['INBOX'])})
    ok, _ = rc.find_support(
        '2026-09-04', 'Ramapo Country Day Camp: last day',
        in_hand=[roundup], skip_ids={'ru-1'}, gmail=g)
    assert ok is False
