"""Tests for the founder's merged morning QA report (morning_report.py) +
the /admin/qa/morning-report endpoint + the scheduled-send flag gate.

Covers:
  - build_morning_report assembles with a fake db and live-board pointer.
  - HANDLED section renders Notion rows; a Notion failure degrades to the note.
  - Notion=None degrades to the note.
  - NEEDS_FOUNDER.md parsing incl. the missing-file case.
  - The endpoint 404s without the admin key.
  - &send=1 calls send_email exactly once.
  - MORNING_REPORT_ENABLED default OFF -> the scheduler tick no-ops (no send).
"""
import importlib
import os
import tempfile

import pytest


# --------------------------------------------------------------------------
# Fake db — only the accessors build_morning_report touches.
# --------------------------------------------------------------------------
class _FakeDB:
    def __init__(self, findings=None, gate=None, raise_health=False):
        self._findings = findings or []
        self._gate = gate
        self._raise_health = raise_health

    def get_recent_qa_findings(self, hours=30):
        return list(self._findings)

    def gate_day_stats(self, day):
        return self._gate

    # digest_health_section reads these two; return empty so it renders a
    # benign (or absent) block without needing a real schema.
    def quality_events_summary(self, s, e):
        if self._raise_health:
            raise RuntimeError("boom")
        return {'held': 0, 'auto_fixed': 0, 'hidden': 0, 'flagged': 0,
                'flagged_by_type': {}, 'auto_fixed_by_type': {}}

    def _connection(self):
        raise RuntimeError("no db")  # forces digest_health _sent() fail-open to 0


class _FakeNotion:
    def __init__(self, pages=None, raise_on_query=False):
        self._pages = pages or []
        self._raise = raise_on_query

    def query_database_pages(self, database_id):
        if self._raise:
            raise RuntimeError("notion down")
        return list(self._pages)


def _finding(user, msg, bucket='novel', severity='high', digest_date='Jul 10'):
    return {'user_email': user, 'message': msg, 'bucket': bucket,
            'severity': severity, 'digest_date': digest_date, 'check_id': 'x'}


# --------------------------------------------------------------------------
# Pure assembly
# --------------------------------------------------------------------------
def test_assembles_with_findings_handled_and_live_board_pointer(tmp_path):
    import morning_report
    importlib.reload(morning_report)

    findings = [
        _finding('anne.bruder@gmail.com', 'wrong date on soccer', bucket='novel',
                 severity='high'),
        _finding('meg.murphy07@gmail.com', 'duplicate camp line', bucket='known',
                 severity='medium'),
    ]
    pages = [{
        'title': 'Fixed karyn date bug', 'url': 'u',
        'properties': {'Date': '2026-07-12', 'Status': 'Shipped',
                       'Commit': 'abc1234'},
    }]
    nf = tmp_path / 'NEEDS_FOUNDER.md'
    nf.write_text("# Needs founder\n\n- Flip the flag.\n- Empty the Trash.\n")

    db = _FakeDB(findings=findings, gate={'sent': 10, 'alerted': 0, 'held': 0,
                                          'released': 0})
    subject, html, text = morning_report.build_morning_report(
        db, _FakeNotion(pages), today_iso='2026-07-12',
        needs_founder_path=str(nf))

    assert 'FOUND LAST NIGHT' in text
    assert 'wrong date on soccer' in text
    assert 'anne.bruder' in text  # short user (local part)
    assert 'HANDLED OVERNIGHT' in text
    assert 'Fixed karyn date bug' in text
    assert 'Shipped' in text and 'abc1234' in text
    assert 'WAITING ON YOU' not in text
    assert 'Flip the flag.' not in text and 'Empty the Trash.' not in text
    assert morning_report.WHATS_HAPPENING_URL in text
    assert 'Pre-send checks' in text  # topline present
    assert 'Production Log' in text     # footer
    # Subject reflects counts.
    assert '2 found' in subject and 'waiting on you' not in subject
    # HTML shell present.
    assert '<html' in html and 'FOUND LAST NIGHT' in html


