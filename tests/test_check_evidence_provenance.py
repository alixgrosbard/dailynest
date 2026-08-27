"""The verification step must not certify evidence it cannot trust.

Cursor's second review (2026-08-27) proved two blocker classes:

A1 — source_email_num is NOT a global index on every path (the chunked
May-1 first letter and the school lookback number within their own
slice, and nothing renumbers on merge), so index-only resolution handed
a real school row an unrelated adults-only email as its evidence — and
_quote_hay then blessed a quote copied from that wrong email. Fix:
_source_email_for resolves by index HINT plus subject PROOF, and the
quote haystack is EXACTLY what the checker was shown (the payload row),
never the raw email.

A2 — a machine round-up is not proof. The excerpt is never attached
from a round-up body (one shared predicate: roundup_source.is_roundup,
imported by name — measurement-parity rule), independent of
ROUNDUP_NOT_A_SOURCE.

Plus: trim_body hygiene on the excerpt (a quoted reply tail the writer
was never shown must not become the checker's evidence), the quote
floor admitting decisive short proofs (Pre-K / Grade 5 / Sep 11 /
Monday), the subject pickers actually pinned against demoted rows, and
the quality ledger booking an applied demote as applied.
"""
import json
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

import pytest
import pytz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import quality_os
import roundup_source
from digest_sender import DigestSender


KIDS = [{'name': 'Cody', 'grade': '2', 'school': 'PS 87'}]

SCHOOL_EMAIL = {
    'sender': 'office@ps87.org',
    'subject': 'First day of 2nd grade — welcome back',
    'body': 'First day of 2nd grade is September 8. Doors open 8:15.',
}
ADULT_EMAIL = {
    'sender': 'events@ps87pta.org',
    'subject': 'Parents Wine Auction — adults only',
    'body': 'Parents Wine Auction Friday. ADULTS ONLY, no children.',
}


class _Verdict:
    def __init__(self, verdict_json='{"flag": []}'):
        self.prompts = []
        self.messages = self
        self._json = verdict_json

    def create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        block = MagicMock()
        block.type = 'text'
        block.text = self._json
        resp = MagicMock()
        resp.content = [block]
        return resp


@pytest.fixture(autouse=True)
def _clear(monkeypatch):
    for var in ('CHECK_ROW_EVIDENCE', 'CHECK_QUOTE_VERIFY',
                'CHECK_UNCERTAIN_CLASS', 'CHECK_RUBRIC_ENABLED'):
        monkeypatch.delenv(var, raising=False)


def _payload(prompt):
    return json.loads(prompt[prompt.index('{"summary"'):])


def _row(subject='First day of 2nd grade — welcome back', num=1):
    return {'title': 'First day of 2nd grade', 'date': '2026-09-08',
            'time': '', 'child': 'Cody', 'description': '',
            'source_subject': subject, 'source_email_num': num}


def _check(parsed, emails, verdict='{"flag": []}'):
    client = _Verdict(verdict)
    flags = oneshot_digest.run_check(
        parsed, KIDS, '2026-08-27', client, 'claude-sonnet-4-6',
        user_id='u1', force_rubric=True, emails=emails)
    return flags, client.prompts[0]


# ---- A1: the wrong email can no longer become a row's evidence ----

def test_misaligned_index_never_hands_over_the_wrong_body(monkeypatch):
    """A chunked gather: the row's local num=1 points at the ADULT email
    in the merged list, but its own subject names the school email."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    merged = [ADULT_EMAIL, SCHOOL_EMAIL]  # school row minted in chunk 2
    parsed = {'summary': '', 'events': [_row(num=1)], 'action_items': []}
    _flags, prompt = _check(parsed, merged)
    excerpt = _payload(prompt)['events'][0].get('source_excerpt', '')
    assert 'Wine Auction' not in excerpt
    assert 'ADULTS ONLY' not in excerpt
    # And the subject proof RECOVERS the right email instead of just
    # abstaining — the unique-subject fallback.
    assert 'September 8' in excerpt


def test_no_proof_no_excerpt(monkeypatch):
    """Index wrong AND the row's subject matches nothing in the window
    (a lookback row after emails.extend): nothing is attached."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    parsed = {'summary': '', 'events': [
        _row(subject='A subject that matches no window email', num=1)],
        'action_items': []}
    _flags, prompt = _check(parsed, [ADULT_EMAIL, ADULT_EMAIL])
    assert 'source_excerpt' not in _payload(prompt)['events'][0]


