"""The 2026-08-26 outage manifest and the endpoint that re-opens it.

A dropped batch is worse than a failed one: the scanner had already written
those gmail ids to `processed_emails`, so the emails are marked read while
having produced nothing. A normal rescan skips them forever and no Hidden
footer names them, because nothing was ever extracted.
"""

import json
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(ROOT, 'incident_data', 'outage_replay_2026_08_26.json')


@pytest.fixture(scope='module')
def manifest():
    with open(MANIFEST, encoding='utf-8') as fh:
        return json.load(fh)


def test_manifest_exists_and_names_the_incident(manifest):
    assert manifest['incident'] == 'anthropic-org-disabled-2026-08-26'
    start, end = manifest['window_utc']
    assert start.startswith('2026-08-26T23:00')
    assert end.startswith('2026-08-30T03:')


def test_every_household_has_ids_and_a_matching_count(manifest):
    assert manifest['households'], 'manifest lost its households'
    for email, entry in manifest['households'].items():
        assert '@' in email
        ids = entry['gmail_ids']
        assert ids, '%s has no ids' % email
        assert entry['count'] == len(ids)
        assert len(set(ids)) == len(ids), '%s has duplicate ids' % email


def test_total_matches_the_sum_of_households(manifest):
    assert manifest['total_messages'] == sum(
        e['count'] for e in manifest['households'].values())


def test_sms_ids_are_not_in_a_gmail_replay(manifest):
    """`sms-SM…` ids are texted content, not Gmail dedup rows. Forgetting one
    would not re-open anything and would misreport what was recovered."""
    for email, entry in manifest['households'].items():
        bad = [i for i in entry['gmail_ids'] if i.startswith('sms-')]
        assert not bad, '%s carries SMS ids: %s' % (email, bad[:3])


def test_replay_refuses_without_dry_or_execute_and_without_a_key():
    """The endpoint fails closed on a missing ADMIN_KEY like every admin
    route here, and refuses to act unless the caller says which mode."""
    src = open(os.path.join(ROOT, 'web_server.py'), encoding='utf-8').read()
    start = src.index("def admin_outage_replay()")
    body = src[start:start + 8000]
    assert "if not expected_key or admin_key != expected_key" in body
    assert "must pass ?dry=1" in body
    assert "forget-only execute is retired" in body


def test_replay_only_forgets_dedup_rows(manifest):
    """The old execute path is gone. The dry report must not write rows."""
    src = open(os.path.join(ROOT, 'web_server.py'), encoding='utf-8').read()
    start = src.index("def admin_outage_replay()")
    end = src.index("def admin_outage_replay_exact()")
    body = src[start:end]
    assert 'forget_processed_email_ids' not in body
    for forbidden in ('DELETE FROM pending_events', 'DELETE FROM action_items',
                      'INSERT INTO pending_events', 'INSERT INTO action_items'):
        assert forbidden not in body


def test_ids_come_from_the_manifest_not_the_caller():
    """A caller-supplied id list would be an arbitrary-delete endpoint."""
    src = open(os.path.join(ROOT, 'web_server.py'), encoding='utf-8').read()
    start = src.index("def admin_outage_replay()")
    end = src.index("def admin_outage_replay_exact()")
    body = src[start:end]
    assert "request.args.get('gmail_ids'" not in body
    assert "request.args.get('ids'" not in body
    assert 'outage_replay_2026_08_26.json' in body
