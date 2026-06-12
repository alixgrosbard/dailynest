"""Preview probe (account_diagnostics.PREVIEW_PROBE_QUEUE) + claim re-arm +
trace instrumentation — the loud diagnostic for the 2026-06-12 silent
preview failure.

Covers:
- Probe report content: claim-table state for her keys, radar item counts by
  status, observation counts by doc_ref, preview gate state.
- Failure path: run_preview error -> report says FAILED and carries the full
  traceback trail.
- Success path: the probe's run_preview(send=True) IS the preview send — no
  double-send; the report says SUCCESS with the brief subject/bytes.
- Exactly-once claims for probe keys; non-allowlisted addresses never run.
- Claim re-arm (:v2) conditional: ONLY when the v1 claim was burned without
  the extraction completing (zero doc_ref='extract' observations).
"""

import os
import sys
import uuid
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import account_diagnostics as ad
import radar_preview
from radar_preview import run_preview

from tests.fixtures_extract_rebuild import (
    contaminated_store_rows,
    make_stub_llm,
    run_emails,
)

FOUNDER = 'alixgrosbard@gmail.com'


def _today_for(user):
    from time_utils import today_iso
    return date.fromisoformat(
        today_iso(user.get('timezone') or 'America/New_York'))


@pytest.fixture
def founder_user(temp_db):
    temp_db.create_user(FOUNDER, 'g-probe', 'Alix Grosbard')
    user = temp_db.get_user_by_email(FOUNDER)
    temp_db.add_child(user['id'], 'Jack')
    temp_db.add_child(user['id'], 'Lucie')
    return user


@pytest.fixture
def no_resolver_llm(monkeypatch):
    monkeypatch.setattr(radar_preview, 'build_resolver_llm_call',
                        lambda *a, **k: None)


@pytest.fixture
def capture_send(monkeypatch):
    sent = []

    def fake_send(to, subject, html_body, text_body=None, **kwargs):
        sent.append({'to': to, 'subject': subject, 'html': html_body,
                     'text': text_body})
        return {'id': 'fake-resend-id'}

    import email_service
    monkeypatch.setattr(email_service, 'send_email', fake_send)
    return sent


def _seed_contaminated_store(db, user_id, today):
    ids = []
    for row in contaminated_store_rows(today):
        item_id = str(uuid.uuid4())
        db.add_radar_item(item_id=item_id, user_id=user_id,
                          kind=row['kind'], title=row['title'],
                          date=row.get('date'), time=row.get('time'),
                          kids=row.get('kids') or None)
        ids.append(item_id)
    return ids


def _burn_v1_claims(db, email=FOUNDER):
    db.claim_code_test_send(f'radar-reset:{email}:v1', email)
    db.claim_code_test_send(f'extract-backfill:{email}:v1', email)


class FakeGmail:
    def __init__(self, docs_by_id):
        self.docs_by_id = dict(docs_by_id)
        self.fetched = []

    def _get_email_details(self, message_id):
        self.fetched.append(message_id)
        return self.docs_by_id.get(message_id)


# ===========================================================================
# Claim re-arm conditional (radar_preview)
# ===========================================================================

