"""Tests for radar_preview (Task R3 — side-by-side wiring, fast route).

Covers: the preview gate (env kill switch + allowlist), run_preview
end-to-end on a temp DB with the deterministic resolver path, recipient
safety (user's own address ONLY), error containment, the
`_source_gmail_id` enrichment (latest observation wins), the radar_brief
follow-ups (end_date Today bucketing + THROUGH eyebrow, See-email link
on/off, status strip), the main.py wiring's failure isolation, and the
/admin/radar/preview background-thread route.
"""

import json
import os
import sys
import tempfile
import textwrap
import time
import uuid
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import radar_preview
from radar_preview import preview_enabled, run_preview, _enrich_source_ids
from radar_brief import build_brief
from radar_resolver import resolve_run

FOUNDER = 'alixgrosbard@gmail.com'
TODAY = date(2026, 6, 10)          # Wednesday (matches test_radar_brief)


@pytest.fixture(autouse=True)
def legacy_engine(monkeypatch):
    """This file pins the LEGACY (pre-extract) ingestion path, kept for
    rollback behind EXTRACT_POWERED=False. The extract-powered pipeline
    (production default) has its own suite:
    tests/test_extract_powered_preview.py."""
    monkeypatch.setattr(radar_preview, 'EXTRACT_POWERED', False)


# ============ gate logic ============

class TestPreviewEnabled:
    def test_allowlisted_on_by_default(self, monkeypatch):
        monkeypatch.delenv('RADAR_PREVIEW_ENABLED', raising=False)
        assert preview_enabled(FOUNDER) is True

    def test_non_allowlisted_off(self, monkeypatch):
        monkeypatch.delenv('RADAR_PREVIEW_ENABLED', raising=False)
        assert preview_enabled('someone@example.com') is False
        assert preview_enabled('') is False
        assert preview_enabled(None) is False

    @pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', ' OFF ', 'False'])
    def test_kill_switch_forces_off(self, monkeypatch, val):
        monkeypatch.setenv('RADAR_PREVIEW_ENABLED', val)
        assert preview_enabled(FOUNDER) is False

    @pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', ''])
    def test_other_values_leave_allowlist_in_charge(self, monkeypatch, val):
        monkeypatch.setenv('RADAR_PREVIEW_ENABLED', val)
        assert preview_enabled(FOUNDER) is True
        assert preview_enabled('someone@example.com') is False

    def test_email_case_and_whitespace_normalized(self, monkeypatch):
        monkeypatch.delenv('RADAR_PREVIEW_ENABLED', raising=False)
        assert preview_enabled('  AlixGrosbard@Gmail.com  ') is True


# ============ run_preview end-to-end (deterministic resolver path) ============

@pytest.fixture
def founder_user(temp_db):
    uid = temp_db.create_user(FOUNDER, 'g-radar-preview', 'Alix Grosbard')
    return temp_db.get_user_by_email(FOUNDER)


def _today_for(user):
    from time_utils import today_iso
    return today_iso(user.get('timezone') or 'America/New_York')


@pytest.fixture
def no_llm(monkeypatch):
    """Force the deterministic resolver path (llm_call=None)."""
    monkeypatch.setattr(radar_preview, 'build_resolver_llm_call',
                        lambda *a, **k: None)


@pytest.fixture
def capture_send(monkeypatch):
    """Capture email_service.send_email calls instead of hitting Resend."""
    sent = []

    def fake_send(to, subject, html_body, text_body=None, **kwargs):
        sent.append({'to': to, 'subject': subject, 'html': html_body,
                     'text': text_body, 'kwargs': kwargs})
        return {'id': 'fake-resend-id'}

    import email_service
    monkeypatch.setattr(email_service, 'send_email', fake_send)
    return sent


