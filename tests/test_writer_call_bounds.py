"""Every writer call stays inside the budget, whatever the window holds
(2026-10-04, review of PR #581).

Four holes, each a way a letter could still fail or stall after whole
emails (20,000 characters) were let in: attachment text rode outside the
trimming ladder and the floor fell back to 40-a-call by count; the first
letters' second read never used the planner; a "prompt is too long" 400
failed the letter closed; the deep scan and the non-one-brain daily path
sent unplanned calls.
"""
import json
import os
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od  # noqa: E402
import first_letter_read as flr  # noqa: E402
import attachment_text  # noqa: E402

BUDGET = 100000
KIDS = [{'name': 'Lucie', 'school': 'PS 87'}, {'name': 'Jack'}]


def _em(i, chars, pdf=0, subject=None):
    body = 'word ' * (chars // 5)
    if pdf:
        body += ('\n\n' + attachment_text.PDF_MARKER + '\n'
                 + 'date ' * (pdf // 5))
    return {'gmail_id': f'g{i}', 'subject': subject or f'School news {i}',
            'sender': 'office@school.org', 'date': '2026-10-01',
            'body': body}


def _chunk_chars(out, bounds):
    return [sum(od._writer_email_chars(em) for em in out[a:b])
            for a, b in bounds]


# ------------------------------------------------- 1. budget and attachments

def test_attachment_text_counts_and_shrinks_with_the_prose():
    em = _em(1, 20000, pdf=30000)
    full = od._writer_email_chars(em)
    assert full > 45000
    assert od._writer_email_chars(em, 5000, 8000) < 14000
    stamped = od._stamp_writer_caps([em], 5000, 8000)[0]
    assert stamped['_writer_body_cap'] == 5000
    assert stamped['_writer_attach_cap'] == 8000
    assert od._writer_email_chars(stamped) < 14000


def test_forty_whole_emails_with_pdfs_never_make_one_oversize_call():
    emails = [_em(i, 20000, pdf=30000) for i in range(40)]
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=BUDGET, children=KIDS)
    assert 1 < len(bounds) <= 8
    assert all(c <= BUDGET for c in _chunk_chars(out, bounds))
    assert sum(b - a for a, b in bounds) == 40 == len(out)
    assert all(em.get('_writer_attach_cap') for em in out)


def test_three_hundred_twenty_emails_with_pdfs_keep_both_bounds(capsys):
    emails = [_em(i, 20000, pdf=30000) for i in range(320)]
    emails[300]['subject'] = "Lucie's class trip"
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=BUDGET, children=KIDS,
                                        caller='t')
    assert len(bounds) <= 8
    assert all(c <= BUDGET for c in _chunk_chars(out, bounds))
    assert sum(b - a for a, b in bounds) == len(out) < 320
    # The floor is never crossed and the kid-relevant mail is kept.
    assert min(em['_writer_body_cap'] for em in out) >= 2500
    assert min(em['_writer_attach_cap'] for em in out) >= 4000
    assert any(em['subject'] == "Lucie's class trip" for em in out)
    log = capsys.readouterr().out
    assert '[oneshot] brief capped caller=t emails=320' in log
    assert f'dropped={320 - len(out)}' in log


def test_prompt_honours_the_attachment_cap():
    em = dict(_em(1, 1000, pdf=30000), _writer_attach_cap=4000)
    prompt = od.build_oneshot_prompt(
        {'email': 'x@example.com', 'name': 'X'}, [], [em], '2026-10-04')
    assert prompt.count('date ') < 1000


def test_a_stamped_cap_is_a_ceiling_the_ladder_never_raises():
    em = dict(_em(1, 20000), _writer_body_cap=8000)
    assert od._writer_email_chars(em, 20000) < 8300
    assert od._writer_email_chars(em, 2500) < 2800
    out = od._stamp_writer_caps([em], od.MAX_BODY_CHARS,
                                od.ATTACHMENT_BODY_CHARS)
    assert out[0]['_writer_body_cap'] == 8000


def test_plan_failure_still_bounds_every_call(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('ranking broke')
    monkeypatch.setattr(od, '_brief_relevance_order', boom)
    emails = [_em(i, 20000, pdf=30000) for i in range(320)]
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=BUDGET)
    # The ranking is what broke: the call limit and the budget both hold,
    # and the emails dropped are the ones at the end of the list.
    assert len(bounds) <= 8
    assert all(c <= BUDGET for c in _chunk_chars(out, bounds))
    assert sum(b - a for a, b in bounds) == len(out) < 320
    assert [em['gmail_id'] for em in out] == [f'g{i}' for i in range(len(out))]


def test_existing_shape_unchanged_small_window():
    emails = [_em(i, 1000) for i in range(12)]
    out, bounds = od.plan_writer_chunks(emails, 40, budget=BUDGET)
    assert bounds == [(0, 12)]
    assert out == emails


# ------------------------------------------------- 2. the second read

class _Reader:
    def __init__(self):
        self.prompts = []
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        return types.SimpleNamespace(
            content=[types.SimpleNamespace(text=json.dumps({}))])


def test_second_read_takes_small_bites_inside_the_budget(monkeypatch):
    monkeypatch.delenv('FIRST_LETTERS_SECOND_READ', raising=False)
    emails = [_em(i, 20000) for i in range(160)]
    client = _Reader()
    letter = {'events': [], 'action_items': []}
    flr.second_read(None, letter, emails, KIDS, '2026-10-04', user_id='u1',
                    user_email='new@example.com', client=client,
                    model='reader-x', claim=1)
    assert 1 < len(client.prompts) <= flr.MAX_EMAILS // flr.CHUNK
    for prompt in client.prompts:
        assert len(prompt) <= BUDGET + 20000
        assert prompt.count('--- EMAIL ') <= flr.CHUNK
    assert sum(p.count('--- EMAIL ') for p in client.prompts) == 160


def test_second_read_body_cap_is_eight_thousand():
    assert flr.CHUNK == 20 and flr.BODY_CHARS == 8000
    block = flr.email_blocks([_em(1, 20000)])
    assert len(block) < 8400


def test_second_read_chunks_come_from_the_writer_planner(monkeypatch):
    seen = {}
    real = od.plan_writer_chunks

    def spy(emails, n, **kw):
        seen['n'] = n
        seen['kw'] = kw
        return real(emails, n, **kw)
    monkeypatch.setattr(od, 'plan_writer_chunks', spy)
    chunks = flr.plan_chunks([_em(i, 100) for i in range(30)], KIDS)
    assert seen['n'] == flr.CHUNK and seen['kw']['max_chunks'] == 8
    assert [len(c) for c in chunks] == [20, 10]


def test_second_read_never_slices_by_count_when_planning_fails(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('no plan')
    monkeypatch.setattr(od, 'plan_writer_chunks', boom)
    assert flr.plan_chunks([_em(i, 20000) for i in range(60)], KIDS) == []


def test_second_read_skips_its_calls_when_planning_fails(monkeypatch):
    monkeypatch.delenv('FIRST_LETTERS_SECOND_READ', raising=False)

    def boom(*a, **k):
        raise RuntimeError('no plan')
    monkeypatch.setattr(od, 'plan_writer_chunks', boom)
    client = _Reader()
    letter = {'events': [], 'action_items': []}
    out = flr.second_read(None, letter, [_em(i, 20000) for i in range(60)],
                          KIDS, '2026-10-04', user_id='u1',
                          user_email='new@example.com', client=client,
                          model='reader-x', claim=1)
    assert client.prompts == []
    assert out is letter and '_second_read' not in letter


# ------------------------------------------------- 3. prompt too long

class BadRequestError(Exception):
    status_code = 400


def _resp(text):
    block = MagicMock()
    block.text = text
    r = MagicMock()
    r.content = [block]
    r.usage.input_tokens = 1
    r.usage.output_tokens = 1
    return r


def _json(events):
    return json.dumps({'summary': '', 'events': events, 'action_items': []})


def test_prompt_too_long_is_recognised_across_vendors():
    assert od._is_prompt_too_long(BadRequestError(
        'prompt is too long: 250000 tokens > 200000 maximum'))
    assert od._is_prompt_too_long(BadRequestError(
        'input length and max_tokens exceed context limit: 199000 + 4000'))
    assert od._is_prompt_too_long(BadRequestError(
        "This model's maximum prompt length is 131072 but the request "
        'contains 140000 tokens'))
    assert od._is_prompt_too_long(BadRequestError(
        "This model's maximum context length is 128000 tokens."))
    assert not od._is_prompt_too_long(BadRequestError('invalid api key'))
    assert not od._is_prompt_too_long(RuntimeError(
        'prompt is too long'))  # not a 400


def test_too_long_chunk_splits_once_and_merges():
    client = MagicMock()
    client.messages.create.side_effect = [
        BadRequestError('prompt is too long: 250000 tokens > 200000 maximum'),
        _resp(_json([{'title': 'Picture day', 'date': '2026-10-10'}])),
        _resp(_json([{'title': 'Book fair', 'date': '2026-10-12'}])),
    ]
    emails = [_em(i, 200) for i in range(4)]
    parsed = od._brief_gathered(
        {'email': 'x@example.com', 'name': 'X'}, KIDS, emails, '2026-10-04',
        client, 'm', 'u1', caller='t', one_brain=False, chunk_size=40,
        require_all=True)
    assert client.messages.create.call_count == 3
    titles = sorted(e['title'] for e in parsed['events'])
    assert titles == ['Book fair', 'Picture day']


def test_too_long_chunk_is_not_a_retry_tree():
    client = MagicMock()
    client.messages.create.side_effect = [
        BadRequestError('prompt is too long'),
        BadRequestError('prompt is too long'),
    ]
    emails = [_em(i, 200) for i in range(4)]
    with pytest.raises(Exception):
        od._brief_gathered(
            {'email': 'x@example.com', 'name': 'X'}, KIDS, emails,
            '2026-10-04', client, 'm', 'u1', caller='t', one_brain=False,
            chunk_size=40, require_all=True)
    assert client.messages.create.call_count == 2


def test_too_long_daily_brief_retries_once_lean():
    client = MagicMock()
    client.messages.create.side_effect = [
        BadRequestError('prompt is too long: 250000 tokens > 200000 maximum'),
        _resp(_json([])),
    ]
    emails = [_em(i, 3000) for i in range(80)]
    parsed, _resp_, data, used = od._brief_daily(
        {'email': 'x@example.com', 'display_name': 'X'}, KIDS, emails,
        '2026-10-04', client, 'm', 'u1', '', 'test.brief', one_brain=False)
    assert used is True and parsed.get('_lean_fallback') is True
    assert client.messages.create.call_count == 2
    first = client.messages.create.call_args_list[0].kwargs['messages'][0]['content']
    second = client.messages.create.call_args_list[1].kwargs['messages'][0]['content']
    assert len(second) < len(first)


# ------------------------------------------------- 4. the unplanned paths

def test_deep_scan_goes_through_the_planner(monkeypatch):
    from tests.test_oneshot_engine import _oneshot_db
    db = _oneshot_db()
    db.claim_code_test_send.return_value = True
    emails = [_em(i, 15000, subject=f"Lucie's PS 87 note {i}")
              for i in range(30)]
    monkeypatch.setattr(od, 'gather_may1_emails', lambda *a, **k: emails)
    monkeypatch.setattr(od, 'look_for_school_calendars',
                        lambda *a, **k: None)
    seen = []

    def fake_chunk(user, children, chunk, *a, **k):
        seen.append(chunk)
        return {'summary': '', 'events': [], 'action_items': []}
    with patch.object(od, '_brief_chunk', side_effect=fake_chunk):
        parsed = od.run_oneshot_deep_scan(
            db, 'u1', client=MagicMock(), persist=False, as_of='2026-10-04',
            force=True, check=False)
    assert parsed.get('error') is None
    assert len(seen) > 1
    assert sum(len(c) for c in seen) == 30
    for chunk in seen:
        assert sum(od._writer_email_chars(em) for em in chunk) <= BUDGET


def test_non_one_brain_daily_window_over_budget_is_batched(monkeypatch):
    from tests.test_oneshot_engine import _oneshot_db
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    db = _oneshot_db(email='beckykatzdavis@gmail.com')
    client = MagicMock()
    client.messages.create.return_value = _resp(_json([]))
    emails = [_em(i, 15000) for i in range(12)]
    assert od.writer_window_chars(emails) > od._writer_chunk_chars()
    out = od.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=emails, persist=False,
        check=False, as_of='2026-10-04')
    assert 'error' not in out
    assert client.messages.create.call_count > 1
    for call in client.messages.create.call_args_list:
        assert len(call.kwargs['messages'][0]['content']) <= BUDGET + 30000


def test_non_one_brain_small_window_still_one_call(monkeypatch):
    from tests.test_oneshot_engine import _oneshot_db
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    db = _oneshot_db(email='beckykatzdavis@gmail.com')
    client = MagicMock()
    client.messages.create.return_value = _resp(_json([]))
    emails = [_em(i, 1000) for i in range(12)]
    out = od.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=emails, persist=False,
        check=False, as_of='2026-10-04')
    assert 'error' not in out
    assert client.messages.create.call_count == 1


