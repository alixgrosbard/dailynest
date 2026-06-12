"""Fleet extraction trial (account_diagnostics.EXTRACT_TRIAL_QUEUE).

The founder ruled the legal-boilerplate keyword filter "a patch — we need
better logic upstream"; the upstream logic is radar_extract (judgment-based
reading). The trial re-runs the new reader over REAL mail for the trial
accounts, server-side, zero customer impact, and emails the founder ONE
graded old-vs-new report ("Extraction trial: N accounts").

Contract under test:
  * Queue: one entry with email=None means ALL of EXTRACT_TRIAL_ACCOUNTS,
    exactly-once via the 'diag:' durable claim, sequential accounts.
  * Per-account fail-open isolation: one account crashing never starves the
    others; the failed account appears in the report with its error.
  * Grading math (fake llm, fake gmail): things vs old rows for the SAME
    emails, boilerplate target-0 score (legal / festival / calendar graders),
    receipts %, demoted_dateless, org %, kids-attribution % vs roster, and
    the 3 worst old-parser piles with what the new reader produced.
  * Report content: VERDICT topline + per-account blocks + worst-pile
    comparison.
  * READ-ONLY: no rows added/changed in pending_events / action_items /
    processed_emails / digest_history; the customer is never emailed —
    the founder report is the only outbound mail.
"""

import json
import uuid

import pytest

import account_diagnostics as ad
from radar_extract_shadow import run_extract_shadow


JP = 'jpkafenbaum@gmail.com'
BECKY = 'beckykatzdavis@gmail.com'

TRIAL_ACCOUNTS = (
    'jpkafenbaum@gmail.com',
    'beckykatzdavis@gmail.com',
    'rachel.senio@gmail.com',
    'samanthasrappaport@gmail.com',
    'allisonrothbart@gmail.com',
)


# ---------------------------------------------------------------- fixtures

BODY_A = ("Dear parents, MARKER-A Julian's class party is on June 20, 2026 "
          "at the gym. Please RSVP and pack a snack. June 25 maybe.")
BODY_B = ("MARKER-B Please review the terms. Send written notice to opt out "
          "of the arbitration agreement within 30 days.")
BODY_C = "MARKER-C Nothing about the kids in here."

EMAILS = {
    'em-a': {'sender': 'Trevor Day School <news@trevorday.org>',
             'subject': 'Friday Notes: Week of June 8',
             'date': '2026-06-10', 'body': BODY_A},
    'em-b': {'sender': 'SchoolDoc <no-reply@docnetwork.org>',
             'subject': 'Profile incomplete', 'date': '2026-06-10',
             'body': BODY_B},
    'em-c': {'sender': 'PTA <pta@trevorday.org>', 'subject': 'Hello',
             'date': '2026-06-10', 'body': BODY_C},
}

_THINGS_A = {"things": [
    {"title": "Class party", "kind": "dated", "date": "2026-06-20",
     "time": "15:00", "end_date": None, "kids": ["Julian"],
     "audience": "kid", "org": "Trevor Day School", "location": "gym",
     "details": [{"text": "Pack a snack", "span": None}],
     "rsvp": None, "span": "June 20, 2026"},
    # Claimed date whose span is NOT in the body -> must be DEMOTED dateless.
    {"title": "Snack drop-off", "kind": "dated", "date": "2026-06-21",
     "time": None, "end_date": None, "kids": [], "audience": "kid",
     "org": None, "location": None, "details": [], "rsvp": None,
     "span": "June 21 at noon"},
]}
_THINGS_B = {"things": [
    {"title": "Send written notice to opt out of the arbitration agreement",
     "kind": "dateless", "date": None, "time": None, "end_date": None,
     "kids": [], "audience": "kid", "org": None, "location": None,
     "details": [], "rsvp": None, "span": None},
]}
_THINGS_C = {"things": []}


