"""The extract-powered preview pipeline (2026-06-12 rebuild, task 1).

The NEW email's sole source is radar_extract over the mail itself:
read -> resolve -> render. The OLD parser's stored fragments
(parsed_data / durable store) never feed the radar; the contaminated
pre-extract store is wiped once (recoverably) before the first backfill.

Acceptance scenario (exact observed shapes, anonymized — see
tests/fixtures_extract_rebuild.py): the Benny note/venue/dropoff trio, the
calendar-boilerplate item, and the TRP instruction pile become ONE Benny
thing, ONE Daniel thing (RSVP as facet), ONE TRP thing with instructions as
facets, ZERO boilerplate items, ZERO inverted anchors.
"""

import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import radar_preview
from radar_preview import run_preview
from radar_resolver import resolve_things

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
    temp_db.create_user(FOUNDER, 'g-extract-preview', 'Alix Grosbard')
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
    import uuid
    ids = []
    for row in contaminated_store_rows(today):
        item_id = str(uuid.uuid4())
        db.add_radar_item(item_id=item_id, user_id=user_id,
                          kind=row['kind'], title=row['title'],
                          date=row.get('date'), time=row.get('time'),
                          kids=row.get('kids') or None)
        ids.append(item_id)
    return ids


class FakeGmail:
    """_get_email_details stub for the one-time backfill fetch path."""

    def __init__(self, docs_by_id):
        self.docs_by_id = dict(docs_by_id)
        self.fetched = []

    def _get_email_details(self, message_id):
        self.fetched.append(message_id)
        return self.docs_by_id.get(message_id)


# ===========================================================================
# THE acceptance scenario
# ===========================================================================