# ------------------------------------------------- review follow-ups

def _pdf_calendar_email(i):
    return {'gmail_id': f'pdf{i}', 'sender': 'office@packer.edu',
            'subject': f'Packer+ update {i}', 'date': '2026-10-01',
            'body': ('Log in to Packer+ to view the latest documents. '
                     * 40 + '\n\n' + attachment_text.PDF_MARKER + '\n'
                     + 'Year at a Glance 2026-27. No school Oct 12. '
                       'Parent conferences Nov 5. Winter break Dec 21. '
                     * 400)}


def test_attachment_text_is_scored_and_a_pdf_outranks_zero():
    em = _pdf_calendar_email(1)
    assert od._kid_relevance_score(em, {'lucie'}, set()) >= 4
    plain = {'subject': 'Hello', 'body': 'Log in to view.'}
    assert od._kid_relevance_score(plain, {'lucie'}, set()) == 0


def test_overflow_drop_keeps_the_pdf_calendars():
    """Reviewer repro: 20 PDF-calendar emails + 300 kid-mentioning
    newsletters used to drop all 20 PDFs, because the scorer never read
    past the login prose."""
    newsletters = [dict(_em(i, 20000), subject=f'Newsletter {i}',
                        body=f'Lucie had a great week. ' + 'word ' * 4000)
                   for i in range(300)]
    pdfs = [_pdf_calendar_email(i) for i in range(20)]
    emails = newsletters + pdfs
    out, bounds = od.plan_writer_chunks(emails, 40, max_chunks=8,
                                        budget=BUDGET, children=KIDS)
    assert len(out) < 320 and len(bounds) <= 8
    kept = {em['gmail_id'] for em in out}
    assert all(f'pdf{i}' in kept for i in range(20))
    assert all(c <= BUDGET for c in _chunk_chars(out, bounds))