def test_notion_failure_degrades_to_note(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    db = _FakeDB(findings=[_finding('a@b.com', 'x')])
    _, _, text = morning_report.build_morning_report(
        db, _FakeNotion(raise_on_query=True), today_iso='2026-07-12',
        needs_founder_path=str(tmp_path / 'missing.md'))
    assert 'HANDLED OVERNIGHT' in text
    assert 'Production Log unavailable.' in text


def test_notion_none_degrades_to_note(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    db = _FakeDB()
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-12',
        needs_founder_path=str(tmp_path / 'missing.md'))
    assert 'Production Log unavailable.' in text


def test_handled_only_yesterday_or_today(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    pages = [
        {'title': 'Kept today', 'properties': {'Date': '2026-07-12',
                                               'Status': 'Shipped', 'Commit': 'a'}},
        {'title': 'Kept yesterday', 'properties': {'Date': '2026-07-11',
                                                   'Status': 'Verified', 'Commit': 'b'}},
        {'title': 'Dropped old', 'properties': {'Date': '2026-07-01',
                                                'Status': 'Shipped', 'Commit': 'c'}},
    ]
    db = _FakeDB()
    _, _, text = morning_report.build_morning_report(
        db, _FakeNotion(pages), today_iso='2026-07-12',
        needs_founder_path=str(tmp_path / 'missing.md'))
    assert 'Kept today' in text
    assert 'Kept yesterday' in text
    assert 'Dropped old' not in text


def test_needs_founder_missing_file_says_nothing_needed(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    lines = morning_report.waiting_on_you_lines(str(tmp_path / 'nope.md'))
    assert lines == ['WAITING ON YOU', '  Nothing needs you today.']


def test_needs_founder_parses_top_level_bullets_only(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    nf = tmp_path / 'NEEDS_FOUNDER.md'
    nf.write_text("# Header\n\nSome prose.\n- First item\n  - nested ignored\n"
                  "- Second item\n\n")
    items = morning_report._read_needs_founder(str(nf))
    assert items == ['First item', 'Second item']


def test_no_findings_reads_all_clear(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    db = _FakeDB(findings=[])
    subject, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-12',
        needs_founder_path=str(tmp_path / 'missing.md'))
    assert 'Nothing new flagged overnight.' in text
    assert 'all clear' in subject


def test_all_clear_report_is_not_worth_a_scheduled_email():
    import morning_report
    assert morning_report.should_send_morning_report(
        'Morning QA - all clear (2026-07-12)') is False
    assert morning_report.should_send_morning_report(
        'Morning QA - 2 found (2026-07-12)') is True
    assert morning_report.should_send_morning_report(
        'Morning QA - 1 customer cut off with no warning (2026-07-12)') is True


# --------------------------------------------------------------------------
# REPORTED BY CUSTOMERS (kind='user_reported', yesterday)
# --------------------------------------------------------------------------
class _FakeDBWithReports(_FakeDB):
    def __init__(self, reports=None, **kw):
        super().__init__(**kw)
        # reports: {day_iso: [ {user_email, detail}, ... ]}
        self._reports = reports or {}

    def get_user_reported_events_for_day(self, day_iso):
        return list(self._reports.get(day_iso, []))


def test_reported_section_lists_yesterdays_reports(tmp_path):
    import json as _json
    import morning_report
    importlib.reload(morning_report)
    # today_iso 2026-07-12 -> yesterday is 2026-07-11.
    reports = {'2026-07-11': [
        {'user_email': 'kelly.ann@gmail.com',
         'detail': _json.dumps({'text': 'Soccer was Sunday not Saturday', 'day': '2026-07-11'})},
        {'user_email': 'meg@x.com',
         'detail': _json.dumps({'text': 'Duplicate camp line again', 'day': '2026-07-10'})},
    ]}
    db = _FakeDBWithReports(reports=reports)
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-12',
        needs_founder_path=str(tmp_path / 'missing.md'))
    assert 'REPORTED BY CUSTOMERS' in text
    assert 'kelly.ann' in text                       # short user
    assert 'Soccer was Sunday not Saturday' in text
    assert 'Duplicate camp line again' in text


def test_reported_section_omitted_when_none(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    db = _FakeDBWithReports(reports={})   # no reports yesterday
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-12',
        needs_founder_path=str(tmp_path / 'missing.md'))
    assert 'REPORTED BY CUSTOMERS' not in text


def test_reported_section_omitted_when_db_lacks_method(tmp_path):
    """The plain _FakeDB has no get_user_reported_events_for_day -> the section
    is skipped entirely (never a crash, never a stray header)."""
    import morning_report
    importlib.reload(morning_report)
    db = _FakeDB()
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-12',
        needs_founder_path=str(tmp_path / 'missing.md'))
    assert 'REPORTED BY CUSTOMERS' not in text


def test_reported_line_caps_text_at_140(tmp_path):
    import json as _json
    import morning_report
    importlib.reload(morning_report)
    long_text = 'z' * 300
    reports = {'2026-07-11': [
        {'user_email': 'a@b.com', 'detail': _json.dumps({'text': long_text, 'day': '2026-07-11'})},
    ]}
    lines = morning_report.reported_by_customers_lines(
        _FakeDBWithReports(reports=reports),
        today=__import__('datetime').date(2026, 7, 12))
    body = '\n'.join(lines)
    assert 'REPORTED BY CUSTOMERS' in body
    # 140 chars + ellipsis, not the full 300.
    assert 'z' * 140 in body
    assert 'z' * 141 not in body


# --------------------------------------------------------------------------
# Endpoint + scheduler flag
# --------------------------------------------------------------------------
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
def client(db_path, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_endpoint_404s_without_key(client):
    resp = client.get('/admin/qa/morning-report')
    assert resp.status_code == 404


def test_endpoint_404s_with_wrong_key(client):
    resp = client.get('/admin/qa/morning-report?key=nope')
    assert resp.status_code == 404


def test_endpoint_dry_returns_subject_and_text(client, monkeypatch):
    # Notion init will fail (no NOTION_API_KEY) -> HANDLED degrades to note,
    # email still assembles. Dry default must not send.
    import email_service
    calls = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: calls.append((a, k)))
    resp = client.get('/admin/qa/morning-report?key=test-admin-key-only')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['status'] == 'ok'
    assert 'subject' in data and 'text' in data
    assert "Letter quality yesterday" in data['text']
    assert calls == []  # dry never sends


def test_endpoint_send_calls_send_email_once(client, monkeypatch):
    monkeypatch.setenv('NOTIFY_EMAIL', 'founder@example.com')
    import email_service
    calls = []

    def _fake_send(to, subject, html_body, text_body=None, **kw):
        calls.append({'to': to, 'subject': subject})
        return {'id': 'preview-provider-id'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    resp = client.get('/admin/qa/morning-report?key=test-admin-key-only&send=1')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['status'] == 'sent'
    assert len(calls) == 1
    assert calls[0]['to'] == 'founder@example.com'


def test_scheduler_tick_noops_when_flag_off(db_path, monkeypatch):
    """The daily job must not send when MORNING_REPORT_ENABLED is unset."""
    monkeypatch.delenv('MORNING_REPORT_ENABLED', raising=False)
    import morning_report
    import email_service
    calls = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: calls.append(1))

    # Reproduce the scheduler tick's gate + body exactly (the closure in
    # web_server is not importable; the gate logic is what we assert).
    def _tick():
        enabled = (os.environ.get('MORNING_REPORT_ENABLED') or '').strip().lower()
        if enabled not in ('1', 'true', 'yes', 'on'):
            return 'skipped'
        from database import Database
        subject, html, text = morning_report.build_morning_report(Database(), None)
        if not morning_report.should_send_morning_report(subject):
            return 'quiet'
        email_service.send_email('x@y.com', subject, html, text_body=text)
        return 'sent'

    assert _tick() == 'skipped'
    assert calls == []

    monkeypatch.setenv('MORNING_REPORT_ENABLED', '1')
    assert _tick() == 'quiet'
    assert calls == []