def test_wrong_email_quote_no_longer_verifies(monkeypatch):
    """The reproduced blocker: a quote copied from the unrelated
    adults-only email used to verify (hay included the wrong email) and
    the acting hide EXECUTED. Now the hay is what the checker was
    shown, so it downgrades and the row is untouched."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    merged = [ADULT_EMAIL, SCHOOL_EMAIL]
    parsed = {'summary': '', 'events': [_row(num=1)], 'action_items': []}
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'First day of 2nd grade',
        'cls': 'adult', 'reason': 'adults only',
        'quote': 'ADULTS ONLY, no children'}]})
    flags, _p = _check(parsed, merged, verdict)
    assert flags[0]['action'] == 'report'
    assert flags[0]['quote_unverified'] == 'unfound'
    oneshot_digest.apply_check_actions(parsed, flags)
    assert '_check_hidden' not in parsed['events'][0]


def test_hay_is_exactly_what_the_checker_was_shown(monkeypatch):
    """A quote from the raw body BEYOND the shown excerpt must not
    verify: the verification universe equals the payload."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    long_email = dict(SCHOOL_EMAIL)
    long_email['body'] = (
        'First day of 2nd grade details follow. ' + 'filler words ' * 60
        + 'HIDDEN TAIL SENTENCE the checker never saw.')
    parsed = {'summary': '', 'events': [_row(num=1)], 'action_items': []}
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'First day of 2nd grade',
        'cls': 'stale', 'reason': 'x',
        'quote': 'HIDDEN TAIL SENTENCE the checker never saw'}]})
    flags, prompt = _check(parsed, [long_email], verdict)
    assert 'HIDDEN TAIL' not in prompt
    assert flags[0]['action'] == 'report'


# ---- A2: a round-up is not proof ----

def test_roundup_predicate_import_identity():
    """One definition of 'is this a round-up' — imported by name, never
    re-implemented (measurement-parity rule)."""
    assert oneshot_digest._roundup_predicate is roundup_source.is_roundup


def test_roundup_body_never_becomes_excerpt(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setattr(
        oneshot_digest, '_roundup_predicate',
        lambda em, self_email='': 'day ahead' in
        str(em.get('subject', '')).lower())
    roundup = {'sender': 'assistant@otherapp.com',
               'subject': 'Your Day Ahead — 5 things',
               'body': 'Ramapo Country Day Camp: last day September 4.'}
    parsed = {'summary': '', 'events': [
        _row(subject='Your Day Ahead — 5 things', num=1)],
        'action_items': []}
    _flags, prompt = _check(parsed, [roundup])
    assert 'source_excerpt' not in _payload(prompt)['events'][0]
    assert 'Ramapo' not in prompt


def test_roundup_only_quote_downgrades_real_source_quote_acts(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    monkeypatch.setattr(
        oneshot_digest, '_roundup_predicate',
        lambda em, self_email='': 'day ahead' in
        str(em.get('subject', '')).lower())
    roundup = {'sender': 'assistant@otherapp.com',
               'subject': 'Your Day Ahead — 5 things',
               'body': 'Wine Auction is adults only, leave the kids home.'}
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Wine Auction',
        'cls': 'adult', 'reason': 'adults only',
        'quote': 'adults only, leave the kids home'}]})
    # Quote's only home is the round-up body → downgrade.
    parsed = {'summary': '', 'events': [
        {'title': 'Wine Auction', 'date': '2026-08-29', 'child': '',
         'description': '', 'source_subject': 'Your Day Ahead — 5 things',
         'source_email_num': 1}], 'action_items': []}
    flags, _p = _check(parsed, [roundup], verdict)
    assert flags[0]['action'] == 'report'
    # Same finding, quote at home in a REAL sender email → acts.
    verdict2 = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Wine Auction',
        'cls': 'adult', 'reason': 'adults only',
        'quote': 'ADULTS ONLY, no children'}]})
    parsed2 = {'summary': '', 'events': [
        {'title': 'Wine Auction', 'date': '2026-08-29', 'child': '',
         'description': '',
         'source_subject': 'Parents Wine Auction — adults only',
         'source_email_num': 1}], 'action_items': []}
    flags2, _p2 = _check(parsed2, [ADULT_EMAIL], verdict2)
    assert flags2[0]['action'] == 'hide'


# ---- trim_body hygiene on the excerpt ----