def fake_llm(prompt):
    if 'MARKER-A' in prompt:
        return json.dumps(_THINGS_A)
    if 'MARKER-B' in prompt:
        return json.dumps(_THINGS_B)
    return json.dumps(_THINGS_C)


class FakeGmail:
    def __init__(self, emails=None):
        self.emails = dict(emails if emails is not None else EMAILS)

    def _get_email_details(self, gid):
        return self.emails.get(gid)


def _seed_user(db, email=JP, name='JP', kids=('Julian', 'Sadie')):
    uid = db.create_user(email, f'g-{email}-{uuid.uuid4().hex[:6]}', name)
    for k in kids:
        db.add_child(uid, k, school='Trevor Day School')
    return uid


def _seed_trial_account(db, email=JP):
    """User + 3 processed emails + OLD parser rows: em-a is the pile
    (6 events + 2 actions = 8 rows), em-b 1 action, em-c nothing."""
    uid = _seed_user(db, email=email)
    for gid, meta in EMAILS.items():
        db.mark_email_processed(gid, meta['subject'], meta['sender'],
                                user_id=uid)
    old_titles = ('Bake sale fundraiser', 'Picture day retakes',
                  'Spring concert rehearsal', 'Field trip permission slips',
                  'Library books due back', 'Pajama spirit day')
    for i, title in enumerate(old_titles):
        db.add_pending_event(
            event_id=f'old-{uid[:6]}-{i}', user_id=uid,
            title=title, start_time=f'2026-06-20 0{i}:30',
            source_email_id='em-a',
            source_subject=EMAILS['em-a']['subject'],
            source_sender=EMAILS['em-a']['sender'])
    db.add_action_item(f'old-act-{uid[:6]}-1', 'Return the green form',
                       uid, deadline='2026-06-20', child_name='Julian',
                       source_email_id='em-a')
    # item_type must differ: Stage 1 dedup keys on (user, source email,
    # item_type), so a same-email second action needs its own type.
    db.add_action_item(f'old-act-{uid[:6]}-2', 'Sign the trip slip',
                       uid, deadline='2026-06-20', child_name='Sadie',
                       source_email_id='em-a', item_type='deadline')
    # NOTE: a legal/ToS task can no longer be seeded here — the durable
    # chokepoint (the very keyword patch this trial grades around) refuses
    # to persist it. The legal grading targets the NEW reader's things.
    db.add_action_item(f'old-act-{uid[:6]}-3',
                       "Complete Julian's SchoolDoc profile", uid,
                       child_name='Julian', source_email_id='em-b')
    return uid


def _grade(db, email=JP, scratch_dir=None, **kw):
    return ad.grade_extract_trial_account(
        db, email, fake_llm,
        gmail_client_factory=lambda uid: (FakeGmail(), None),
        scratch_dir=str(scratch_dir) if scratch_dir else 'scratch',
        today='2026-06-12', **kw)


# ---------------------------------------------------------------------------
# Shadow-gather core reuse: full rows must be capturable for grading.
# ---------------------------------------------------------------------------

class TestShadowFullRowsOut:
    def test_full_rows_out_collects_things_and_old_titles(self, temp_db,
                                                          tmp_path):
        uid = _seed_trial_account(temp_db)
        user = temp_db.get_user_by_email(JP)
        out = []
        summary = run_extract_shadow(temp_db, user, FakeGmail(), fake_llm,
                                     limit=15, scratch_dir=str(tmp_path),
                                     today='2026-06-12', full_rows_out=out)
        assert summary['emails'] == 3
        assert len(out) == 3
        by_id = {r['email_id']: r for r in out}
        assert [t['title'] for t in by_id['em-a']['new']['things']] == \
            ['Class party', 'Snack drop-off']
        assert len(by_id['em-a']['old']['events']) == 6
        assert uid  # seeded


# ---------------------------------------------------------------------------
# Grading math (fake llm + fake gmail; real radar_extract pipeline).
# ---------------------------------------------------------------------------

