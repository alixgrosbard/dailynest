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


def _call_chars(out, bounds):
    return [sum(od._writer_email_chars(em) for em in out[a:b])
            for a, b in bounds]


def test_a_plan_that_cannot_be_bounded_still_gives_a_smaller_letter(
        monkeypatch, capsys):
    # Astra's review (2026-10-04), finding 1, then the follow-up: the last
    # resort used to split by count alone (an oversized call), and its
    # replacement raised and left the family with no letter. Now the floor
    # plan keeps BOTH bounds by leaving emails out, and says so.
    def boom(*a, **k):
        raise ValueError('no plan')
    monkeypatch.setattr(od, '_pack_bounds', boom)
    emails = [_em(i, 15000) for i in range(400)]
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=100000, caller='t')
    assert 0 < len(bounds) <= 8                     # the call limit holds
    assert len(out) < 400                           # a smaller letter
    assert sum(b - a for a, b in bounds) == len(out)
    assert max(b - a for a, b in bounds) <= 40
    assert all(c <= 100000 for c in _call_chars(out, bounds))
    plan = od.writer_plan_summary()
    assert plan['fallback'] == 'floor' and plan['emails_in'] == 400
    assert plan['dropped'] == 400 - len(out) > 0
    assert f'dropped={400 - len(out)}' in capsys.readouterr().out


def test_the_floor_plan_keeps_the_kid_relevant_mail(monkeypatch):
    monkeypatch.setattr(od, '_pack_bounds',
                        lambda *a, **k: (_ for _ in ()).throw(ValueError('x')))
    emails = [_em(i, 15000) for i in range(400)]
    emails[399]['subject'] = "Lucie's class trip"
    out, _bounds = od.plan_writer_chunks(
        emails, 40, max_chunks=8, budget=100000,
        children=[{'name': 'Lucie'}])
    assert any(em['subject'] == "Lucie's class trip" for em in out)


def test_normal_plan_fails_and_ranking_is_broken_drops_from_the_end(
        monkeypatch):
    monkeypatch.setattr(od, '_pack_bounds',
                        lambda *a, **k: (_ for _ in ()).throw(ValueError('x')))

    def boom(*a, **k):
        raise RuntimeError('ranking broke')
    monkeypatch.setattr(od, '_brief_relevance_order', boom)
    emails = [_em(i, 15000) for i in range(400)]
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=100000)
    assert 0 < len(bounds) <= 8 and len(out) < 400
    assert all(c <= 100000 for c in _call_chars(out, bounds))
    assert [em['gmail_id'] for em in out] == [f'g{i}' for i in range(len(out))]


def test_the_floor_plan_still_works_on_a_small_window(monkeypatch):
    monkeypatch.setattr(od, '_pack_bounds',
                        lambda *a, **k: (_ for _ in ()).throw(ValueError('x')))
    emails = [_em(i, 15000) for i in range(30)]
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=100000)
    assert len(out) == 30 and bounds == [(0, 30)]


def test_only_an_absurd_budget_raises(monkeypatch):
    monkeypatch.setattr(od, '_pack_bounds',
                        lambda *a, **k: (_ for _ in ()).throw(ValueError('x')))
    import pytest
    with pytest.raises(RuntimeError):
        od.plan_writer_chunks([_em(i, 15000) for i in range(30)], 40,
                              budget=100)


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
