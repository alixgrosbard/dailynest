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
