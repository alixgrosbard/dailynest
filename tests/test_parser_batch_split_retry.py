"""FIX B (September audit finding #8) — parser max_tokens split-retry +
dropped-id delete.

A batch of ~10 heavy back-to-school newsletters can overrun max_tokens; the
JSON parse fails and the OLD code returned {} for the ENTIRE batch while the
gmail ids were already in processed_emails — 10 school emails lost forever.

The fix:
  1. On stop_reason == 'max_tokens', _parse_batch splits the batch in half and
     retries each half recursively (floor: a single email that still overruns
     is logged loudly and its id routed to the dropped list).
  2. parse_emails deletes the dropped ids from processed_emails at end of run
     (via db.forget_processed_email_ids) so the next scan re-parses them.

source_email_num is 1-indexed within the batch; the merge offsets the second
half so the merged numbering still refers to the original batch positions.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import ClaudeParser, _BatchOverflow


def _make_parser(**kw):
    return ClaudeParser(model='claude-sonnet-4-6', **kw)


def _empty():
    return {k: [] for k in ClaudeParser._BATCH_LIST_KEYS}


# ---------------------------------------------------------------------------
# Split-retry: a max_tokens batch splits until each half parses.
# ---------------------------------------------------------------------------
def test_max_tokens_batch_splits_and_both_halves_parse(monkeypatch):
    """A 4-email batch overflows as a whole; each 2-email half parses. Every
    email's event survives (nothing dropped) and source_email_num is remapped
    to the original batch position so gmail-id stitching stays correct."""
    p = _make_parser()
    p._dropped_email_ids = []

    def fake_single(emails):
        # Overflow when the batch is "too big" (> 2 emails); otherwise return
        # one event per email keyed by its 1-based position in THIS sublist.
        if len(emails) > 2:
            raise _BatchOverflow()
        out = _empty()
        for i, em in enumerate(emails, 1):
            out['events'].append({'title': em['subject'], 'source_email_num': i})
        return out

    monkeypatch.setattr(p, '_parse_batch_single', fake_single)
    batch = [{'id': f'm{i}', 'subject': f'S{i}'} for i in range(1, 5)]
    result = p._parse_batch(batch)

    titles = [e['title'] for e in result['events']]
    assert titles == ['S1', 'S2', 'S3', 'S4'], 'an email vanished on split'
    # Remapped numbering points back to original batch positions 1..4.
    nums = sorted(e['source_email_num'] for e in result['events'])
    assert nums == [1, 2, 3, 4]
    assert p._dropped_email_ids == []


def test_odd_sized_batch_splits_cleanly(monkeypatch):
    """A 3-email batch: split 1+2. The second-half number offsets by 1 so the
    merged events map to positions 1,2,3."""
    p = _make_parser()
    p._dropped_email_ids = []

    def fake_single(emails):
        if len(emails) > 1:
            raise _BatchOverflow()
        return {**_empty(), 'events': [{'title': emails[0]['subject'],
                                        'source_email_num': 1}]}

    monkeypatch.setattr(p, '_parse_batch_single', fake_single)
    batch = [{'id': f'm{i}', 'subject': f'S{i}'} for i in range(1, 4)]
    result = p._parse_batch(batch)
    assert [e['title'] for e in result['events']] == ['S1', 'S2', 'S3']
    assert sorted(e['source_email_num'] for e in result['events']) == [1, 2, 3]


def test_single_email_overflow_routed_to_dropped(monkeypatch):
    """A single email that STILL overruns can't split — its id is recorded on
    _dropped_email_ids and an empty result returned (never silently kept)."""
    p = _make_parser()
    p._dropped_email_ids = []

    def always_overflow(emails):
        raise _BatchOverflow()

    monkeypatch.setattr(p, '_parse_batch_single', always_overflow)
    result = p._parse_batch([{'id': 'huge', 'subject': 'War and Peace'}])
    assert all(result.get(k) == [] for k in ClaudeParser._BATCH_LIST_KEYS)
    assert p._dropped_email_ids == ['huge']


def test_partial_overflow_only_bad_half_email_dropped(monkeypatch):
    """4 emails; the split lands 'm4' alone and it still overflows while the
    other three parse. Only 'm4' is dropped; the rest survive."""
    p = _make_parser()
    p._dropped_email_ids = []

    def fake_single(emails):
        ids = {em['id'] for em in emails}
        # 'm4' is the poison email: any batch containing it overflows until it
        # is isolated to a 1-email sublist, which still overflows (its own
        # content is too big) and gets routed to the dropped list.
        if 'm4' in ids:
            raise _BatchOverflow()
        out = _empty()
        for i, em in enumerate(emails, 1):
            out['events'].append({'title': em['subject'], 'source_email_num': i})
        return out

    monkeypatch.setattr(p, '_parse_batch_single', fake_single)
    batch = [{'id': f'm{i}', 'subject': f'S{i}'} for i in range(1, 5)]
    result = p._parse_batch(batch)
    titles = sorted(e['title'] for e in result['events'])
    assert titles == ['S1', 'S2', 'S3'], 'good emails must survive the poison one'
    assert p._dropped_email_ids == ['m4']


# ---------------------------------------------------------------------------
# Normal path: no overflow -> byte-identical single-call behavior.
# ---------------------------------------------------------------------------
def test_normal_batch_calls_single_once_no_drops(monkeypatch):
    p = _make_parser()
    p._dropped_email_ids = []
    calls = []

    def fake_single(emails):
        calls.append(len(emails))
        return {**_empty(), 'events': [{'title': 'ok', 'source_email_num': 1}]}

    monkeypatch.setattr(p, '_parse_batch_single', fake_single)
    out = p._parse_batch([{'id': 'm1', 'subject': 'S1'}])
    assert calls == [1], 'no overflow must mean exactly one single-call, no split'
    assert out['events'] == [{'title': 'ok', 'source_email_num': 1}]
    assert p._dropped_email_ids == []


# ---------------------------------------------------------------------------
# End-to-end: parse_emails deletes dropped ids from processed_emails.
# ---------------------------------------------------------------------------
def test_parse_emails_forgets_dropped_processed_rows(monkeypatch):
    """After a run with a dropped id, parse_emails must delete that
    processed_emails dedup row so the next scan re-parses it."""
    from database import Database
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 't.db'))
        uid = db.create_user('drop@x.com', 'g-drop', 'Drop')
        # Seed processed_emails rows for two emails, as the scanner would.
        db.mark_email_processed('good1', 'ok', 's@ecfs.org', user_id=uid)
        db.mark_email_processed('bad1', 'heavy', 's@ecfs.org', user_id=uid)

        p = _make_parser(user_id=uid, db=db)

        # Stub _parse_batch to parse the good email and drop the bad one.
        def fake_batch(batch):
            for em in batch:
                if em['id'] == 'bad1':
                    p._dropped_email_ids.append('bad1')
            return {**_empty(), 'events': []}

        monkeypatch.setattr(p, '_parse_batch', fake_batch)

        p.parse_emails([
            {'id': 'good1', 'subject': 'ok', 'sender': 's@ecfs.org', 'body': 'x'},
            {'id': 'bad1', 'subject': 'heavy', 'sender': 's@ecfs.org', 'body': 'x'},
        ])

        with db._connection() as c:
            remaining = {r[0] for r in c.execute(
                "SELECT email_id FROM processed_emails WHERE user_id=?",
                (uid,)).fetchall()}
        # bad1's dedup row is gone (re-parses next scan); good1 stays.
        assert 'bad1' not in remaining
        assert 'good1' in remaining
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_parse_emails_no_drops_touches_nothing(monkeypatch):
    """A clean run deletes no processed_emails rows."""
    from database import Database
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 't.db'))
        uid = db.create_user('clean@x.com', 'g-clean', 'Clean')
        db.mark_email_processed('m1', 'ok', 's@ecfs.org', user_id=uid)
        p = _make_parser(user_id=uid, db=db)
        monkeypatch.setattr(p, '_parse_batch', lambda batch: {**_empty()})
        p.parse_emails([{'id': 'm1', 'subject': 'ok', 'sender': 's@ecfs.org',
                         'body': 'x'}])
        with db._connection() as c:
            n = c.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id=?",
                          (uid,)).fetchone()[0]
        assert n == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)