class TestClaimRearm:
    def test_burned_v1_with_zero_extract_obs_rearms_v2(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        """Tonight's failure mode: v1 reset+backfill claims burned, store
        wiped, extraction never completed (zero doc_ref='extract'
        observations). The next run must re-arm under :v2 keys: reset
        re-fires AND the backfill re-fetches."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        _burn_v1_claims(temp_db)
        leftover = _seed_contaminated_store(temp_db, uid, today)

        docs = {e['id']: e for e in run_emails(today)}
        for gid, doc in docs.items():
            temp_db.mark_email_processed(gid, doc['subject'], doc['sender'],
                                         user_id=uid)
        gmail = FakeGmail(docs)
        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=[], gmail_client=gmail,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        # Backfill re-fetched under the v2 claim.
        assert set(gmail.fetched) == set(docs)
        # Reset re-fired under the v2 claim: the leftovers are dismissed.
        by_id = {i['item_id']: i
                 for i in temp_db.get_radar_items_for_user(uid)}
        for item_id in leftover:
            assert by_id[item_id]['status'] == 'dismissed'
        # The extraction completed this time.
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert sorted(i['title'] for i in active) == [
            "Benny's 7th Birthday Party",
            "Daniel's 4th Birthday Party",
            'Tuition Refund Plan (TRP) enrollment decision',
        ]

    def test_v2_rearm_is_itself_exactly_once(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        _burn_v1_claims(temp_db)
        docs = {e['id']: e for e in run_emails(today)}
        for gid, doc in docs.items():
            temp_db.mark_email_processed(gid, doc['subject'], doc['sender'],
                                         user_id=uid)
        gmail = FakeGmail(docs)
        run_preview(temp_db, founder_user, {}, send=False, emails=[],
                    gmail_client=gmail,
                    extract_llm_call=make_stub_llm(today))
        gmail.fetched.clear()
        # Survivor created after the v2 reset must not be re-wiped.
        survivor = str(uuid.uuid4())
        temp_db.add_radar_item(item_id=survivor, user_id=uid, kind='dated',
                               title='Post-v2 survivor',
                               date=(today + timedelta(days=3)).isoformat())
        run_preview(temp_db, founder_user, {}, send=False, emails=[],
                    gmail_client=gmail,
                    extract_llm_call=make_stub_llm(today))
        assert gmail.fetched == []
        assert temp_db.get_radar_item(survivor)['status'] == 'active'

    def test_completed_v1_never_rearms(self, temp_db, founder_user,
                                       no_resolver_llm, capture_send):
        """When v1 actually completed (extract observations exist), the v2
        keys must NOT be claimed — no re-wipe, no re-fetch."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        docs = {e['id']: e for e in run_emails(today)}
        for gid, doc in docs.items():
            temp_db.mark_email_processed(gid, doc['subject'], doc['sender'],
                                         user_id=uid)
        gmail = FakeGmail(docs)
        # A normal, completed v1 run.
        run_preview(temp_db, founder_user, {}, send=False, emails=[],
                    gmail_client=gmail,
                    extract_llm_call=make_stub_llm(today))
        active_before = temp_db.get_radar_items_for_user(uid,
                                                         status='active')
        assert len(active_before) == 3
        gmail.fetched.clear()
        run_preview(temp_db, founder_user, {}, send=False, emails=[],
                    gmail_client=gmail,
                    extract_llm_call=make_stub_llm(today))
        assert gmail.fetched == []   # no v2 backfill
        active_after = temp_db.get_radar_items_for_user(uid, status='active')
        assert {i['item_id'] for i in active_after} == \
            {i['item_id'] for i in active_before}   # no v2 reset

    def test_fresh_account_uses_v1(self, temp_db, founder_user,
                                   no_resolver_llm, capture_send):
        """No v1 claims at all -> the normal v1 path; v2 never claimed."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        run_preview(temp_db, founder_user, {}, send=False,
                    emails=run_emails(today), gmail_client=None,
                    extract_llm_call=make_stub_llm(today))
        with temp_db._connection() as conn:
            keys = [r[0] for r in conn.execute(
                "SELECT send_key FROM code_test_sends "
                "WHERE send_key LIKE 'radar-reset:%' "
                "   OR send_key LIKE 'extract-backfill:%'").fetchall()]
        assert f'radar-reset:{FOUNDER}:v1' in keys
        assert not any(k.endswith(':v2') for k in keys)


# ===========================================================================
# Trace instrumentation (radar_preview)
# ===========================================================================

class TestTrace:
    def test_per_doc_extract_error_lands_in_trace(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        today = _today_for(founder_user)

        def boom_llm(prompt):
            raise RuntimeError('anthropic 529 overloaded')

        trace = []
        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=run_emails(today), gmail_client=None,
                          extract_llm_call=boom_llm, trace=trace)
        assert 'error' not in res
        notes = ' '.join(str(t) for t in trace)
        assert 'anthropic 529 overloaded' in notes
        assert res['resolved']['extract_errors'] == len(run_emails(today))

    def test_exception_after_claims_carries_traceback(
            self, temp_db, founder_user, no_resolver_llm, capture_send,
            monkeypatch):
        """A crash in the brief stage must surface the traceback in BOTH the
        returned dict and the trace — never a bare one-line error."""
        import radar_brief

        def boom(*a, **k):
            raise RuntimeError('brief exploded')

        monkeypatch.setattr(radar_brief, 'build_brief', boom)
        today = _today_for(founder_user)
        trace = []
        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=run_emails(today), gmail_client=None,
                          extract_llm_call=make_stub_llm(today), trace=trace)
        assert res['error'] == 'brief exploded'
        assert 'RuntimeError' in res.get('traceback', '')
        joined = ' '.join(str(t) for t in trace)
        assert 'brief exploded' in joined
        assert 'Traceback' in joined

    def test_success_checkpoints_in_trace(self, temp_db, founder_user,
                                          no_resolver_llm, capture_send):
        today = _today_for(founder_user)
        trace = []
        res = run_preview(temp_db, founder_user, {}, send=True,
                          emails=run_emails(today), gmail_client=None,
                          extract_llm_call=make_stub_llm(today), trace=trace)
        assert res['sent'] is True
        stages = [t.get('stage') for t in trace]
        assert 'resolve' in stages
        assert 'brief' in stages
        assert 'send' in stages


# ===========================================================================
# The probe itself (account_diagnostics)
# ===========================================================================

def _stub_factory(gmail=None, err=None):
    def factory(user_id):
        return gmail, err
    return factory


class TestProbeReport:
    def test_report_carries_claims_counts_and_gate(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        _burn_v1_claims(temp_db)
        temp_db.claim_code_test_send('founder-2026-06-12-c', FOUNDER)
        _seed_contaminated_store(temp_db, uid, today)

        probe = ad.gather_preview_probe(
            temp_db, FOUNDER,
            extract_llm_call=make_stub_llm(today),
            gmail_client_factory=_stub_factory())
        subject, body = ad.compose_probe_email(probe)
        assert subject == f'Preview probe: {FOUNDER}'
        # Claim-table state for her keys.
        assert f'radar-reset:{FOUNDER}:v1' in body
        assert f'extract-backfill:{FOUNDER}:v1' in body
        assert 'founder-2026-06-12-c' in body
        # Radar counts by status + observations by doc_ref.
        assert 'RADAR ITEMS BY STATUS' in body
        assert 'OBSERVATIONS BY doc_ref' in body
        assert 'extract' in body
        # Preview gate state.
        assert 'preview_enabled=True' in body

    def test_success_path_no_double_send(self, temp_db, founder_user,
                                         no_resolver_llm, capture_send):
        """When the preview works, the probe's own run IS the preview send:
        exactly one preview email; report says SUCCESS + subject/bytes."""
        today = _today_for(founder_user)
        probe = ad.gather_preview_probe(
            temp_db, FOUNDER,
            extract_llm_call=make_stub_llm(today),
            gmail_client_factory=_stub_factory())
        subject, body = ad.compose_probe_email(probe)
        previews = [s for s in capture_send if s['to'] == FOUNDER]
        assert len(previews) == 1, 'probe must not double-send the preview'
        assert 'SUCCESS' in body
        assert probe['result']['brief']['subject'] in body
        assert str(probe['result']['brief']['bytes']) in body
        assert 'that email IS the preview send' in body

    def test_failure_path_reports_traceback(self, temp_db, founder_user,
                                            no_resolver_llm, capture_send,
                                            monkeypatch):
        import radar_brief

        def boom(*a, **k):
            raise RuntimeError('brief exploded in probe')

        monkeypatch.setattr(radar_brief, 'build_brief', boom)
        today = _today_for(founder_user)
        probe = ad.gather_preview_probe(
            temp_db, FOUNDER,
            extract_llm_call=make_stub_llm(today),
            gmail_client_factory=_stub_factory())
        _, body = ad.compose_probe_email(probe)
        assert 'FAILED' in body
        assert 'brief exploded in probe' in body
        assert 'Traceback' in body
        assert capture_send == []   # nothing sent on the failure path

    def test_gmail_factory_failure_is_reported_not_fatal(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        today = _today_for(founder_user)
        probe = ad.gather_preview_probe(
            temp_db, FOUNDER,
            extract_llm_call=make_stub_llm(today),
            gmail_client_factory=_stub_factory(err='no OAuth credentials'))
        _, body = ad.compose_probe_email(probe)
        assert 'no OAuth credentials' in body
        assert probe['result'] is not None   # ran anyway, client=None

    def test_user_not_found(self, temp_db):
        probe = ad.gather_preview_probe(temp_db, 'nobody@example.com')
        _, body = ad.compose_probe_email(probe)
        assert 'not found' in body.lower()

    def test_non_allowlisted_never_runs_preview(self, temp_db, capture_send):
        temp_db.create_user('stranger@example.com', 'g-x', 'Stranger')
        probe = ad.gather_preview_probe(temp_db, 'stranger@example.com')
        _, body = ad.compose_probe_email(probe)
        assert probe['result'] is None
        assert 'allowlist' in body.lower()
        assert capture_send == []


class TestProbeQueue:
    def test_processes_once_then_skips(self, temp_db, founder_user,
                                       no_resolver_llm, capture_send,
                                       monkeypatch):
        today = _today_for(founder_user)
        monkeypatch.setattr(ad, 'PREVIEW_PROBE_QUEUE',
                            (('probe-test-a', FOUNDER),))
        reports = []

        def fake_alert(subject, body):
            reports.append((subject, body))

        def runner(db, user, gmail_client, trace, extract_llm_call=None):
            trace.append({'stage': 'send', 'note': 'ok'})
            return {'resolved': {}, 'sent': True,
                    'brief': {'subject': 'Stub brief', 'bytes': 123,
                              'section_counts': {}, 'trimmed': False}}

        s1 = ad.process_queued_preview_probes(db=temp_db, send=fake_alert,
                                              preview_runner=runner)
        s2 = ad.process_queued_preview_probes(db=temp_db, send=fake_alert,
                                              preview_runner=runner)
        assert s1 == {'sent': 1, 'skipped': 0, 'errors': 0}
        assert s2 == {'sent': 0, 'skipped': 1, 'errors': 0}
        assert len(reports) == 1
        subject, body = reports[0]
        assert subject == f'Preview probe: {FOUNDER}'
        assert 'SUCCESS' in body

    def test_queue_failure_is_contained(self, temp_db, founder_user,
                                        monkeypatch):
        monkeypatch.setattr(ad, 'PREVIEW_PROBE_QUEUE',
                            (('probe-test-b', FOUNDER),))

        def bad_send(subject, body):
            raise RuntimeError('resend down')

        def runner(db, user, gmail_client, trace, extract_llm_call=None):
            return {'error': 'x'}

        summary = ad.process_queued_preview_probes(
            db=temp_db, send=bad_send, preview_runner=runner)
        assert summary['errors'] == 1
