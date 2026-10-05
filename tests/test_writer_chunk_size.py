"""One writer call stays the size that works (2026-10-04).

The 2026-10-03 change let the writer read whole school emails (20,000
characters each). A 40-email chunk became up to ~800k characters and the
4:30am ET pre-builds timed out. Chunks now close at 40 emails or a
character budget, and only shrink emails when the brief would need more
chunks than it allows, never below the old 2,500.
"""
import oneshot_digest as od


def _em(i, chars):
    return {'gmail_id': f'g{i}', 'subject': f'School news {i}',
            'sender': 'office@school.org', 'body': ('word ' * (chars // 5))}


def test_small_emails_stay_one_chunk_of_forty():
    emails = [_em(i, 1000) for i in range(40)]
    out, bounds = od.plan_writer_chunks(emails, 40)
    assert bounds == [(0, 40)]
    assert all('_writer_body_cap' not in em for em in out)


def test_long_emails_split_by_size_and_stay_whole():
    emails = [_em(i, 15000) for i in range(20)]
    out, bounds = od.plan_writer_chunks(emails, 40, budget=100000)
    assert len(bounds) > 1
    assert bounds[0][0] == 0 and bounds[-1][1] == 20
    for (a, b), (c, d) in zip(bounds, bounds[1:]):
        assert b == c
    for a, b in bounds:
        assert sum(od._writer_email_chars(em) for em in out[a:b]) <= 100000
    assert all('_writer_body_cap' not in em for em in out)
    # The prompt still carries the whole newsletter.
    prompt = od.build_oneshot_prompt(
        {'email': 'x@example.com', 'name': 'X'}, [], out[:1], '2026-10-04')
    assert prompt.count('word') >= 2900


def test_too_many_chunks_shrinks_longest_never_below_old_cap():
    emails = [_em(i, 20000) for i in range(160)]
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=100000)
    assert len(bounds) <= 8
    caps = {em.get('_writer_body_cap') for em in out}
    assert caps and min(c for c in caps if c) >= 2500
    assert sum(b - a for a, b in bounds) == 160


def test_prompt_honours_per_email_cap():
    em = dict(_em(1, 20000), _writer_body_cap=2500)
    prompt = od.build_oneshot_prompt(
        {'email': 'x@example.com', 'name': 'X'}, [], [em], '2026-10-04')
    assert prompt.count('word') < 700


def test_brief_gathered_splits_a_big_window(monkeypatch):
    seen = []

    def fake_chunk(user, children, emails, *a, **k):
        seen.append(len(emails))
        return {'events': [], 'action_items': [], 'summary': ''}

    monkeypatch.setattr(od, '_brief_chunk', fake_chunk)
    monkeypatch.setattr(od, '_writer_source_emails', lambda e, *a: e)
    monkeypatch.setattr(od, '_stamp_calendar_facts', lambda e, *a: e)
    emails = [_em(i, 15000) for i in range(30)]
    od._brief_gathered({'email': 'x@example.com'}, [], emails,
                       '2026-10-04', None, 'm', 1, chunk_size=40,
                       one_brain=True, require_all=True)
    assert sum(seen) == 30 and len(seen) > 1 and max(seen) < 30


def test_a_plan_that_cannot_be_bounded_fails_instead_of_calling_by_count(monkeypatch):
    # Astra's review (2026-10-04), finding 1: the last resort split by count
    # alone, which could rebuild the very oversized call the planner exists
    # to prevent. A plan that cannot be bounded is a bounded failure.
    def boom(*a, **k):
        raise ValueError('no plan')
    monkeypatch.setattr(od, '_pack_bounds', boom)
    emails = [_em(i, 15000) for i in range(30)]
    import pytest
    with pytest.raises(RuntimeError):
        od.plan_writer_chunks(emails, 40, budget=100000)


def test_the_plan_remembers_how_it_treated_the_emails():
    emails = [_em(i, 20000) for i in range(160)]
    od.plan_writer_chunks(emails, 40, max_chunks=8, budget=100000, caller='t')
    plan = od.writer_plan_summary()
    assert plan['caller'] == 't' and plan['emails_in'] == 160
    assert plan['emails_read'] == 160 and plan['dropped'] == 0
    assert plan['shortened'] > 0 and plan['chunks'] <= 8
    assert plan['body_cap'] < od.MAX_BODY_CHARS


def test_brief_gathered_stamps_the_plan_on_the_letter(monkeypatch):
    def fake_chunk(user, children, emails, *a, **k):
        return {'events': [], 'action_items': [], 'summary': ''}
    monkeypatch.setattr(od, '_brief_chunk', fake_chunk)
    monkeypatch.setattr(od, '_writer_source_emails', lambda e, *a: e)
    monkeypatch.setattr(od, '_stamp_calendar_facts', lambda e, *a: e)
    emails = [_em(i, 15000) for i in range(30)]
    parsed = od._brief_gathered({'email': 'x@example.com'}, [], emails,
                                '2026-10-04', None, 'm', 1, chunk_size=40,
                                one_brain=True, require_all=True)
    plan = parsed.get('_writer_plan')
    assert plan and plan['emails_in'] == 30 and plan['chunks'] > 1


def test_the_plan_is_written_as_a_quality_event(temp_db):
    uid = temp_db.create_user(email='p@example.com', google_id='g-p')
    ok = od.record_writer_plan(temp_db, uid, {'_writer_plan': {
        'emails_in': 50, 'emails_read': 48, 'dropped': 2, 'shortened': 0,
        'chunks': 2, 'body_cap': od.MAX_BODY_CHARS}})
    assert ok
    with temp_db._connection() as conn:
        rows = conn.execute("SELECT kind, detail FROM digest_quality_events "
                            "WHERE kind = 'writer_plan'").fetchall()
    assert len(rows) == 1 and '"dropped": 2' in rows[0][1]
    assert od.record_writer_plan(temp_db, uid, {}) is False
