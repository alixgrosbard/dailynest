"""Tests for radar_extract_shadow (Phase 3 shadow harness — read+report only).

Re-runs a user's last N processed emails through the NEW extractor
(radar_extract) and diffs the result against what the OLD parser produced
(pending_events / action_items rows for the same gmail ids). NO writes to any
production table; full results land in an untracked scratch JSON.

TDD: written before radar_extract_shadow.py was implemented.
"""

import json
import os
import uuid

import pytest

from radar_extract_shadow import eval_extract_v2, run_extract_shadow


TODAY = '2026-06-11'

BENNY_BODY = (
    "You're invited to Benny's 7th birthday party on Saturday June 20 at "
    "Asphalt Green. Please arrive promptly at 10:30 AM. Kids should wear "
    "Knicks gear. Note: siblings cannot be accommodated at the party. "
    "RSVP by Monday June 15."
)

BENNY_THINGS = {'things': [{
    'title': "Benny's 7th birthday party", 'kind': 'dated',
    'date': '2026-06-20', 'time': '10:30', 'kids': ['Jack'],
    'org': 'Partiful', 'location': 'Asphalt Green',
    'details': [{'text': 'Arrive promptly at 10:30 AM', 'span': None},
                {'text': 'Wear Knicks gear', 'span': None},
                {'text': 'No siblings', 'span': None}],
    'rsvp': {'required': True, 'by': '2026-06-15',
             'span': 'RSVP by Monday June 15'},
    'span': "Benny's 7th birthday party on Saturday June 20",
}]}


class FakeGmail:
    """Duck-typed gmail client: only _get_email_details is consumed (the same
    method the parser path uses to fetch bodies + inlined attachments)."""

    def __init__(self, by_id):
        self.by_id = by_id
        self.fetched = []

    def _get_email_details(self, message_id):
        self.fetched.append(message_id)
        return self.by_id.get(message_id)


@pytest.fixture
def user(temp_db):
    return temp_db.create_user("parent@example.com", "g-extract-1", "Parent")


