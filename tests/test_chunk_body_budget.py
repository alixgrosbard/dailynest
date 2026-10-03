"""A whole-email read needs a budget (staff review of PR #578, 2026-10-03).

MAX_BODY_CHARS is 12,000, so 40 long newsletters could be ~480k characters
in one writer call. Every writer call now has a character budget cut
longest-first, chunks close on count OR characters, and a "prompt is too
long" 400 shrinks the ask instead of failing the letter closed."""
import copy
import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od


def _em(n, size, tail=''):
    return {'gmail_id': f'g{n}', 'subject': f'Mail {n}', 'sender': 'a@b.c',
            'date': '2026-09-01', 'body': 'x' * size + tail}


# ---- fit_emails_to_budget ------------------------------------------------

def test_fit_cuts_the_longest_first_and_leaves_short_mail_alone():
    emails = [_em(0, 100), _em(1, 9000), _em(2, 5000), _em(3, 200)]
    out = od.fit_emails_to_budget(emails, budget=10000, floor=1000)
    lens = [len(e['body']) for e in out]
    assert lens[0] == 100 and lens[3] == 200          # short mail untouched
    assert sum(lens) <= 10000
    assert lens[1] <= lens[2] + 1 or lens[1] == lens[2]  # common cap
    assert out[1]['body'].endswith('[truncated]')
    assert out[2]['body'].endswith('[truncated]') or lens[2] == 5000


def test_fit_never_cuts_below_the_floor():
    emails = [_em(i, 9000) for i in range(10)]
    out = od.fit_emails_to_budget(emails, budget=5000, floor=2000)
    assert all(len(e['body']) >= 1990 for e in out)   # floor, marker slack
    assert all(len(e['body']) <= 2000 for e in out)
    assert sum(len(e['body']) for e in out) > 5000    # cannot reach budget


def test_fit_does_nothing_and_logs_nothing_when_under_budget(capsys):
    emails = [_em(0, 100), _em(1, 200)]
    out = od.fit_emails_to_budget(emails, budget=10000)
    assert [e['body'] for e in out] == [e['body'] for e in emails]
    assert 'chunk budget' not in capsys.readouterr().out


def test_fit_logs_one_line_when_it_trims(capsys):
    od.fit_emails_to_budget([_em(0, 9000), _em(1, 9000)],
                            budget=8000, floor=1000)
    line = [ln for ln in capsys.readouterr().out.splitlines()
            if '[oneshot] chunk budget' in ln]
    assert len(line) == 1
    assert 'emails=2' in line[0] and 'chars_before=18000' in line[0]
    assert 'trimmed=2' in line[0]


def test_fit_does_not_mutate_its_inputs():
    emails = [_em(0, 9000), _em(1, 9000)]
    snapshot = copy.deepcopy(emails)
    out = od.fit_emails_to_budget(emails, budget=6000, floor=1000)
    assert emails == snapshot
    assert out[0] is not emails[0]
    # An untouched email is a copy too.
    small = [_em(0, 10)]
    assert od.fit_emails_to_budget(small, budget=100)[0] is not small[0]


def test_fit_cuts_attachment_prose_before_the_pdf_block():
    pdf = od._PDF_MARKER + '\nFirst day of school Tuesday September 8 2026\n'
    em = {'gmail_id': 'g1', 'subject': 'Calendar', 'sender': 'a@b.c',
          'date': '', 'body': 'Log in to see it. ' * 400 + '\n\n' + pdf}
    out = od.fit_emails_to_budget([em], budget=3000, floor=500)
    body = out[0]['body']
    assert 'First day of school Tuesday September 8 2026' in body
    assert od._PDF_MARKER in body
    assert '[truncated]' in body
    assert len(body) <= 3000


def test_fit_cuts_the_pdf_only_once_the_prose_is_at_the_floor():
    pdf = od._PDF_MARKER + '\n' + ('Row of calendar dates. ' * 300)
    em = {'gmail_id': 'g1', 'subject': 'Calendar', 'sender': 'a@b.c',
          'date': '', 'body': 'Prose. ' * 600 + '\n\n' + pdf}
    out = od.fit_emails_to_budget([em], budget=2500, floor=500)
    prose, block = od.attachment_text.split_attachment(out[0]['body'])
    assert len(prose.strip()) <= 500
    assert len(block) < len(pdf)