class TestGradingMath:
    def test_old_vs_new_counts_for_the_same_emails(self, temp_db, tmp_path):
        _seed_trial_account(temp_db)
        res = _grade(temp_db, scratch_dir=tmp_path)
        assert res['user_found'] is True
        assert res['error'] is None
        assert res['emails'] == 3
        assert res['old_rows_total'] == 9          # 6 events + 3 actions
        assert res['old_events_total'] == 6
        assert res['old_actions_total'] == 3
        assert res['new_things_total'] == 3        # 2 from A + 1 from B

    def test_receipts_and_demotion(self, temp_db, tmp_path):
        _seed_trial_account(temp_db)
        res = _grade(temp_db, scratch_dir=tmp_path)
        # 'Snack drop-off' claimed 2026-06-21 with a span not in the body ->
        # demoted dateless; 'Class party' keeps its receipted date.
        assert res['dated_things'] == 1
        assert res['dated_with_receipt'] == 1
        assert res['receipts_pct'] == 100.0
        assert res['demoted_dateless'] == 1

    def test_org_and_kids_attribution_vs_roster(self, temp_db, tmp_path):
        _seed_trial_account(temp_db)
        res = _grade(temp_db, scratch_dir=tmp_path)
        assert res['org_things'] == 1
        assert res['org_pct'] == pytest.approx(33.3, abs=0.1)
        # Only 'Class party' names a ROSTER kid (Julian).
        assert res['kids_attributed'] == 1
        assert res['kids_pct'] == pytest.approx(33.3, abs=0.1)

    def test_non_roster_kid_name_does_not_count(self, temp_db, tmp_path):
        _seed_user(temp_db, kids=('Maya',))   # roster has no Julian
        for gid, meta in EMAILS.items():
            db_uid = temp_db.get_user_by_email(JP)['id']
            temp_db.mark_email_processed(gid, meta['subject'],
                                         meta['sender'], user_id=db_uid)
        res = _grade(temp_db, scratch_dir=tmp_path)
        assert res['kids_attributed'] == 0

    def test_worst_piles_compare_old_vs_new_for_the_exact_email(
            self, temp_db, tmp_path):
        _seed_trial_account(temp_db)
        res = _grade(temp_db, scratch_dir=tmp_path)
        piles = res['worst_piles']
        assert piles, 'expected at least the em-a pile'
        top = piles[0]
        assert top['subject'] == 'Friday Notes: Week of June 8'
        assert top['old_rows'] == 8                # 6 events + 2 actions
        assert top['new_things'] == 2
        assert 'Class party' in top['new_titles']
        assert len(top['new_titles']) <= 5
        # Piles are old-row-count descending; zero-row emails never qualify.
        assert all(p['old_rows'] > 0 for p in piles)
        assert [p['old_rows'] for p in piles] == \
            sorted([p['old_rows'] for p in piles], reverse=True)
        assert len(piles) <= 3

    def test_user_not_found_is_a_graded_error_not_a_crash(self, temp_db):
        res = ad.grade_extract_trial_account(
            temp_db, 'nobody@example.com', fake_llm,
            gmail_client_factory=lambda uid: (FakeGmail(), None))
        assert res['user_found'] is False
        assert 'not found' in (res['error'] or '')

    def test_gmail_failure_is_a_graded_error_not_a_crash(self, temp_db):
        _seed_trial_account(temp_db)
        res = ad.grade_extract_trial_account(
            temp_db, JP, fake_llm,
            gmail_client_factory=lambda uid: (None, 'no OAuth credentials'))
        assert res['error'] and 'no OAuth credentials' in res['error']


# ---------------------------------------------------------------------------
# Boilerplate graders (target 0 — the upstream-judgment score).
# ---------------------------------------------------------------------------

def _row(subject='A subject', sender='x@y.org', things=()):
    return {'email_id': 'g', 'subject': subject, 'sender': sender,
            'old': {'events': [], 'actions': []},
            'new': {'things': list(things), 'meta': {}}}