class TestRunPreview:
    def test_end_to_end_resolves_builds_and_sends_to_self_only(
            self, temp_db, founder_user, no_llm, capture_send):
        today = _today_for(founder_user)
        parsed = {'events': [
            {'title': "Benny's birthday party", 'date': today,
             'child': 'Jack', 'source_email_id': 'em1'}]}

        res = run_preview(temp_db, founder_user, parsed, send=True)

        assert 'error' not in res
        assert res['sent'] is True
        assert res['resolved']['observations'] == 1
        assert res['resolved']['items_created'] == 1
        assert res['brief']['section_counts']['today'] == 1
        assert res['brief']['bytes'] > 0
        assert res['brief']['subject'].startswith('NEW ')

        # Recipient safety: ONE send, to the user's own address ONLY.
        assert len(capture_send) == 1
        assert capture_send[0]['to'] == FOUNDER
        # The brief itself shipped (subject + html + text mirror).
        assert capture_send[0]['subject'] == res['brief']['subject']
        assert capture_send[0]['text']
        # The enriched item carries the production See-email idiom.
        assert '/email/em1' in capture_send[0]['html']
        assert 'See email' in capture_send[0]['html']

    def test_send_false_builds_without_sending(
            self, temp_db, founder_user, no_llm, capture_send):
        res = run_preview(temp_db, founder_user, {}, send=False)
        assert 'error' not in res
        assert res['sent'] is False
        assert capture_send == []
        assert 'section_counts' in res['brief']

    def test_resolver_crash_returns_error_not_raise(
            self, temp_db, founder_user, no_llm, capture_send, monkeypatch):
        import radar_resolver
        def boom(*a, **k):
            raise RuntimeError('resolver exploded')
        monkeypatch.setattr(radar_resolver, 'resolve_run', boom)
        res = run_preview(temp_db, founder_user, {'events': []}, send=True)
        assert res['error'] == 'resolver exploded'
        # 2026-06-12 instrumentation: failures carry the full traceback.
        assert 'RuntimeError' in res['traceback']
        assert capture_send == []          # never sends on failure

    def test_missing_user_fields_returns_error(self, temp_db, no_llm):
        assert 'error' in run_preview(temp_db, {}, {}, send=False)
        assert 'error' in run_preview(temp_db, None, {}, send=False)

    def test_send_failure_is_contained(self, temp_db, founder_user, no_llm,
                                       monkeypatch):
        import email_service
        def boom(*a, **k):
            raise RuntimeError('resend down')
        monkeypatch.setattr(email_service, 'send_email', boom)
        res = run_preview(temp_db, founder_user, {}, send=True)
        assert res['error'] == 'resend down'
        assert 'RuntimeError' in res['traceback']


# ============ durable-store ingestion (Failure-1 fix, 2026-06-10) ============

def _iso_plus(today_iso_str, days):
    from datetime import timedelta
    return (date.fromisoformat(today_iso_str) + timedelta(days=days)).isoformat()