# ---- plan_chunks ---------------------------------------------------------

def test_plan_chunks_closes_on_count():
    emails = [_em(i, 10) for i in range(7)]
    assert od.plan_chunks(emails, 3, budget=10**9) == [(0, 3), (3, 6), (6, 7)]


def test_plan_chunks_closes_on_budget_and_keeps_order():
    emails = [_em(i, 400) for i in range(6)]
    slices = od.plan_chunks(emails, 40, budget=1000)
    assert slices == [(0, 2), (2, 4), (4, 6)]
    covered = [i for lo, hi in slices for i in range(lo, hi)]
    assert covered == list(range(6))


def test_plan_chunks_gives_an_oversize_email_its_own_chunk():
    emails = [_em(0, 100), _em(1, 5000), _em(2, 100)]
    assert od.plan_chunks(emails, 40, budget=1000) == [(0, 1), (1, 2), (2, 3)]


def test_plan_chunks_empty_and_single():
    assert od.plan_chunks([], 3) == []
    assert od.plan_chunks([_em(0, 10)], 3) == [(0, 1)]


# ---- _is_prompt_too_long -------------------------------------------------

class BadRequestError(Exception):
    pass


class APITimeoutError(Exception):
    pass


@pytest.mark.parametrize('msg', [
    'prompt is too long: 250000 tokens > 200000 maximum',
    'This model\'s maximum context length is 131072 tokens',
    'Input is too long for requested model',
    'max_tokens must be less than the context window',
    'request exceeds the 200000 token limit',
])
def test_prompt_too_long_is_recognised(msg):
    assert od._is_prompt_too_long(BadRequestError(msg)) is True


def test_prompt_too_long_ignores_everything_else():
    assert od._is_prompt_too_long(BadRequestError('invalid api key')) is False
    assert od._is_prompt_too_long(APITimeoutError('prompt is too long')) is False
    assert od._is_prompt_too_long(ValueError('too long')) is False
    assert od._is_prompt_too_long(BadRequestError(
        'exceeds the rate limit')) is False
    e = Exception('prompt is too long')
    e.status_code = 400
    assert od._is_prompt_too_long(e) is True


# ---- the chunked path ----------------------------------------------------

def _resp(text):
    block = MagicMock()
    block.text = text
    r = MagicMock()
    r.content = [block]
    r.usage.input_tokens = 1
    r.usage.output_tokens = 1
    return r


EMPTY = json.dumps({'summary': '', 'events': [], 'action_items': []})
USER = {'email': 'alix@example.com', 'name': 'Alix'}


def test_brief_gathered_reads_every_email_of_a_long_body_day():
    client = MagicMock()
    client.messages.create.return_value = _resp(EMPTY)
    emails = [dict(_em(i, 0), body=f'Newsletter {i}. ' + 'w ' * 5400)
              for i in range(12)]            # 12 x ~10.8k = ~130k chars
    od._brief_gathered(
        USER, [{'name': 'Jack'}], emails, '2026-09-02', client, 'm', 'u1',
        caller='t', one_brain=True, chunk_size=40, require_all=True)
    prompts = ' '.join(json.dumps(c.kwargs.get('messages') or c.kwargs)
                       for c in client.messages.create.call_args_list)
    assert all(f'Newsletter {i}.' in prompts for i in range(12))


def test_brief_gathered_splits_on_budget_and_keeps_remember_once():
    client = MagicMock()
    client.messages.create.return_value = _resp(EMPTY)
    emails = [_em(i, 150000) for i in range(5)]   # 750k chars > 2 x budget
    remember = 'STORED ROWS (carry these):\n- Mattheo birthday party Sep 12\n\n'
    od._brief_gathered(
        USER, [{'name': 'Jack'}], emails, '2026-09-02', client, 'm', 'u1',
        remember_block=remember, caller='t', one_brain=True,
        chunk_size=40, require_all=True)
    prompts = [json.dumps(c.kwargs.get('messages') or c.kwargs)
               for c in client.messages.create.call_args_list]
    # Chunks run in parallel, so call order is not chunk order: exactly
    # one prompt carries the memory, and it is not the continuation.
    assert len(prompts) == 3
    with_memory = [p for p in prompts if 'Mattheo birthday party' in p]
    assert len(with_memory) == 1
    assert 'CONTINUATION CHUNK' not in with_memory[0]
    assert sum('CONTINUATION CHUNK' in p for p in prompts) == 2


