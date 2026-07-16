"""Tests for the finding-fingerprint DB methods (database.py) that back the
morning report's repeat-offender loop closure.

  - record_finding_sighting is idempotent within a UTC day
  - get_finding_sighting_history counts distinct days + carries first_seen/text
  - finding_fix_signals_since surfaces only positive-action kinds
"""
import os
import tempfile

import pytest

from database import Database


@pytest.fixture
def db():
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    os.environ['DATABASE_PATH'] = path
    d = Database()
    yield d
    try:
        os.unlink(path)
    except OSError:
        pass


def test_sighting_idempotent_within_day(db):
    fp = 'meg@x.com|paperless post rsvp date wrong'
    assert db.record_finding_sighting(fp, user_email='meg@x.com',
                                      text='Paperless Post RSVP date wrong') is True
    # Second call same day -> no new row.
    assert db.record_finding_sighting(fp, user_email='meg@x.com',
                                      text='Paperless Post RSVP date wrong') is False
    hist = db.get_finding_sighting_history([fp])
    assert fp in hist
    assert hist[fp]['days'] == 1
    assert hist[fp]['first_seen']  # non-empty ISO date
    assert 'Paperless' in hist[fp]['text']


def test_empty_fingerprint_is_noop(db):
    assert db.record_finding_sighting('', user_email='a@b.com') is False
    assert db.get_finding_sighting_history(['']) == {}


def test_history_scopes_to_requested_fingerprints(db):
    db.record_finding_sighting('fp-a', user_email='a@b.com', text='a')
    db.record_finding_sighting('fp-b', user_email='b@b.com', text='b')
    hist = db.get_finding_sighting_history(['fp-a'])
    assert set(hist) == {'fp-a'}


def test_fix_signals_only_positive_kinds(db):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO digest_quality_events (user_email, kind, detail, severity) "
            "VALUES ('meg@x.com', 'admin_edit', '{}', 'info')")
        conn.execute(
            "INSERT INTO digest_quality_events (user_email, kind, detail, severity) "
            "VALUES ('meg@x.com', 'deep_rescan_outcome', '{}', 'info')")
        # A non-fix kind must NOT count as a fix signal.
        conn.execute(
            "INSERT INTO digest_quality_events (user_email, kind, detail, severity) "
            "VALUES ('meg@x.com', 'flagged', 'x', 'high')")
        conn.commit()
    signals = db.finding_fix_signals_since()
    kinds = {s['kind'] for s in signals}
    assert 'admin_edit' in kinds
    assert 'deep_rescan_outcome' in kinds
    assert 'flagged' not in kinds