class TestDurableStoreIngestion:
    """run_preview must resolve the DURABLE store (parsed_data['coming_up'] +
    open action items), not just this run's freshly parsed mail — otherwise
    whole parties that production renders from pending_events are missing."""

    def test_coming_up_rows_become_radar_items(self, temp_db, founder_user,
                                               no_llm, capture_send):
        today = _today_for(founder_user)
        tomorrow = _iso_plus(today, 1)
        # coming_up dicts carry 'start_time', NOT 'date' (the known gotcha).
        parsed = {'events': [], 'coming_up': [
            {'title': "Benny's birthday party",
             'start_time': f'{tomorrow} 14:00',
             'child': 'Jack', 'source_email_id': 'em-cu1'}]}
        res = run_preview(temp_db, founder_user, parsed, send=False)
        assert 'error' not in res
        assert res['brief']['section_counts']['tomorrow'] == 1
        items = temp_db.get_radar_items_for_user(founder_user['id'],
                                                 status='active')
        assert len(items) == 1
        assert items[0]['date'] == tomorrow
        assert items[0]['time'] == '14:00'
        # Store observations are marked doc_ref='store'.
        obs = temp_db.get_observations_for_user(founder_user['id'])
        assert len(obs) == 1
        assert obs[0]['doc_ref'] == 'store'

    def test_open_action_items_become_deadline_observations(
            self, temp_db, founder_user, no_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        deadline = _iso_plus(today, 3)
        temp_db.add_action_item(item_id='ai-store-1',
                                task='Return permission slip',
                                user_id=uid, deadline=deadline,
                                source_email_id='em-a1')
        res = run_preview(temp_db, founder_user, {}, send=False)
        assert 'error' not in res
        items = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(items) == 1
        assert items[0]['kind'] == 'deadline'
        assert items[0]['date'] == deadline
        assert 'permission slip' in items[0]['title'].lower()
        obs = temp_db.get_observations_for_user(uid)
        assert obs[0]['doc_ref'] == 'store'

    def test_empty_parsed_data_loads_store_from_db(self, temp_db, founder_user,
                                                   no_llm, capture_send):
        """Admin QA parity: /admin/radar/preview passes parsed_data={} —
        run_preview itself must load the coming_up-equivalent from the DB so
        a manual trigger isn't empty."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        future = _iso_plus(today, 2)
        temp_db.add_pending_event(event_id='pe-store-1',
                                  title="Daniel's birthday party",
                                  start_time=f'{future} 15:00',
                                  user_id=uid, source_email_id='em-pe1')
        res = run_preview(temp_db, founder_user, {}, send=False)
        assert 'error' not in res
        items = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(items) == 1
        assert 'Daniel' in items[0]['title']
        assert items[0]['date'] == future

    def test_explicit_coming_up_list_wins_over_db_fetch(self, temp_db,
                                                        founder_user, no_llm,
                                                        capture_send):
        """When parsed_data HAS a coming_up list, it is the source of truth
        (already filtered by the production pipeline) — no extra DB fetch."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        future = _iso_plus(today, 2)
        # A DB row the production pipeline already filtered OUT of coming_up.
        temp_db.add_pending_event(event_id='pe-filtered',
                                  title='Filtered-out thing',
                                  start_time=f'{future} 15:00',
                                  user_id=uid, source_email_id='em-x')
        parsed = {'coming_up': []}
        res = run_preview(temp_db, founder_user, parsed, send=False)
        assert 'error' not in res
        items = temp_db.get_radar_items_for_user(uid, status='active')
        assert all('Filtered-out' not in (i.get('title') or '') for i in items)

    def test_same_party_in_fresh_parse_and_coming_up_one_item(
            self, temp_db, founder_user, no_llm, capture_send):
        """A party present in BOTH this run's parsed events and the durable
        coming_up list must ATTACH, not duplicate."""
        uid = founder_user['id']
        today = _today_for(founder_user)
        tomorrow = _iso_plus(today, 1)
        parsed = {
            'events': [{'title': "Benny's birthday party", 'date': tomorrow,
                        'child': 'Jack', 'source_email_id': 'em1'}],
            'coming_up': [{'title': "Benny's birthday party",
                           'start_time': tomorrow,
                           'child': 'Jack', 'source_email_id': 'em1'}],
        }
        res = run_preview(temp_db, founder_user, parsed, send=False)
        assert 'error' not in res
        items = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(items) == 1
        assert res['brief']['section_counts']['tomorrow'] == 1

    def test_store_reingestion_across_two_previews_is_idempotent(
            self, temp_db, founder_user, no_llm, capture_send):
        uid = founder_user['id']
        today = _today_for(founder_user)
        future = _iso_plus(today, 2)
        temp_db.add_pending_event(event_id='pe-idem',
                                  title="Daniel's birthday party",
                                  start_time=f'{future} 15:00',
                                  user_id=uid, source_email_id='em-pe1')
        r1 = run_preview(temp_db, founder_user, {}, send=False)
        r2 = run_preview(temp_db, founder_user, {}, send=False)
        assert 'error' not in r1 and 'error' not in r2
        items = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(items) == 1

    def test_store_pass_never_spends_llm_calls(self, temp_db, founder_user,
                                               capture_send, monkeypatch):
        """Pre-ship fix (2026-06-10): the first store ingestion can carry
        ~100 ambiguous rows — one LLM call each. The doc_ref='store' resolve
        pass must run DETERMINISTICALLY (llm_call=None) even when a real
        llm_call exists; only the fresh-parse pass keeps the real one."""
        def sentinel(compact):                       # a "real" llm_call
            return {}
        monkeypatch.setattr(radar_preview, 'build_resolver_llm_call',
                            lambda *a, **k: sentinel)
        import radar_resolver
        real = radar_resolver.resolve_run
        seen = []

        def spy(db, user_id, user_email, parsed_data, today, llm_call=None,
                doc_ref='body'):
            seen.append((doc_ref, llm_call))
            return real(db, user_id, user_email, parsed_data, today,
                        llm_call=None, doc_ref=doc_ref)
        monkeypatch.setattr(radar_resolver, 'resolve_run', spy)

        uid = founder_user['id']
        today = _today_for(founder_user)
        future = _iso_plus(today, 2)
        temp_db.add_pending_event(event_id='pe-llm-cap',
                                  title="Daniel's birthday party",
                                  start_time=f'{future} 15:00',
                                  user_id=uid, source_email_id='em-pe1')
        parsed = {'events': [{'title': 'Field day', 'date': today,
                              'child': 'Jack', 'source_email_id': 'em1'}]}
        res = run_preview(temp_db, founder_user, parsed, send=False)
        assert 'error' not in res
        by_ref = dict(seen)
        assert by_ref['body'] is sentinel     # fresh parse keeps the real LLM
        assert by_ref['store'] is None        # store pass is deterministic

    def test_store_fetch_failure_is_fail_open(self, temp_db, founder_user,
                                              no_llm, capture_send,
                                              monkeypatch):
        """A broken store fetch never kills the preview — the fresh-parse
        half still resolves and the brief still builds."""
        today = _today_for(founder_user)
        monkeypatch.setattr(temp_db, 'get_week_ahead_events',
                            lambda *a, **k: (_ for _ in ()).throw(
                                RuntimeError('disk gone')))
        monkeypatch.setattr(temp_db, 'get_open_action_items',
                            lambda *a, **k: (_ for _ in ()).throw(
                                RuntimeError('disk gone')))
        parsed = {'events': [{'title': 'Field day', 'date': today,
                              'child': 'Jack', 'source_email_id': 'em1'}]}
        res = run_preview(temp_db, founder_user, parsed, send=False)
        assert 'error' not in res
        items = temp_db.get_radar_items_for_user(founder_user['id'],
                                                 status='active')
        assert len(items) == 1


# ============ user-tz now wiring (Failure-2 fix, 2026-06-10) ============

class TestUserTzNowWiring:
    """run_preview passes the user-tz clock into build_brief so an evening
    trigger gets an evening greeting and elapsed-item handling."""

    def test_evening_clock_yields_evening_greeting(
            self, temp_db, founder_user, no_llm, capture_send, monkeypatch):
        from datetime import datetime, time as dtime
        import time_utils
        today = _today_for(founder_user)
        evening = datetime.combine(date.fromisoformat(today), dtime(21, 15))
        monkeypatch.setattr(time_utils, 'local_now',
                            lambda tz_name=None, now=None: evening)
        res = run_preview(temp_db, founder_user, {}, send=True)
        assert 'error' not in res
        assert 'Good evening' in capture_send[0]['html']
        assert 'Good morning' not in capture_send[0]['html']

    def test_clock_failure_is_fail_open(self, temp_db, founder_user, no_llm,
                                        capture_send, monkeypatch):
        import time_utils
        real_local_now = time_utils.local_now

        def flaky(tz_name=None, now=None):
            # today_iso (derives `today`) must keep working; only the
            # run_preview now-read explodes.
            import traceback
            stack = ''.join(traceback.format_stack())
            if 'today_iso' in stack:
                return real_local_now(tz_name, now)
            raise RuntimeError('clock broke')

        monkeypatch.setattr(time_utils, 'local_now', flaky)
        res = run_preview(temp_db, founder_user, {}, send=True)
        assert 'error' not in res
        assert len(capture_send) == 1      # brief still ships (date-only mode)


# ============ _source_gmail_id enrichment ============

class TestSourceGmailEnrichment:
    def test_latest_observation_wins(self, temp_db, founder_user):
        uid = founder_user['id']
        today = _today_for(founder_user)
        # Run 1 creates the item from em1; run 2 attaches em2 to it.
        resolve_run(temp_db, uid, FOUNDER, {'events': [
            {'title': "Benny's birthday party", 'date': today,
             'child': 'Jack', 'source_email_id': 'em1'}]}, today)
        s2 = resolve_run(temp_db, uid, FOUNDER, {'events': [
            {'title': "Benny's birthday party", 'date': today,
             'child': 'Jack', 'source_email_id': 'em2'}]}, today)
        assert s2['items_attached'] == 1

        items = temp_db.get_radar_items_for_user(uid, status='active')
        assert len(items) == 1
        _enrich_source_ids(temp_db, uid, items)
        assert items[0]['_source_gmail_id'] == 'em2'

    def test_item_without_observation_source_left_alone(self, temp_db,
                                                        founder_user):
        uid = founder_user['id']
        item_id = str(uuid.uuid4())
        temp_db.add_radar_item(item_id=item_id, user_id=uid, kind='dateless',
                               title='Loose item')
        items = temp_db.get_radar_items_for_user(uid, status='active')
        _enrich_source_ids(temp_db, uid, items)
        assert '_source_gmail_id' not in items[0]

    def test_enrichment_never_persisted(self, temp_db, founder_user):
        uid = founder_user['id']
        today = _today_for(founder_user)
        resolve_run(temp_db, uid, FOUNDER, {'events': [
            {'title': 'Field day', 'date': today, 'child': 'Jack',
             'source_email_id': 'em9'}]}, today)
        items = temp_db.get_radar_items_for_user(uid, status='active')
        _enrich_source_ids(temp_db, uid, items)
        fresh = temp_db.get_radar_items_for_user(uid, status='active')
        assert '_source_gmail_id' not in fresh[0]


# ============ radar_brief follow-ups ============

def _item(title, kind='dated', d=None, **kw):
    return {
        'item_id': kw.pop('item_id', uuid.uuid4().hex),
        'kind': kind, 'title': title, 'date': d,
        'time': kw.pop('time', None),
        'end_date': kw.pop('end_date', None),
        'kids': kw.pop('kids', ['Jack']),
        'facets': kw.pop('facets', []),
        'status': kw.pop('status', 'active'),
        'status_reason': None,
        'category': kw.pop('category', None),
        'description': kw.pop('description', None),
    }


class TestEndDateBucketing:
    def test_in_progress_item_stays_in_today_with_through_eyebrow(self):
        # Camp week: started Monday, runs through Friday; today is Wednesday.
        out = build_brief([_item('Camp Ramapo week', d='2026-06-08',
                                 end_date='2026-06-12')], TODAY)
        assert out['section_counts']['today'] == 1
        assert 'THROUGH Jun 12' in out['html']
        assert 'THROUGH Jun 12' in out['text']

    def test_end_date_equal_today_still_visible(self):
        out = build_brief([_item('Last day of camp', d='2026-06-08',
                                 end_date='2026-06-10')], TODAY)
        assert out['section_counts']['today'] == 1
        assert 'THROUGH Jun 10' in out['html']

    def test_fully_past_range_is_history(self):
        out = build_brief([_item('Old camp week', d='2026-06-01',
                                 end_date='2026-06-05')], TODAY)
        assert sum(v for k, v in out['section_counts'].items()
                   if k != 'hidden') == 0
        assert 'Old camp week' not in out['html']

    def test_past_deadline_with_end_date_stays_overdue(self):
        # end_date never rescues a deadline: it's a to-do shelf item.
        out = build_brief([_item('Pay camp balance', kind='deadline',
                                 d='2026-06-08', end_date='2026-06-12')], TODAY)
        assert out['section_counts']['today'] == 0
        assert out['section_counts']['on_your_plate'] == 1
        assert 'OVERDUE' in out['html']
        assert 'THROUGH' not in out['html']

    def test_future_start_with_end_date_buckets_by_start(self):
        out = build_brief([_item('Next camp week', d='2026-06-15',
                                 end_date='2026-06-19')], TODAY)
        assert out['section_counts']['coming_up'] == 1
        assert 'THROUGH' not in out['html']


class TestSeeEmailLink:
    def test_link_present_when_gmail_id_and_user_id(self):
        item = _item('Field day', d='2026-06-10')
        item['_source_gmail_id'] = 'gid123'
        out = build_brief([item], TODAY, user_id='user-1')
        assert 'See email' in out['html']
        assert '/email/gid123?u=user-1&t=' in out['html']
        assert 'See email: ' in out['text']
        assert '/email/gid123' in out['text']

    def test_no_link_without_gmail_id(self):
        out = build_brief([_item('Field day', d='2026-06-10')], TODAY,
                          user_id='user-1')
        assert 'See email' not in out['html']
        assert 'See email' not in out['text']

    def test_no_link_without_user_id(self):
        item = _item('Field day', d='2026-06-10')
        item['_source_gmail_id'] = 'gid123'
        out = build_brief([item], TODAY)
        assert 'See email' not in out['html']

    def test_still_no_em_dashes_anywhere(self):
        item = _item('Field day', d='2026-06-10',
                     description='Bring sunscreen and a hat')
        item['_source_gmail_id'] = 'gid123'
        through = _item('Camp week', d='2026-06-08', end_date='2026-06-12')
        out = build_brief([item, through], TODAY, user_id='user-1')
        assert '—' not in out['html']
        assert '&mdash;' not in out['html']
        assert '—' not in out['text']


class TestStatusStrip:
    def test_status_with_whitespace_still_renders(self):
        out = build_brief([_item('Field day', d='2026-06-10',
                                 status='  active ')], TODAY)
        assert out['section_counts']['today'] == 1
        assert 'Field day' in out['html']

    def test_hidden_with_whitespace_still_counts_hidden(self):
        out = build_brief([_item('Marketing thing', d='2026-06-10',
                                 status=' hidden  ')], TODAY)
        assert out['section_counts']['hidden'] == 1
        assert 'Marketing thing' not in out['html']

    def test_dismissed_with_whitespace_never_renders(self):
        out = build_brief([_item('Done thing', d='2026-06-10',
                                 status=' dismissed ')], TODAY)
        assert out['section_counts']['hidden'] == 0
        assert 'Done thing' not in out['html']


# ============ main.py wiring: preview failure never propagates ============

_MAIN_PATH = os.path.join(os.path.dirname(__file__), '..', 'main.py')


def _extract_preview_block():
    """The exact [radar-preview] call site as shipped in main.py (since the
    2026-06-12 hardening it is a call to the never-raising helper
    main._radar_preview_hook; the helper itself is tested in
    tests/test_radar_preview_hook.py)."""
    with open(_MAIN_PATH) as f:
        lines = f.read().splitlines()
    i0 = i1 = None
    for i, line in enumerate(lines):
        if '# Radar side-by-side preview (Task R3)' in line:
            i0 = i
        elif i0 is not None and '# Founder A/B' in line:
            i1 = i
            break
    assert i0 is not None and i1 is not None, 'preview block not found in main.py'
    return textwrap.dedent('\n'.join(lines[i0:i1]))


def _main_hook():
    import main
    return main._radar_preview_hook


class TestMainWiring:
    def _ns(self, email=FOUNDER):
        return {'user': {'id': 'u1', 'email': email},
                'db': object(), 'parsed_data': {},
                'emails': [], 'gmail_client': object(),
                '_radar_preview_hook': _main_hook()}

    def test_preview_failure_does_not_propagate(self, monkeypatch, capsys):
        monkeypatch.delenv('RADAR_PREVIEW_ENABLED', raising=False)

        def boom(*a, **k):
            raise RuntimeError('kaboom')
        monkeypatch.setattr(radar_preview, 'run_preview', boom)

        # Must not raise — the digest already shipped by this point.
        exec(compile(_extract_preview_block(), 'main_preview_block', 'exec'),
             self._ns())
        out = capsys.readouterr().out
        assert 'skipped (non-fatal)' in out
        assert 'kaboom' in out
        # 2026-06-12 instrumentation: the swallowed exception is loud.
        assert 'Traceback' in out

    def test_error_result_logged_not_raised(self, monkeypatch, capsys):
        monkeypatch.delenv('RADAR_PREVIEW_ENABLED', raising=False)
        monkeypatch.setattr(radar_preview, 'run_preview',
                            lambda *a, **k: {'error': 'soft failure'})
        exec(compile(_extract_preview_block(), 'main_preview_block', 'exec'),
             self._ns())
        assert 'soft failure' in capsys.readouterr().out

    def test_non_allowlisted_user_never_runs_preview(self, monkeypatch):
        monkeypatch.delenv('RADAR_PREVIEW_ENABLED', raising=False)
        called = []
        monkeypatch.setattr(radar_preview, 'run_preview',
                            lambda *a, **k: called.append(1) or {'sent': True,
                                                                 'brief': {}})
        exec(compile(_extract_preview_block(), 'main_preview_block', 'exec'),
             self._ns(email='random@example.com'))
        assert called == []


# ============ /admin/radar/preview route ============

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
    db.create_user(FOUNDER, 'g-admin-preview', 'Alix Grosbard')
    return db_path


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


class TestAdminRadarPreviewRoute:
    def test_404_without_key(self, client):
        r = client.get(f'/admin/radar/preview?email={FOUNDER}')
        assert r.status_code == 404

    def test_404_with_wrong_key(self, client):
        r = client.get(f'/admin/radar/preview?key=wrong&email={FOUNDER}')
        assert r.status_code == 404

    def test_400_missing_email(self, client, admin_key):
        r = client.get(f'/admin/radar/preview?key={admin_key}')
        assert r.status_code == 400

    def test_400_non_allowlisted_email(self, client, admin_key):
        r = client.get(f'/admin/radar/preview?key={admin_key}'
                       f'&email=random@example.com')
        assert r.status_code == 400

    def test_404_unknown_token(self, client, admin_key):
        r = client.get(f'/admin/radar/preview?key={admin_key}&token=nope')
        assert r.status_code == 404

    def _poll(self, client, admin_key, tok, tries=100):
        for _ in range(tries):
            j = json.loads(client.get(
                f'/admin/radar/preview?key={admin_key}&token={tok}').data)
            if j.get('status') != 'running':
                return j
            time.sleep(0.05)
        return j

    def test_thread_start_and_poll_without_send(self, client, admin_key,
                                                monkeypatch):
        calls = {}

        def fake_run_preview(db, user, parsed_data, send=True,
                             send_dedup=True):
            calls['email'] = (user or {}).get('email')
            calls['parsed_data'] = parsed_data
            calls['send'] = send
            calls['send_dedup'] = send_dedup
            return {'resolved': {'status': 'ok'},
                    'brief': {'subject': 'NEW · Wednesday preview · Jun 10',
                              'bytes': 1234, 'section_counts': {'today': 1},
                              'trimmed': 0},
                    'sent': send}

        monkeypatch.setattr(radar_preview, 'run_preview', fake_run_preview)
        r = client.get(f'/admin/radar/preview?key={admin_key}&email={FOUNDER}')
        assert r.status_code == 200
        body = json.loads(r.data)
        assert body['status'] == 'running'
        assert body['send'] is False
        job = self._poll(client, admin_key, body['token'])
        assert job['status'] == 'done'
        assert job['sent'] is False
        assert job['brief']['subject'].startswith('NEW')
        assert job['brief']['bytes'] == 1234
        assert job['brief']['section_counts'] == {'today': 1}
        # send_dedup=False: the explicit admin trigger must always send,
        # even when the daily NEW email already went out via a boot lane.
        assert calls == {'email': FOUNDER, 'parsed_data': {}, 'send': False,
                         'send_dedup': False}

    def test_send_flag_passes_through(self, client, admin_key, monkeypatch):
        monkeypatch.setattr(
            radar_preview, 'run_preview',
            lambda db, user, parsed_data, send=True, send_dedup=True: {
                'resolved': {}, 'brief': {'subject': 's', 'bytes': 1,
                                          'section_counts': {}, 'trimmed': 0},
                'sent': send})
        r = client.get(f'/admin/radar/preview?key={admin_key}'
                       f'&email={FOUNDER}&send=1')
        job = self._poll(client, admin_key, json.loads(r.data)['token'])
        assert job['status'] == 'done'
        assert job['sent'] is True

    def test_run_preview_error_surfaces_as_job_error(self, client, admin_key,
                                                     monkeypatch):
        monkeypatch.setattr(radar_preview, 'run_preview',
                            lambda *a, **k: {'error': 'something broke'})
        r = client.get(f'/admin/radar/preview?key={admin_key}&email={FOUNDER}')
        job = self._poll(client, admin_key, json.loads(r.data)['token'])
        assert job['status'] == 'error'
        assert job['error'] == 'something broke'