def _seed_old_parser_output(db, user_id, gid):
    """What the OLD parser produced for the Benny email: 1 event + 4 action
    rows (the one-email -> five-rows defect this rewrite targets). Raw
    INSERTs for the action rows: add_action_item's Stage-1 dedup keys on
    (user, source_email_id, item_type), which would collapse the seed — the
    historical 4-row rows exist in prod, so the test seeds them directly."""
    db.mark_email_processed(gid, 'Owen birthday', 'rsvp@partiful.com',
                            user_id=user_id)
    db.add_pending_event(str(uuid.uuid4()), "Benny's 7th birthday party",
                         '2026-06-20 10:30', user_id=user_id,
                         child_name='Jack', source_email_id=gid)
    with db._connection() as conn:
        cur = conn.cursor()
        for task in ("RSVP for Benny's party", 'Arrive promptly at 10:30 AM',
                     'Wear Knicks gear', 'No siblings at the party please'):
            cur.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, child_name, source_email_id,
                    item_type, urgency)
                   VALUES (?, ?, ?, ?, ?, 'action', 'low')""",
                (str(uuid.uuid4()), user_id, task, 'Jack', gid))
        conn.commit()


def _llm(payload):
    def _call(prompt):
        return json.dumps(payload)
    return _call


class TestRunExtractShadow:
    def test_diff_counts_things_vs_old_rows(self, temp_db, user, tmp_path):
        gid = 'gm-benny-1'
        _seed_old_parser_output(temp_db, user, gid)
        gmail = FakeGmail({gid: {'subject': 'Owen birthday',
                                 'sender': 'rsvp@partiful.com',
                                 'date': 'Tue, 09 Jun 2026 19:00:00 -0400',
                                 'body': BENNY_BODY}})
        res = run_extract_shadow(temp_db, {'id': user,
                                           'email': 'parent@example.com'},
                                 gmail, _llm(BENNY_THINGS), limit=10,
                                 scratch_dir=str(tmp_path), today=TODAY)
        assert res['emails'] == 1
        assert res['old_rows_total'] == 5        # 1 event + 4 actions
        assert res['new_things_total'] == 1      # ONE thing
        assert res['dated_things'] == 1
        assert res['dated_with_receipt'] == 1
        assert res['receipts_pct'] == 100.0
        assert res['org_things'] == 1
        per = res['per_email'][0]
        assert per['old_events'] == 1
        assert per['old_actions'] == 4
        assert per['things'] == 1

    def test_writes_scratch_json_with_full_things(self, temp_db, user, tmp_path):
        gid = 'gm-benny-2'
        _seed_old_parser_output(temp_db, user, gid)
        gmail = FakeGmail({gid: {'subject': 's', 'sender': 'f@x.com',
                                 'date': 'Tue, 09 Jun 2026 19:00:00 -0400',
                                 'body': BENNY_BODY}})
        res = run_extract_shadow(temp_db, {'id': user,
                                           'email': 'parent@example.com'},
                                 gmail, _llm(BENNY_THINGS),
                                 scratch_dir=str(tmp_path), today=TODAY)
        path = res['scratch_path']
        assert path and os.path.exists(path)
        assert os.path.dirname(path) == str(tmp_path)
        with open(path) as fh:
            blob = json.load(fh)
        assert blob['user'] == 'parent@example.com'
        assert blob['per_email'][0]['new']['things'][0]['title'] == (
            "Benny's 7th birthday party")
        # Old-side titles preserved for human diffing.
        assert any('RSVP' in t for t in blob['per_email'][0]['old']['actions'])

    def test_read_only_no_writes_to_production_tables(self, temp_db, user,
                                                      tmp_path):
        gid = 'gm-benny-3'
        _seed_old_parser_output(temp_db, user, gid)

        def _counts():
            with temp_db._connection() as conn:
                cur = conn.cursor()
                out = {}
                for table in ('pending_events', 'action_items',
                              'processed_emails', 'radar_items'):
                    cur.execute(f"SELECT COUNT(*) FROM {table}")
                    out[table] = cur.fetchone()[0]
                return out

        before = _counts()
        gmail = FakeGmail({gid: {'subject': 's', 'sender': 'f@x.com',
                                 'date': 'Tue, 09 Jun 2026 19:00:00 -0400',
                                 'body': BENNY_BODY}})
        run_extract_shadow(temp_db, {'id': user, 'email': 'parent@example.com'},
                           gmail, _llm(BENNY_THINGS),
                           scratch_dir=str(tmp_path), today=TODAY)
        assert _counts() == before

    def test_fetch_failure_is_skipped_and_counted(self, temp_db, user,
                                                  tmp_path):
        temp_db.mark_email_processed('gm-gone', 'old subj', 's@x.com',
                                     user_id=user)
        gmail = FakeGmail({})                    # nothing fetchable
        res = run_extract_shadow(temp_db, {'id': user,
                                           'email': 'parent@example.com'},
                                 gmail, _llm(BENNY_THINGS),
                                 scratch_dir=str(tmp_path), today=TODAY)
        assert res['emails'] == 1
        assert res['fetch_failed'] == 1
        assert res['new_things_total'] == 0

    def test_limit_bounds_the_run(self, temp_db, user, tmp_path):
        for i in range(5):
            temp_db.mark_email_processed(f'gm-{i}', f'subj {i}', 's@x.com',
                                         user_id=user)
        gmail = FakeGmail({f'gm-{i}': {'subject': f'subj {i}',
                                       'sender': 's@x.com',
                                       'date': 'Tue, 09 Jun 2026 09:00:00 -0400',
                                       'body': 'No kid content here.'}
                           for i in range(5)})
        res = run_extract_shadow(temp_db, {'id': user,
                                           'email': 'parent@example.com'},
                                 gmail, _llm({'things': []}), limit=2,
                                 scratch_dir=str(tmp_path), today=TODAY)
        assert res['emails'] == 2
        assert len(gmail.fetched) == 2

    def test_double_emission_avoided_is_counted(self, temp_db, user, tmp_path):
        gid = 'gm-benny-4'
        _seed_old_parser_output(temp_db, user, gid)
        payload = {'things': [
            {'title': "Benny's 7th birthday party", 'kind': 'dated',
             'date': '2026-06-20',
             'span': "Benny's 7th birthday party on Saturday June 20"},
            {'title': "RSVP for Benny's birthday party", 'kind': 'deadline',
             'date': '2026-06-15', 'span': 'RSVP by Monday June 15'},
        ]}
        gmail = FakeGmail({gid: {'subject': 's', 'sender': 'f@x.com',
                                 'date': 'Tue, 09 Jun 2026 19:00:00 -0400',
                                 'body': BENNY_BODY}})
        res = run_extract_shadow(temp_db, {'id': user,
                                           'email': 'parent@example.com'},
                                 gmail, _llm(payload),
                                 scratch_dir=str(tmp_path), today=TODAY)
        assert res['double_emissions_folded'] == 1
        assert res['new_things_total'] == 1


class TestEvalExtractV2:
    def _case(self, case_id, emails, expected_items):
        from eval.schema import Digest, DigestItem, Email, GoldenCase
        return GoldenCase(
            id=case_id,
            emails=[Email.from_dict(e) for e in emails],
            expected=Digest(items=[DigestItem.from_dict(i)
                                   for i in expected_items]),
        )

    def test_per_case_advisory_rows(self):
        case = self._case('benny', [{
            'id': 'm-1', 'sender': 'rsvp@partiful.com',
            'subject': 'Owen birthday',
            'date': 'Tue, 09 Jun 2026 19:00:00 -0400', 'body': BENNY_BODY,
        }], [{'kid': 'Jack', 'title': "Benny's 7th birthday party",
              'kind': 'event', 'date': '2026-06-20'}])
        rows = eval_extract_v2([case], _llm(BENNY_THINGS), today=TODAY)
        assert len(rows) == 1
        row = rows[0]
        assert row['case_id'] == 'benny'
        assert row['things'] == 1
        assert row['expected_visible'] == 1
        assert row['receipts_pct'] == 100.0
        assert row['skipped'] is False

    def test_case_without_email_bodies_is_skipped(self):
        case = self._case('no-bodies', [{'id': 'm-2', 'body': ''}],
                          [{'kid': 'Jack', 'title': 'X'}])
        rows = eval_extract_v2([case], _llm(BENNY_THINGS), today=TODAY)
        assert rows[0]['skipped'] is True

    def test_llm_error_is_reported_not_raised(self):
        case = self._case('boom', [{
            'id': 'm-3', 'sender': 'a@b.com', 'subject': 's',
            'date': 'Tue, 09 Jun 2026 19:00:00 -0400', 'body': BENNY_BODY,
        }], [])

        def _boom(prompt):
            raise RuntimeError('down')
        rows = eval_extract_v2([case], _boom, today=TODAY)
        assert rows[0]['errors'] == 1


# ============ eval runner --extract-v2 wiring (advisory, never gates) ========

class TestRunnerWiring:
    def test_extract_v2_report_with_injected_llm(self):
        from eval.runner import extract_v2_report, load_cases
        cases = load_cases(os.path.join('eval', 'golden'))[:3]
        rows = extract_v2_report(cases, llm_call=_llm({'things': []}))
        assert rows is not None
        assert len(rows) == 3
        assert all('case_id' in r for r in rows)

    def test_extract_v2_report_skips_without_api_key(self, monkeypatch):
        from eval.runner import extract_v2_report
        monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
        assert extract_v2_report([]) is None

    def test_extract_v2_never_changes_exit_code(self, monkeypatch, capsys):
        # --extract-v2 with no API key: runner result identical to baseline.
        from eval.runner import main
        monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
        base = main(['eval/golden'])
        with_flag = main(['eval/golden', '--extract-v2'])
        assert with_flag == base
        assert 'extract_v2: skipped' in capsys.readouterr().out


# ============ /admin/radar/extract-shadow route ==============================

import importlib
import tempfile
import time

FOUNDER = 'alixgrosbard@gmail.com'


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    uid = db.create_user(FOUNDER, 'g-extract-shadow', 'Alix Grosbard')
    db.mark_email_processed('gm-route-1', 'subj', 's@x.com', user_id=uid)
    return db_path


@pytest.fixture
def client(seeded_db, admin_key):
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


class TestAdminExtractShadowRoute:
    def test_404_without_key(self, client):
        r = client.get(f'/admin/radar/extract-shadow?email={FOUNDER}')
        assert r.status_code == 404

    def test_404_with_wrong_key(self, client):
        r = client.get(f'/admin/radar/extract-shadow?key=wrong&email={FOUNDER}')
        assert r.status_code == 404

    def test_400_missing_email(self, client, admin_key):
        r = client.get(f'/admin/radar/extract-shadow?key={admin_key}')
        assert r.status_code == 400

    def test_404_unknown_user(self, client, admin_key):
        r = client.get(f'/admin/radar/extract-shadow?key={admin_key}'
                       f'&email=nobody@example.com')
        assert r.status_code == 404

    def test_404_unknown_token(self, client, admin_key):
        r = client.get(f'/admin/radar/extract-shadow?key={admin_key}&token=x')
        assert r.status_code == 404

    def test_dry_run_without_execute(self, client, admin_key):
        r = client.get(f'/admin/radar/extract-shadow?key={admin_key}'
                       f'&email={FOUNDER}')
        assert r.status_code == 200
        j = json.loads(r.data)
        assert j['dry_run'] is True
        assert j['would_process'] == 1
        assert 'none' in j['writes']

    def test_execute_starts_thread_and_polls_to_done(self, client, admin_key,
                                                     monkeypatch):
        seen = {}

        def fake_run(db, user, gmail, llm, limit=20, scratch_dir='scratch'):
            seen['user'] = user['email']
            seen['limit'] = limit
            return {'user': user['email'], 'emails': 0,
                    'new_things_total': 0, 'scratch_path': None}

        monkeypatch.setattr('radar_extract_shadow.run_extract_shadow',
                            fake_run)
        monkeypatch.setattr('auth.get_user_credentials',
                            lambda uid: object())
        monkeypatch.setattr('main._build_gmail_client_from_creds',
                            lambda creds: object())
        monkeypatch.setattr('radar_extract.build_llm_call',
                            lambda *a, **k: (lambda p: '{"things": []}'))

        r = client.get(f'/admin/radar/extract-shadow?key={admin_key}'
                       f'&email={FOUNDER}&execute=1&limit=5')
        assert r.status_code == 200
        tok = json.loads(r.data)['token']

        j = None
        for _ in range(100):
            j = json.loads(client.get(
                f'/admin/radar/extract-shadow?key={admin_key}'
                f'&token={tok}').data)
            if j.get('status') != 'running':
                break
            time.sleep(0.05)
        assert j['status'] == 'done'
        assert j['summary']['user'] == FOUNDER
        assert seen == {'user': FOUNDER, 'limit': 5}

    def test_execute_without_creds_errors_cleanly(self, client, admin_key,
                                                  monkeypatch):
        monkeypatch.setattr('auth.get_user_credentials', lambda uid: None)
        r = client.get(f'/admin/radar/extract-shadow?key={admin_key}'
                       f'&email={FOUNDER}&execute=1')
        tok = json.loads(r.data)['token']
        j = None
        for _ in range(100):
            j = json.loads(client.get(
                f'/admin/radar/extract-shadow?key={admin_key}'
                f'&token={tok}').data)
            if j.get('status') != 'running':
                break
            time.sleep(0.05)
        assert j['status'] == 'error'
        assert 'OAuth' in j['error']