def _thing(title, details=(), org=None):
    return {'title': title, 'kind': 'dateless', 'date': None,
            'kids': [], 'audience': 'kid', 'org': org,
            'details': [{'text': d, 'span': None} for d in details],
            'rsvp': None, 'span': None}


class TestBoilerplateGraders:
    def test_legal_boilerplate_thing_is_flagged(self):
        g = ad.grade_things_boilerplate([_row(things=[_thing(
            'Send written notice to opt out of the arbitration agreement')])])
        assert g['legal_boilerplate'] == 1
        assert g['flagged_things'] == 1
        assert g['flagged_titles']

    def test_festival_noise_uses_title_details_and_subject(self):
        g = ad.grade_things_boilerplate([_row(
            subject='Governors Ball line-up announced',
            things=[_thing('VIP passes pre-sale opens',
                           details=['General admission sold out'])])])
        assert g['festival_noise'] == 1
        assert g['flagged_things'] == 1

    def test_calendar_boilerplate_title_is_flagged(self):
        g = ad.grade_things_boilerplate([_row(things=[_thing(
            'Add the June 12 event to your calendar')])])
        assert g['calendar_boilerplate'] == 1

    def test_clean_kid_things_score_zero(self):
        g = ad.grade_things_boilerplate([_row(
            subject='Friday Notes',
            things=[_thing("Owen's birthday party", org='Trevor Day'),
                    _thing('Field day for campers',
                           details=['Bring a packing list'])])])
        assert g['flagged_things'] == 0
        assert g['legal_boilerplate'] == 0
        assert g['festival_noise'] == 0
        assert g['calendar_boilerplate'] == 0

    def test_end_to_end_grade_carries_the_score(self, temp_db, tmp_path):
        _seed_trial_account(temp_db)
        res = _grade(temp_db, scratch_dir=tmp_path)
        # The arbitration to-do came back as a thing -> the score catches it.
        assert res['boilerplate']['legal_boilerplate'] == 1
        assert res['boilerplate']['flagged_things'] == 1


# ---------------------------------------------------------------------------
# Founder report: topline + per-account + worst-pile comparison.
# ---------------------------------------------------------------------------

def _fake_result(email=JP, **over):
    base = {
        'email': email, 'user_found': True, 'error': None,
        'emails': 15, 'fetch_failed': 0, 'extract_errors': 0,
        'old_rows_total': 163, 'old_events_total': 140,
        'old_actions_total': 23, 'new_things_total': 41,
        'dated_things': 30, 'dated_with_receipt': 30,
        'receipts_pct': 100.0, 'demoted_dateless': 2,
        'org_things': 38, 'org_pct': 92.7,
        'kids_attributed': 25, 'kids_pct': 61.0,
        'boilerplate': {'legal_boilerplate': 0, 'festival_noise': 0,
                        'calendar_boilerplate': 0, 'flagged_things': 0,
                        'flagged_titles': []},
        'worst_piles': [
            {'subject': 'Friday Notes: Week of June 8',
             'sender': 'news@trevorday.org', 'old_rows': 17,
             'old_events': 15, 'old_actions': 2, 'new_things': 2,
             'new_titles': ['Class party', 'Spring concert']}],
        'scratch_path': 'scratch/x.json',
    }
    base.update(over)
    return base