def test_a_prompt_too_long_chunk_is_halved_not_failed():
    calls = []

    def fake_chunk(user, children, source, *a, **k):
        calls.append(len(source))
        if len(source) > 2:
            raise BadRequestError('prompt is too long: 999999 tokens')
        return {'summary': '', 'events': [], 'action_items': []}

    with patch.object(od, '_brief_chunk', side_effect=fake_chunk), \
         patch.object(od, '_union_parsed', side_effect=lambda c, **k: c):
        out = od._brief_gathered(
            USER, [{'name': 'Jack'}], [_em(i, 10) for i in range(4)],
            '2026-09-02', MagicMock(), 'm', 'u1', caller='t',
            one_brain=True, chunk_size=40, require_all=True)
    assert calls == [4, 2, 2]
    assert len(out) == 2


def test_brief_daily_retries_lean_on_prompt_too_long(monkeypatch):
    monkeypatch.delenv('ONESHOT_LEAN_FALLBACK', raising=False)
    seq = [BadRequestError('prompt is too long'), _resp(EMPTY)]

    def fake_create(client, **kw):
        item = seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client = MagicMock()
    with patch.object(od, '_messages_create', side_effect=fake_create):
        parsed, resp, data, used_lean = od._brief_daily(
            USER, [{'name': 'Jack'}], [_em(0, 5000), _em(1, 5000)],
            '2026-09-02', client, 'm', 'u1', '', 't.brief', one_brain=False)
    assert used_lean is True


def test_brief_daily_does_not_retry_other_400s(monkeypatch):
    monkeypatch.delenv('ONESHOT_LEAN_FALLBACK', raising=False)
    with patch.object(od, '_messages_create',
                      side_effect=BadRequestError('invalid api key')):
        with pytest.raises(BadRequestError):
            od._brief_daily(
                USER, [{'name': 'Jack'}], [_em(0, 5000)], '2026-09-02',
                MagicMock(), 'm', 'u1', '', 't.brief', one_brain=False)


def test_brief_daily_fits_the_writer_source_to_the_budget():
    seen = {}

    def fake_build(user, children, source, *a, **k):
        seen['chars'] = od._total_body_chars(source)
        raise RuntimeError('stop here')

    emails = [_em(i, 12000) for i in range(4)]
    with patch.object(od, 'build_oneshot_prompt', side_effect=fake_build):
        with pytest.raises(RuntimeError):
            od._brief_daily(
                USER, [{'name': 'Jack'}], emails, '2026-09-02', MagicMock(),
                'm', 'u1', '', 't.brief', one_brain=False)
    assert seen['chars'] <= od.CHUNK_BODY_BUDGET_CHARS


# ---- the dispatcher ------------------------------------------------------

def test_a_thirty_email_day_of_long_newsletters_takes_the_chunked_path(
        monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': 'alixgrosbard@gmail.com', 'display_name': 'Alix'}
    db.get_user_children.return_value = [{'name': 'Jack'}]
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    long_day = [_em(i, 12000) for i in range(30)]       # 360k > 320k budget
    short_day = [_em(i, 100) for i in range(30)]
    parsed = {'summary': '', 'events': [], 'action_items': [],
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
              '_email_count': 30, '_model': 'm'}

    def run(emails):
        with patch.object(od, '_brief_gathered', return_value=parsed) as g, \
             patch.object(od, '_brief_daily',
                          return_value=(dict(parsed), None, {}, False)) as d:
            od.run_oneshot_digest(
                db, 'u1', client=MagicMock(), emails=emails, persist=False,
                as_of='2026-09-02', check=False)
        return g.called, d.called

    assert run(long_day) == (True, False)
    assert run(short_day) == (False, True)