def _pr581_plan(emails, n, limit, budget):
    """PR #581's planner, as merged (e18cfcc): prose ladder only, by-count
    floor, no relevance search."""
    for cap in od._WRITER_BODY_CAP_STEPS:
        sizes = [od._writer_email_chars(em, cap) for em in emails]
        bounds = od._pack_bounds(sizes, n, budget)
        if len(bounds) <= limit or cap == od._WRITER_BODY_CAP_STEPS[-1]:
            break
    if len(bounds) > limit:
        bounds = [(i, min(i + n, len(emails))) for i in range(0, len(emails), n)]
    if cap < od.MAX_BODY_CHARS:
        emails = [dict(em, _writer_body_cap=cap) for em in emails]
    return emails, bounds


@pytest.mark.parametrize('count,chars', [(120, 20000), (60, 8000), (25, 5000)])
def test_an_ordinary_day_plans_exactly_as_pr_581_did(count, chars, capsys):
    emails = [_em(i, chars) for i in range(count)]
    want = _pr581_plan(list(emails), 40, 8, BUDGET)
    got = od.plan_writer_chunks(emails, 40, max_chunks=8, budget=BUDGET,
                                children=KIDS)
    assert got[1] == want[1]
    assert got[0] == want[0]
    assert all('_writer_attach_cap' not in em for em in got[0])
    assert 'brief capped' not in capsys.readouterr().out


def test_supplement_dropped_by_the_planner_is_counted(monkeypatch):
    seen = []

    def fake_chunk(user, children, emails, *a, **k):
        seen.append(len(emails))
        return {'summary': '', 'events': [], 'action_items': []}
    monkeypatch.setattr(od, '_brief_chunk', fake_chunk)
    monkeypatch.setattr(od, '_writer_source_emails', lambda e, *a: e)
    monkeypatch.setattr(od, '_stamp_calendar_facts', lambda e, *a: e)
    monkeypatch.setattr(od, '_writer_chunk_chars', lambda: 20000)
    monkeypatch.setattr(od, '_max_brief_chunks', lambda: 2)
    regular = [dict(_em(i, 20000), subject=f"Lucie's note {i}")
               for i in range(20)]
    supplements = [dict(_em(100 + i, 20000), _sunday_handled_supplement=True)
                   for i in range(10)]
    parsed = od._brief_gathered(
        {'email': 'x@example.com'}, KIDS, regular + supplements,
        '2026-10-04', None, 'm', 1, chunk_size=40, one_brain=True,
        require_all=True)
    assert parsed['_already_handled_coverage']['reason'] == 'writer_input_cap'
    assert parsed['_already_handled_coverage']['cap'] < 10