class TestReport:
    def test_subject_and_verdict_topline(self):
        results = [_fake_result(email=e) for e in TRIAL_ACCOUNTS]
        subject, body = ad.compose_extract_trial_email(results)
        assert subject == 'Extraction trial: 5 accounts'
        first = body.splitlines()[0]
        assert first.startswith('VERDICT:')
        assert 'new reader' in first
        # Aggregate totals across the 5 identical accounts.
        assert f'{41 * 5}' in first and f'{163 * 5}' in first
        assert '0 boilerplate' in first
        assert 'receipts 100.0%' in first

    def test_per_account_block_content(self):
        subject, body = ad.compose_extract_trial_email([_fake_result()])
        assert JP in body
        assert '163' in body and '41' in body
        assert 'boilerplate' in body.lower()
        assert '92.7' in body          # org coverage
        assert '61.0' in body          # kids attribution
        assert 'demoted' in body.lower()

    def test_worst_pile_comparison_in_body(self):
        _, body = ad.compose_extract_trial_email([_fake_result()])
        assert 'Friday Notes: Week of June 8' in body
        assert '17' in body and ('-> new' in body or '→ new' in body)
        assert 'Class party' in body
        assert 'Spring concert' in body

    def test_boilerplate_nonzero_is_loud(self):
        r = _fake_result()
        r['boilerplate'] = {'legal_boilerplate': 3, 'festival_noise': 1,
                            'calendar_boilerplate': 0, 'flagged_things': 4,
                            'flagged_titles': ['Abide by all copyright '
                                               'notices, trademark rules']}
        _, body = ad.compose_extract_trial_email([r])
        assert '4' in body and 'target 0' in body
        assert 'Abide by all copyright notices' in body

    def test_failed_account_block_shows_error(self):
        ok = _fake_result()
        bad = {'email': BECKY, 'user_found': True,
               'error': 'gmail client build failed: boom'}
        _, body = ad.compose_extract_trial_email([ok, bad])
        assert BECKY in body
        assert 'FAILED' in body
        assert 'boom' in body


# ---------------------------------------------------------------------------
# Queue processor: exactly-once, fleet fan-out, per-account isolation.
# ---------------------------------------------------------------------------

class TestProcessor:
    def test_queue_entry_is_the_fleet_trial(self):
        keys = dict(ad.EXTRACT_TRIAL_QUEUE)
        assert keys.get('extract-trial-2026-06-12-a') is None
        assert ad.EXTRACT_TRIAL_ACCOUNTS == TRIAL_ACCOUNTS
        assert ad.EXTRACT_TRIAL_LIMIT == 15

    def test_sends_once_then_skips(self, temp_db, monkeypatch, tmp_path):
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-1', None),))
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_ACCOUNTS', (JP,))
        _seed_trial_account(temp_db)
        sent = []
        grader = lambda db, email: _fake_result(email=email)  # noqa: E731
        s1 = ad.process_queued_extract_trials(
            db=temp_db, send=lambda s, b: sent.append((s, b)),
            account_grader=grader, scratch_dir=str(tmp_path))
        s2 = ad.process_queued_extract_trials(
            db=temp_db, send=lambda s, b: sent.append((s, b)),
            account_grader=grader, scratch_dir=str(tmp_path))
        assert s1['sent'] == 1 and s2['sent'] == 0 and s2['skipped'] == 1
        assert len(sent) == 1
        assert sent[0][0] == 'Extraction trial: 1 accounts'

    def test_none_entry_fans_out_to_all_accounts_sequentially(
            self, temp_db, monkeypatch, tmp_path):
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-2', None),))
        seen = []

        def grader(db, email):
            seen.append(email)
            return _fake_result(email=email)

        s = ad.process_queued_extract_trials(
            db=temp_db, send=lambda *a: None, account_grader=grader,
            scratch_dir=str(tmp_path))
        assert s['sent'] == 1
        assert seen == list(ad.EXTRACT_TRIAL_ACCOUNTS)

    def test_single_email_entry_targets_just_that_account(
            self, temp_db, monkeypatch, tmp_path):
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-3', BECKY),))
        seen = []

        def grader(db, email):
            seen.append(email)
            return _fake_result(email=email)

        ad.process_queued_extract_trials(db=temp_db, send=lambda *a: None,
                                         account_grader=grader,
                                         scratch_dir=str(tmp_path))
        assert seen == [BECKY]

    def test_one_account_crashing_never_starves_the_rest(
            self, temp_db, monkeypatch, tmp_path):
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-4', None),))
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_ACCOUNTS', (JP, BECKY))

        def grader(db, email):
            if email == JP:
                raise RuntimeError('anthropic timeout')
            return _fake_result(email=email)

        sent = []
        s = ad.process_queued_extract_trials(
            db=temp_db, send=lambda subj, body: sent.append(body),
            account_grader=grader, scratch_dir=str(tmp_path))
        assert s['sent'] == 1
        body = sent[0]
        assert BECKY in body                    # the survivor is graded
        assert JP in body and 'anthropic timeout' in body   # crash reported

    def test_send_error_counted_not_raised(self, temp_db, monkeypatch,
                                           tmp_path):
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-5', None),))
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_ACCOUNTS', (JP,))

        def boom(subj, body):
            raise RuntimeError('resend down')

        s = ad.process_queued_extract_trials(
            db=temp_db, send=boom,
            account_grader=lambda db, e: _fake_result(email=e),
            scratch_dir=str(tmp_path))
        assert s['errors'] == 1 and s['sent'] == 0

    def test_trial_scratch_json_written(self, temp_db, monkeypatch, tmp_path):
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-6', None),))
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_ACCOUNTS', (JP,))
        ad.process_queued_extract_trials(
            db=temp_db, send=lambda *a: None,
            account_grader=lambda db, e: _fake_result(email=e),
            scratch_dir=str(tmp_path))
        files = list(tmp_path.glob('extract_trial_*.json'))
        assert len(files) == 1
        data = json.loads(files[0].read_text())
        assert data['results'][0]['email'] == JP


