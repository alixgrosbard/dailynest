"""Classroom delivery receipts coexist with exact saved-source identities."""
from classroom_opening import receipt_marker
from tests.test_database_dual import db, _make_user


def test_classroom_receipt_preserves_saved_originals(db, monkeypatch):
    monkeypatch.setenv('NATIVE_SOURCE_RETENTION_ENABLED', '1')
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner = _make_user(db)
    for child in ('Sam',):
        db.add_pending_event(
            'pictures-' + child, child + ' Picture Day', '2099-09-18 09:00:00',
            user_id=owner, child_name=child,
            source_email_id='school-original', source_mailbox_user_id=owner)
    db.save_native_source(owner, 'school-original', owner, 'Class news',
                          'Teacher', 'Picture Day original', '', False)
    db.save_submitted_source(owner, 'fwd-original', owner,
                             'Forwarded news', 'Teacher', 'Forwarded original')
    key = 'c' * 64
    db.log_digest(1, 2, '<html>' + receipt_marker(key) + '</html>', user_id=owner)
    assert db.get_classroom_opening_receipts(owner, [key]) == {key}
    assert db.get_native_source(owner, 'school-original', owner)['body'] == 'Picture Day original'
    assert db.get_submitted_source(owner, 'fwd-original')['body'] == 'Forwarded original'
    rows = [db.get_pending_event("pictures-" + child) for child in ("Sam",)]
    assert {r['child_name'] for r in rows if r['title'].endswith('Picture Day')} == {'Sam'}