class TestAcceptance:
    def _run(self, temp_db, founder_user, send=False):
        today = _today_for(founder_user)
        stub = make_stub_llm(today)
        return run_preview(temp_db, founder_user, parsed_data={},
                           send=send, emails=run_emails(today),
                           gmail_client=None, extract_llm_call=stub), today

    def test_contaminated_rows_are_wiped_and_one_thing_each(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        seeded = _seed_contaminated_store(temp_db, uid, today)

        res, _ = self._run(temp_db, founder_user)
        assert 'error' not in res

        # Every contaminated row dismissed, recoverable, reason stamped.
        by_id = {i['item_id']: i
                 for i in temp_db.get_radar_items_for_user(uid)}
        for item_id in seeded:
            assert by_id[item_id]['status'] == 'dismissed'
            assert by_id[item_id]['status_reason'] == \
                'superseded_by_extract_v1'

        active = temp_db.get_radar_items_for_user(uid, status='active')
        titles = sorted(i['title'] for i in active)
        assert titles == [
            "Benny's 7th Birthday Party",
            "Daniel's 4th Birthday Party",
            'Tuition Refund Plan (TRP) enrollment decision',
        ], f'expected exactly one thing per real-world thing, got {titles}'

        benny = next(i for i in active if 'Benny' in i['title'])
        facets = [f['text'] for f in benny['facets']]
        assert any('Siblings cannot be accommodated' in t for t in facets)
        assert any('Knicks gear' in t for t in facets)
        assert any('At The Dalton School' in t for t in facets)
        assert benny['kids'] == ['Jack']
        assert benny['time'] == '14:00'

        daniel = next(i for i in active if 'Daniel' in i['title'])
        facets = [f['text'] for f in daniel['facets']]
        assert any(t.startswith('RSVP by ') for t in facets), (
            'the RSVP must be a facet of the party, never a sibling row')
        assert any(t.startswith('At Little Shop of Crafts') for t in facets)

        trp = next(i for i in active if 'Tuition Refund' in i['title'])
        assert trp['kind'] == 'deadline'
        facets = [f['text'] for f in trp['facets']]
        assert any('Take no action' in t for t in facets)
        assert any('mail a check' in t for t in facets)
        assert any('insurance statement' in t for t in facets)

    def test_zero_boilerplate_and_zero_inverted_anchors(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        from logistics_grouping import (is_calendar_boilerplate_title,
                                        is_detail_marker_lead)
        uid = founder_user['id']
        today = _today_for(founder_user)
        _seed_contaminated_store(temp_db, uid, today)
        res, _ = self._run(temp_db, founder_user)
        assert 'error' not in res
        active = temp_db.get_radar_items_for_user(uid, status='active')
        for item in active:
            assert not is_calendar_boilerplate_title(item['title']), (
                f'boilerplate item rendered: {item["title"]!r}')
            assert not is_detail_marker_lead(item['title']), (
                f'inverted anchor: {item["title"]!r}')

    def test_rendered_brief_text(self, temp_db, founder_user,
                                 no_resolver_llm, capture_send):
        """The rendered NEW text output — printed for the ship report."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        _seed_contaminated_store(temp_db, uid, today)
        res, _ = self._run(temp_db, founder_user, send=True)
        assert 'error' not in res and res['sent'] is True
        assert len(capture_send) == 1
        assert capture_send[0]['to'] == FOUNDER
        text = capture_send[0]['text']
        print('\n================ RENDERED NEW EMAIL (text) ================')
        print(text)
        print('============================================================')
        assert "Benny's 7th Birthday Party" in text
        assert "Daniel's 4th Birthday Party" in text
        assert 'Tuition Refund Plan' in text
        assert 'to your calendar' not in text
        assert 'Note: siblings' not in text          # facet text was rewritten
        assert 'Alternatively, mail a check' in text  # ...but TRP detail kept
        assert text.count('Birthday Party') >= 2

    def test_daily_rerun_is_idempotent(self, temp_db, founder_user,
                                       no_resolver_llm, capture_send):
        """Same things re-extracted tomorrow ATTACH — never duplicate.
        Pins the resolver's deterministic attach for the extract path."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        _seed_contaminated_store(temp_db, uid, today)
        r1, _ = self._run(temp_db, founder_user)
        r2, _ = self._run(temp_db, founder_user)
        assert 'error' not in r1 and 'error' not in r2
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(active) == 3
        assert r2['resolved']['items_created'] == 0
        assert r2['resolved']['items_attached'] >= 3
        # Facets re-added on day 2 dedup on normalized text.
        benny = next(i for i in active if 'Benny' in i['title'])
        facets = [f['text'] for f in benny['facets']]
        assert len(facets) == len(set(facets))


# ===========================================================================
# Old-row ingestion is OFF for extract-powered accounts
# ===========================================================================

class TestOldRowsNeverFeedTheRadar:
    def test_parsed_data_is_not_ingested(self, temp_db, founder_user,
                                         no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        parsed = {'events': [
            {'title': 'Note: siblings cannot be accommodated at the party',
             'date': (today + timedelta(days=1)).isoformat(),
             'child': 'Jack', 'source_email_id': 'em-old'}]}
        res = run_preview(temp_db, founder_user, parsed, send=False,
                          emails=[], gmail_client=None,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        assert temp_db.get_radar_items_for_user(uid, status='active') == []

    def test_durable_store_is_not_ingested(self, temp_db, founder_user,
                                           no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        future = (today + timedelta(days=2)).isoformat()
        temp_db.add_pending_event(event_id='pe-old',
                                  title='Old fragment from the store',
                                  start_time=f'{future} 15:00',
                                  user_id=uid, source_email_id='em-pe')
        temp_db.add_action_item(item_id='ai-old', task='Old store to-do',
                                user_id=uid, deadline=future,
                                source_email_id='em-ai')
        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=[], gmail_client=None,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        assert temp_db.get_radar_items_for_user(uid, status='active') == []


# ===========================================================================
# One-time reset claim
# ===========================================================================

class TestResetClaim:
    def test_reset_fires_exactly_once(self, temp_db, founder_user,
                                      no_resolver_llm, capture_send):
        """Once a run COMPLETES (extract observations exist), the reset
        never re-fires — not even via the burned-claim :v2 re-arm (which
        only triggers when v1 was claimed but NOTHING was ever extracted;
        see test_preview_probe.TestClaimRearm)."""
        import uuid
        uid = founder_user['id']
        today = _today_for(founder_user)
        _seed_contaminated_store(temp_db, uid, today)
        run_preview(temp_db, founder_user, {}, send=False,
                    emails=run_emails(today),
                    gmail_client=None, extract_llm_call=make_stub_llm(today))
        # A NEW item created after the first run must survive the second
        # run untouched — the reset never re-fires.
        survivor = str(uuid.uuid4())
        temp_db.add_radar_item(item_id=survivor, user_id=uid, kind='dated',
                               title='Post-reset survivor',
                               date=(today + timedelta(days=3)).isoformat())
        run_preview(temp_db, founder_user, {}, send=False, emails=[],
                    gmail_client=None, extract_llm_call=make_stub_llm(today))
        item = temp_db.get_radar_item(survivor)
        assert item['status'] == 'active'

    def test_no_claims_without_extract_llm(self, temp_db, founder_user,
                                           no_resolver_llm, capture_send,
                                           monkeypatch):
        """A render-only run (no extraction capability) must not burn the
        one-time reset/backfill claims OR wipe the store."""
        import radar_extract
        monkeypatch.setattr(radar_extract, 'build_llm_call',
                            lambda *a, **k: (_ for _ in ()).throw(
                                RuntimeError('no sdk')))
        uid = founder_user['id']
        today = _today_for(founder_user)
        _seed_contaminated_store(temp_db, uid, today)
        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=run_emails(today), gmail_client=None,
                          extract_llm_call=None)
        assert 'error' not in res
        # Store untouched; the brief renders from what exists.
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(active) == len(contaminated_store_rows(today))
        # Claims not burned: a later run WITH the llm still resets.
        res2 = run_preview(temp_db, founder_user, {}, send=False,
                           emails=run_emails(today), gmail_client=None,
                           extract_llm_call=make_stub_llm(today))
        assert 'error' not in res2
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert sorted(i['title'] for i in active) == [
            "Benny's 7th Birthday Party",
            "Daniel's 4th Birthday Party",
            'Tuition Refund Plan (TRP) enrollment decision',
        ]


# ===========================================================================
# One-time backfill
# ===========================================================================

class TestBackfill:
    def test_backfill_fetches_last_14d_once_with_cap(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        docs = {e['id']: e for e in run_emails(today)}
        # Seed processed_emails: the three real ones + one the run already
        # scanned (excluded) — keyed off the run email ids.
        for gid, doc in docs.items():
            temp_db.mark_email_processed(gid, doc['subject'], doc['sender'],
                                         user_id=uid)
        gmail = FakeGmail(docs)
        # First run: this run scanned ONLY em-benny; the backfill must fetch
        # the other two processed ids, not the excluded run id.
        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=[docs['em-benny']], gmail_client=gmail,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        assert set(gmail.fetched) == {'em-daniel', 'em-trp'}
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert sorted(i['title'] for i in active) == [
            "Benny's 7th Birthday Party",
            "Daniel's 4th Birthday Party",
            'Tuition Refund Plan (TRP) enrollment decision',
        ]
        # Second run: the backfill claim is burned — no re-fetch.
        gmail.fetched.clear()
        res2 = run_preview(temp_db, founder_user, {}, send=False,
                           emails=[docs['em-benny']], gmail_client=gmail,
                           extract_llm_call=make_stub_llm(today))
        assert 'error' not in res2
        assert gmail.fetched == []

    def test_backfill_window_and_cap(self, temp_db, founder_user):
        from radar_preview import _backfill_processed_rows
        import sqlite3
        uid = founder_user['id']
        with temp_db._connection() as conn:
            cur = conn.cursor()
            # An old row outside the 14-day window.
            cur.execute(
                "INSERT OR REPLACE INTO processed_emails "
                "(email_id, user_id, subject, sender, processed_at) "
                "VALUES (?, ?, ?, ?, datetime('now', '-30 days'))",
                ('em-ancient', uid, 'Old news', 's@x.com'))
            # 70 recent rows — the cap must hold at 60.
            for i in range(70):
                cur.execute(
                    "INSERT OR REPLACE INTO processed_emails "
                    "(email_id, user_id, subject, sender, processed_at) "
                    "VALUES (?, ?, ?, ?, datetime('now', ?))",
                    (f'em-{i}', uid, f'Recent {i}', 's@x.com',
                     f'-{i % 13} days'))
            conn.commit()
        rows = _backfill_processed_rows(temp_db, uid)
        ids = {r['email_id'] for r in rows}
        assert 'em-ancient' not in ids
        assert len(rows) == 60

    def test_gmail_fetch_failure_is_contained(self, temp_db, founder_user,
                                              no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        docs = {e['id']: e for e in run_emails(today)}
        for gid, doc in docs.items():
            temp_db.mark_email_processed(gid, doc['subject'], doc['sender'],
                                         user_id=uid)

        class BoomGmail:
            def _get_email_details(self, message_id):
                raise RuntimeError('gmail down')

        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=[docs['em-benny']], gmail_client=BoomGmail(),
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        # This run's email still extracted + resolved.
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert [i['title'] for i in active] == ["Benny's 7th Birthday Party"]


# ===========================================================================
# Future-relevance backfill (founder feedback 2026-06-12: NEW email missing
# camp first day + theme days — the guide emails arrived BEFORE the 14-day
# one-time backfill window, but their durable rows are future-dated)
# ===========================================================================

class TestFutureRelevanceBackfill:
    """Every preview run: future-dated pending_events whose source email has
    never been read by the extract pipeline get that email fetched and
    extracted — exactly once ever per (account, source email), via the
    'extract-src:<user>:<gmail_id>' claim."""

    def _future(self, temp_db, uid, today, event_id, source_id, days=19,
                title=None):
        day = (today + timedelta(days=days)).isoformat()
        temp_db.add_pending_event(event_id=event_id,
                                  title=title or f'Durable row {event_id}',
                                  start_time=f'{day} 09:00',
                                  user_id=uid, source_email_id=source_id)

    def test_future_store_event_extracted_exactly_once_across_two_runs(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        docs = {e['id']: e for e in run_emails(today)}
        # The camp-guide shape: a future-dated durable row whose source
        # email was processed BEFORE the 14-day backfill window.
        self._future(temp_db, uid, today, 'pe-camp', 'em-benny')
        gmail = FakeGmail(docs)

        r1 = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                         gmail_client=gmail,
                         extract_llm_call=make_stub_llm(today))
        assert 'error' not in r1
        assert gmail.fetched == ['em-benny']
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert [i['title'] for i in active] == ["Benny's 7th Birthday Party"]

        # Run 2: the source now has extract observations AND a burned
        # claim — never re-read.
        gmail.fetched.clear()
        r2 = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                         gmail_client=gmail,
                         extract_llm_call=make_stub_llm(today))
        assert 'error' not in r2
        assert gmail.fetched == []
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(active) == 1

    def test_unproductive_source_still_read_at_most_once(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        """An email whose extraction yields zero things writes NO
        observations — the claim alone must stop the re-read."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        self._future(temp_db, uid, today, 'pe-mystery', 'em-mystery')
        gmail = FakeGmail({'em-mystery': {
            'id': 'em-mystery', 'sender': 'noreply@nothing.com',
            'subject': 'Nothing extractable here', 'date': None,
            'body': 'hello'}})
        for _ in range(2):
            res = run_preview(temp_db, founder_user, {}, send=False,
                              emails=[], gmail_client=gmail,
                              extract_llm_call=make_stub_llm(today))
            assert 'error' not in res
        assert gmail.fetched == ['em-mystery']

    def test_past_and_today_dated_rows_ignored(self, temp_db, founder_user,
                                               no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        self._future(temp_db, uid, today, 'pe-past', 'em-past', days=-3)
        self._future(temp_db, uid, today, 'pe-today', 'em-today', days=0)
        gmail = FakeGmail({})
        res = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                          gmail_client=gmail,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        assert gmail.fetched == []

    def test_source_already_covered_by_extract_obs_not_refetched(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        """A future row whose source email ALREADY has an extract
        observation (this run scanned it) is never a backfill candidate."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        docs = {e['id']: e for e in run_emails(today)}
        self._future(temp_db, uid, today, 'pe-benny', 'em-benny')
        gmail = FakeGmail(docs)
        # em-benny arrives via THIS run's scan: extracted from the run doc,
        # never fetched again by the future-relevance pass.
        res = run_preview(temp_db, founder_user, {}, send=False,
                          emails=[docs['em-benny']], gmail_client=gmail,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        assert gmail.fetched == []

    def test_capped_at_25_newest_first(self, temp_db, founder_user,
                                       no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        # Distinct dates + titles so add_pending_event's same-date fuzzy
        # dedup can't collapse the seed rows.
        for i in range(30):
            self._future(temp_db, uid, today, f'pe-f{i:02d}', f'em-f{i:02d}',
                         days=5 + i, title=f'Theme number{i} camp{i} day')
        # Distinct created_at so newest-first is deterministic: em-f00 is
        # the NEWEST, em-f29 the oldest.
        with temp_db._connection() as conn:
            for i in range(30):
                conn.execute(
                    "UPDATE pending_events SET created_at = "
                    "datetime('now', ?) WHERE event_id = ?",
                    (f'-{i} minutes', f'pe-f{i:02d}'))
            conn.commit()
        gmail = FakeGmail({})        # fetch returns None — candidates only
        res = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                          gmail_client=gmail,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        assert len(gmail.fetched) == 25
        assert set(gmail.fetched) == {f'em-f{i:02d}' for i in range(25)}

    def test_rows_without_source_id_skipped_with_log(
            self, temp_db, founder_user, no_resolver_llm, capture_send,
            capsys):
        uid = founder_user['id']
        today = _today_for(founder_user)
        day = (today + timedelta(days=10)).isoformat()
        temp_db.add_pending_event(event_id='pe-nosrc', title='No source row',
                                  start_time=f'{day} 09:00', user_id=uid,
                                  source_email_id=None)
        gmail = FakeGmail({})
        res = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                          gmail_client=gmail,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        assert gmail.fetched == []
        assert 'no source id' in capsys.readouterr().out

    def test_fetch_failure_releases_claim_for_retry(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        """A transient Gmail failure must not permanently burn the claim —
        the next run still recovers the camp dates."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        docs = {e['id']: e for e in run_emails(today)}
        self._future(temp_db, uid, today, 'pe-camp', 'em-benny')

        class BoomGmail:
            def _get_email_details(self, message_id):
                raise RuntimeError('gmail down')

        r1 = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                         gmail_client=BoomGmail(),
                         extract_llm_call=make_stub_llm(today))
        assert 'error' not in r1
        gmail = FakeGmail(docs)
        r2 = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                         gmail_client=gmail,
                         extract_llm_call=make_stub_llm(today))
        assert 'error' not in r2
        assert gmail.fetched == ['em-benny']
        active = temp_db.get_radar_items_for_user(uid, status='active')
        assert [i['title'] for i in active] == ["Benny's 7th Birthday Party"]

    def test_no_gmail_client_skips_pass(self, temp_db, founder_user,
                                        no_resolver_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        self._future(temp_db, uid, today, 'pe-camp', 'em-benny')
        res = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                          gmail_client=None,
                          extract_llm_call=make_stub_llm(today))
        assert 'error' not in res
        # No claim burned: a later run WITH gmail still fetches.
        gmail = FakeGmail({e['id']: e for e in run_emails(today)})
        res2 = run_preview(temp_db, founder_user, {}, send=False, emails=[],
                           gmail_client=gmail,
                           extract_llm_call=make_stub_llm(today))
        assert 'error' not in res2
        assert gmail.fetched == ['em-benny']


# ===========================================================================
# resolve_things unit behavior
# ===========================================================================

class TestResolveThings:
    def test_rsvp_by_becomes_facet_kind_stays_dated(self, temp_db,
                                                    founder_user):
        uid = founder_user['id']
        doc = {'id': 'em-1', 'subject': 'Party', 'date': None, 'body': ''}
        thing = {'title': "Tess's 6th Birthday Party", 'kind': 'dated',
                 'date': '2026-07-01', 'time': '15:00', 'end_date': None,
                 'kids': ['Lucie'], 'audience': 'kid', 'org': 'Evite',
                 'location': 'Chelsea Piers',
                 'details': [{'text': 'Wear socks', 'span': None}],
                 'rsvp': {'required': True, 'by': '2026-06-25',
                          'span': 'RSVP by June 25'},
                 'span': 'July 1'}
        summary = resolve_things(temp_db, uid, FOUNDER, [(doc, [thing])],
                                 '2026-06-20')
        assert summary['items_created'] == 1
        item = temp_db.get_radar_items_for_user(uid, status='active')[0]
        assert item['kind'] == 'dated'
        facets = [f['text'] for f in item['facets']]
        assert 'RSVP by Thu Jun 25' in facets
        assert 'Wear socks' in facets
        assert 'At Chelsea Piers' in facets

    def test_rsvp_required_without_date(self, temp_db, founder_user):
        uid = founder_user['id']
        doc = {'id': 'em-2', 'subject': 'Party', 'date': None, 'body': ''}
        thing = {'title': "Owen's party", 'kind': 'dated',
                 'date': '2026-07-02', 'time': None, 'end_date': None,
                 'kids': [], 'audience': 'kid', 'org': None,
                 'location': None, 'details': [],
                 'rsvp': {'required': True, 'by': None, 'span': None},
                 'span': 'July 2'}
        resolve_things(temp_db, uid, FOUNDER, [(doc, [thing])], '2026-06-20')
        item = temp_db.get_radar_items_for_user(uid, status='active')[0]
        assert 'RSVP' in [f['text'] for f in item['facets']]

    def test_multi_kid_thing_carries_both_kids(self, temp_db, founder_user):
        uid = founder_user['id']
        doc = {'id': 'em-3', 'subject': 'Bus', 'date': None, 'body': ''}
        thing = {'title': 'First day bus pickup', 'kind': 'dated',
                 'date': '2026-07-06', 'time': '08:00', 'end_date': None,
                 'kids': ['Jack', 'Lucie'], 'audience': 'kid', 'org': None,
                 'location': None, 'details': [], 'rsvp': None,
                 'span': 'July 6'}
        resolve_things(temp_db, uid, FOUNDER, [(doc, [thing])], '2026-06-20')
        item = temp_db.get_radar_items_for_user(uid, status='active')[0]
        assert item['kids'] == ['Jack', 'Lucie']

    def test_end_date_persisted(self, temp_db, founder_user):
        uid = founder_user['id']
        doc = {'id': 'em-4', 'subject': 'Camp', 'date': None, 'body': ''}
        thing = {'title': 'Camp week 1', 'kind': 'dated',
                 'date': '2026-07-06', 'time': None,
                 'end_date': '2026-07-10', 'kids': ['Jack'],
                 'audience': 'kid', 'org': 'Camp Hill', 'location': None,
                 'details': [], 'rsvp': None, 'span': 'July 6'}
        resolve_things(temp_db, uid, FOUNDER, [(doc, [thing])], '2026-06-20')
        item = temp_db.get_radar_items_for_user(uid, status='active')[0]
        assert item['end_date'] == '2026-07-10'

    def test_observations_stamped_extract(self, temp_db, founder_user):
        uid = founder_user['id']
        doc = {'id': 'em-5', 'subject': 'X', 'date': None, 'body': ''}
        thing = {'title': 'Soccer practice', 'kind': 'dated',
                 'date': '2026-07-08', 'time': None, 'end_date': None,
                 'kids': [], 'audience': 'kid', 'org': None,
                 'location': None, 'details': [], 'rsvp': None,
                 'span': 'July 8'}
        resolve_things(temp_db, uid, FOUNDER, [(doc, [thing])], '2026-06-20')
        obs = temp_db.get_observations_for_user(uid)
        assert len(obs) == 1
        assert obs[0]['doc_ref'] == 'extract'
        assert obs[0]['source_email_id'] == 'em-5'

    def test_bad_thing_never_kills_the_run(self, temp_db, founder_user):
        uid = founder_user['id']
        doc = {'id': 'em-6', 'subject': 'X', 'date': None, 'body': ''}
        good = {'title': 'Recital', 'kind': 'dated', 'date': '2026-07-09',
                'time': None, 'end_date': None, 'kids': [],
                'audience': 'kid', 'org': None, 'location': None,
                'details': [], 'rsvp': None, 'span': 'July 9'}
        summary = resolve_things(
            temp_db, uid, FOUNDER,
            [(doc, [{'title': ''}, good])], '2026-06-20')
        assert summary['errors'] == 1
        assert summary['items_created'] == 1