# ---------------------------------------------------------------------------
# READ-ONLY + no-customer-email guarantees through the REAL grade path.
# ---------------------------------------------------------------------------

def _table_counts(db, uid):
    out = {}
    with db._connection() as conn:
        for tbl in ('pending_events', 'action_items', 'processed_emails',
                    'digest_history'):
            out[tbl] = conn.execute(
                f'SELECT COUNT(*) FROM {tbl} WHERE user_id = ?',
                (uid,)).fetchone()[0]
    return out


class TestReadOnlyGuarantee:
    def test_no_db_writes_and_no_customer_email(self, temp_db, monkeypatch,
                                                tmp_path):
        uid = _seed_trial_account(temp_db)
        before = _table_counts(temp_db, uid)

        import email_service
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda *a, **k: (_ for _ in ()).throw(
                AssertionError('customer email sent')))

        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-ro-1', None),))
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_ACCOUNTS', (JP,))
        founder_reports = []
        s = ad.process_queued_extract_trials(
            db=temp_db,
            send=lambda subj, body: founder_reports.append((subj, body)),
            llm_call=fake_llm,
            gmail_client_factory=lambda uid_: (FakeGmail(), None),
            scratch_dir=str(tmp_path), today='2026-06-12')

        assert s['sent'] == 1
        assert len(founder_reports) == 1
        assert founder_reports[0][0] == 'Extraction trial: 1 accounts'
        assert 'Class party' in founder_reports[0][1]
        after = _table_counts(temp_db, uid)
        assert after == before, 'the trial must be read-only'

    def test_real_grade_path_report_carries_the_grades(self, temp_db,
                                                       monkeypatch, tmp_path):
        _seed_trial_account(temp_db)
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_QUEUE', (('xt-ro-2', None),))
        monkeypatch.setattr(ad, 'EXTRACT_TRIAL_ACCOUNTS', (JP,))
        sent = []
        ad.process_queued_extract_trials(
            db=temp_db, send=lambda subj, body: sent.append(body),
            llm_call=fake_llm,
            gmail_client_factory=lambda uid_: (FakeGmail(), None),
            scratch_dir=str(tmp_path), today='2026-06-12')
        body = sent[0]
        assert 'VERDICT:' in body
        # The boilerplate score caught the arbitration thing on real math.
        assert 'target 0' in body
        assert 'arbitration' in body.lower()
        # Worst pile: em-a's 8 old rows vs 2 new things.
        assert 'Friday Notes: Week of June 8' in body