def test_quoted_reply_tail_never_becomes_evidence(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setenv('CHECK_QUOTE_VERIFY', '1')
    email = {'sender': 'room2@ps87.org', 'subject': 'Snack sign-up',
             'body': ('Please sign up for snack this week.\n\n'
                      'On Aug 20 someone wrote:\n'
                      '> ADULTS ONLY this year. Please do not bring '
                      'children\n> to the evening session.')}
    parsed = {'summary': '', 'events': [
        {'title': 'Snack sign-up', 'date': '2026-08-29', 'child': 'Cody',
         'description': '', 'source_subject': 'Snack sign-up',
         'source_email_num': 1}], 'action_items': []}
    verdict = json.dumps({'flag': [{
        'kind': 'event', 'idx': 0, 'title': 'Snack sign-up',
        'cls': 'adult', 'reason': 'adults only',
        'quote': 'ADULTS ONLY this year'}]})
    flags, prompt = _check(parsed, [email], verdict)
    assert 'ADULTS ONLY' not in prompt
    assert flags[0]['action'] == 'report'


def test_base64_blob_never_becomes_excerpt(monkeypatch):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    email = {'sender': 'room2@ps87.org', 'subject': 'Snack sign-up',
             'body': 'QUJDREVG' * 60 + ' Please sign up for snack.'}
    parsed = {'summary': '', 'events': [
        {'title': 'Snack sign-up', 'date': '2026-08-29', 'child': 'Cody',
         'description': '', 'source_subject': 'Snack sign-up',
         'source_email_num': 1}], 'action_items': []}
    _flags, prompt = _check(parsed, [email])
    excerpt = _payload(prompt)['events'][0].get('source_excerpt', '')
    assert 'QUJDREVG' not in excerpt
    assert 'snack' in excerpt.lower()


# ---- the decisive short quotes verify; junk still does not ----

@pytest.mark.parametrize('quote,hay', [
    ('Pre-K', 'Dear Pre-K and Kindergarten Families'),
    ('Grade 5', 'Grade 5 Celebration on Friday'),
    ('Sep 11', 'Picture day is Sep 11 this year'),
    ('Monday', 'Class meets Monday afternoons'),
])
def test_canonical_short_quotes_verify(quote, hay):
    assert oneshot_digest._quote_verified(quote, [hay])


def test_junk_two_char_quote_still_rejected():
    assert not oneshot_digest._quote_verified('ok', ['ok fine whatever'])
    assert not oneshot_digest._quote_verified('', ['anything'])


# ---- the pickers themselves are pinned (not just the predicate) ----

def _bare_sender():
    s = DigestSender.__new__(DigestSender)
    s.db = None
    s.user_id = None
    return s


def _now():
    return datetime.now(pytz.timezone('America/New_York'))


def _today_str():
    return _now().strftime('%Y-%m-%d')


def _tomorrow_str():
    from datetime import timedelta
    return (_now() + timedelta(days=1)).strftime('%Y-%m-%d')


def _demoted_event():
    # Tomorrow-dated on purpose: a today event with the local clock past
    # it hits the has-passed pruning and makes the assertion time-of-day
    # fragile (the class already xfailed in test_hide_authority).
    return {'event_id': 'ev-d', 'title': 'Mystery Gala Evening',
            'child': 'Family', 'date': _tomorrow_str(),
            '_check_uncertain': 'cannot place'}


def _clean_event():
    return {'event_id': 'ev-c', 'title': 'Field Day',
            'child': 'Family', 'date': _tomorrow_str()}


def _picker_sender(rendered=None, buckets=None):
    s = _bare_sender()
    s._v2_local_now_cache = _now()
    s._cached_user_email = 'x@y.com'
    if rendered is not None:
        s._v2_rendered_op_items = rendered
        s._v2_rendered_count_available = True
        s._v2_rendered_op_row_count = len(rendered)
    if buckets is not None:
        s._v2_last_buckets = buckets
    return s


def test_voice_candidates_skip_demoted_rendered_path():
    s = _picker_sender(rendered=[('event', _demoted_event()),
                                 ('event', _clean_event())])
    texts = [c.get('text') for c in s._v2_subject_voice_candidates({})]
    assert 'Field Day' in texts          # proves the function ran
    assert 'Mystery Gala Evening' not in texts


def test_voice_candidates_skip_demoted_bucket_fallback():
    s = _picker_sender(buckets=([], [], [_demoted_event(),
                                         _clean_event()], []))
    texts = [c.get('text') for c in s._v2_subject_voice_candidates({})]
    assert 'Field Day' in texts
    assert 'Mystery Gala Evening' not in texts


def test_subject_lead_skips_demoted_rendered_path():
    s = _picker_sender(rendered=[('event', _demoted_event()),
                                 ('event', _clean_event())],
                       buckets=([], [], [], []))
    subj = s._v2_subject_lead({})
    assert 'Mystery Gala' not in subj
    assert 'Field Day' in subj


def test_subject_lead_skips_demoted_bucket_fallback():
    s = _picker_sender(buckets=([], [], [_demoted_event(),
                                         _clean_event()], []))
    subj = s._v2_subject_lead({})
    assert 'Mystery Gala' not in subj
    assert 'Field Day' in subj


# ---- the quality ledger tells the truth about demote ----

def _capture_db():
    db = MagicMock()
    db.log_quality_event = MagicMock(return_value=True)
    return db


def test_applied_demote_books_as_applied():
    db = _capture_db()
    quality_os.record_check_flags(db, 'u1', 'x@y.com', [
        {'cls': 'uncertain', 'action': 'demote', '_resolved': True,
         'title': 'Mystery Gala Evening'}])
    detail = json.loads(db.log_quality_event.call_args.kwargs['detail'])
    assert detail['outcome'] == 'applied'
    assert detail['action'] == 'demote'


def test_quote_downgrade_reason_rides_the_ledger():
    db = _capture_db()
    quality_os.record_check_flags(db, 'u1', 'x@y.com', [
        {'cls': 'adult', 'action': 'report', 'title': 'x',
         'quote_unverified': 'missing'}])
    detail = json.loads(db.log_quality_event.call_args.kwargs['detail'])
    assert detail['quote_unverified'] == 'missing'
    assert detail['outcome'] == 'report_only'


# ---- the honesty check must still SEE demoted to-dos ----
# `actions` in _v2_subject_lead feeds only the "Your day's clear"
# honesty check (Allison 2026-08-25) and is never named in the subject,
# so filtering demoted rows there could only make the subject lie about
# a to-do the parent can see under Today. Both directions pinned: the
# clear-day claim is suppressed, and the demoted row is still not named.

def _demoted_today_action():
    return {'task': 'Pay the disputed fee', 'deadline': _today_str(),
            '_check_uncertain': 'cannot place'}


def test_demoted_today_todo_still_blocks_clear_day_rendered_path():
    s = _picker_sender(rendered=[('action', _demoted_today_action())],
                       buckets=([], [], [], []))
    subj = s._v2_subject_lead({})
    assert 'clear' not in subj.lower()
    assert 'disputed fee' not in subj.lower()


def test_demoted_today_todo_still_blocks_clear_day_bucket_path():
    s = _picker_sender(buckets=([], [_demoted_today_action()], [], []))
    subj = s._v2_subject_lead({})
    assert 'clear' not in subj.lower()
    assert 'disputed fee' not in subj.lower()


# ---- the count that decides whether the A/B proved anything ----
# The 2026-08-27 shadow run could not answer "did the checker actually
# see the sender's words", because the only [check-evidence] line fired
# on the 40-row cap — and no cap line reads identically to no excerpts
# at all. A quiet A/B with zero excerpts proves nothing; a quiet A/B
# with excerpts landed proves the switch is safe. Those must never look
# the same in the logs.

def test_excerpt_count_is_logged_on_every_run(monkeypatch, capsys):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    parsed = {'summary': '', 'events': [_row(num=1)], 'action_items': []}
    _check(parsed, [SCHOOL_EMAIL])
    line = capsys.readouterr().out
    assert '[check-evidence]' in line
    assert 'excerpts=1' in line
    assert 'rows=1' in line


def test_zero_excerpts_is_visible_not_silent(monkeypatch, capsys):
    """The false-pass case: evidence on, but nothing resolved. This must
    read differently from a healthy run."""
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    parsed = {'summary': '', 'events': [
        _row(subject='A subject matching nothing in the window', num=1)],
        'action_items': []}
    _check(parsed, [ADULT_EMAIL])
    out = capsys.readouterr().out
    assert 'excerpts=0' in out
    assert 'no_source=1' in out


def test_roundup_skips_are_counted_separately(monkeypatch, capsys):
    monkeypatch.setenv('CHECK_ROW_EVIDENCE', '1')
    monkeypatch.setattr(
        oneshot_digest, '_roundup_predicate',
        lambda em, self_email='': True)
    parsed = {'summary': '', 'events': [_row(num=1)], 'action_items': []}
    _check(parsed, [SCHOOL_EMAIL])
    out = capsys.readouterr().out
    assert 'roundup=1' in out
    assert 'excerpts=0' in out
