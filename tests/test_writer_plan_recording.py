"""The writer's coverage numbers are recorded for the letters families
actually get (Astra's review follow-up, 2026-10-05).

`record_writer_plan` used to run only inside `persist_parsed`, which no
live one-brain letter goes through, so the morning report's "how much mail
did the writer read" line was empty for every real family. The single-call
brief produced no plan at all, `emails_in` was counted after
`cap_brief_emails` had already left emails out, and "shortened" counted
prose cuts only.
"""
import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import attachment_text  # noqa: E402
import oneshot_digest as od  # noqa: E402
from tests.test_one_brain_two_layer import (  # noqa: E402
    EMAILS, FOUNDER, HOMECOMING_EMAIL, _source_group, _writer_client)

KIDS = [{'name': 'Lucie', 'school': 'PS 87'}, {'name': 'Jack'}]


def _em(i, chars, pdf=0):
    body = 'word ' * (chars // 5)
    if pdf:
        body += ('\n\n' + attachment_text.PDF_MARKER + '\n'
                 + 'date ' * (pdf // 5))
    return {'gmail_id': f'g{i}', 'subject': f'School news {i}',
            'sender': 'office@school.org', 'date': '2026-10-01',
            'body': body}


def _plan_events(db):
    with db._connection() as conn:
        return [json.loads(r[0]) for r in conn.execute(
            "SELECT detail FROM digest_quality_events "
            "WHERE kind = 'writer_plan'").fetchall()]


@pytest.fixture
def one_brain(monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)


@pytest.fixture
def family(temp_db):
    uid = temp_db.create_user(email=FOUNDER, google_id='g-founder')
    temp_db.add_child(uid, 'Jack', school='PS 87', grade=1)
    temp_db.add_child(uid, 'Lucie', school='PS 87', grade=0)
    return temp_db, uid


def _writer():
    return _writer_client({
        'summary': 'Homecoming is coming up.', 'events': [],
        'action_items': [],
        'source_groups': [_source_group(HOMECOMING_EMAIL, events=[{
            'title': 'ECFS Homecoming', 'date': '2026-09-26',
            'time': '11:30 AM', 'child': 'Family',
            'description': 'Fieldston campus.', 'layer': 'must_know',
            'source_evidence': {'identity': 'Homecoming is Saturday',
                                'date': 'September 26',
                                'time': '11:30 AM'},
        }])],
    })


# ------------------------------------------------ 1. a live letter records

def test_a_live_one_brain_letter_records_its_plan_once(one_brain, family):
    db, uid = family
    out = od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=True, as_of='2026-08-29', check=False)
    assert 'error' not in out
    plans = _plan_events(db)
    assert len(plans) == 1
    plan = plans[0]
    assert plan['emails_in'] == 1 and plan['emails_read'] == 1
    assert plan['dropped'] == 0 and plan['chunks'] == 1
    # persist_parsed's own call on the same letter does not double-record.
    assert od.record_writer_plan(db, uid, out) is False
    assert len(_plan_events(db)) == 1


def test_a_preview_letter_records_nothing(one_brain, family):
    db, uid = family
    out = od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=False, as_of='2026-08-29', check=False)
    assert 'error' not in out and out.get('_writer_plan')
    assert _plan_events(db) == []


def test_a_strict_shadow_build_records_nothing(one_brain, family):
    db, uid = family
    od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=True, strict_shadow=True, as_of='2026-08-29', check=False)
    assert _plan_events(db) == []


def test_a_recording_error_never_breaks_the_letter(one_brain, family,
                                                   monkeypatch):
    db, uid = family

    def boom(*a, **k):
        raise RuntimeError('ledger down')
    monkeypatch.setattr(db, 'log_quality_event', boom)
    out = od.run_oneshot_digest(
        db, uid, client=_writer(), emails=[HOMECOMING_EMAIL],
        persist=True, as_of='2026-08-29', check=False)
    assert 'error' not in out and out['events']


def test_a_chunked_live_letter_records_the_chunked_plan(one_brain, family):
    db, uid = family
    emails = [dict(EMAILS[0], gmail_id=f'mail-{i}',
                   subject=f'Ordinary message {i}') for i in range(41)]
    # The same reply for every call: the two writer chunks run on threads
    # beside other model calls, so a fixed-length reply list ran out under
    # parallel test load.
    client = MagicMock()
    client.messages.create.return_value = (
        _writer().messages.create.return_value)
    od.run_oneshot_digest(db, uid, client=client, emails=emails,
                          persist=True, as_of='2026-08-29', check=False)
    plan = _plan_events(db)[0]
    assert plan['emails_in'] == 41 and plan['chunks'] == 2


# ------------------------------------------------ the single-call path

def test_the_single_call_brief_carries_a_plan():
    client = _writer()
    user = {'email': FOUNDER, 'display_name': 'Alix'}
    parsed, _resp, _data, _lean = od._brief_daily(
        user, KIDS, [HOMECOMING_EMAIL], '2026-08-29', client, 'm', 'u1',
        '', 'oneshot_digest.brief', one_brain=True)
    plan = parsed['_writer_plan']
    assert (plan['emails_in'], plan['emails_read'], plan['dropped'],
            plan['chunks'], plan['shortened']) == (1, 1, 0, 1, 0)
    assert plan['caller'] == 'oneshot_digest.brief'


def test_the_lean_retry_counts_what_it_cut():
    source = [dict(_em(i, 30000), _source_archive_body='x' * 30000)
              for i in range(3)]
    lean = od._lean_emails(source[:2])
    plan = od._single_call_plan(source, 'c', read=lean, lean=True)
    assert plan['emails_in'] == 3 and plan['emails_read'] == 2
    assert plan['dropped'] == 1 and plan['shortened'] == 2 and plan['lean']


# ------------------------------------------------ counts before the cap

def test_emails_the_cap_dropped_are_counted_as_left_out(monkeypatch):
    def fake_chunk(user, children, emails, *a, **k):
        return {'events': [], 'action_items': [], 'summary': ''}
    monkeypatch.setattr(od, '_brief_chunk', fake_chunk)
    monkeypatch.setattr(od, '_writer_source_emails', lambda e, *a: e)
    monkeypatch.setattr(od, '_stamp_calendar_facts', lambda e, *a: e)
    emails = [_em(i, 200) for i in range(400)]
    parsed = od._brief_gathered({'email': 'x@example.com'}, KIDS, emails,
                                '2026-10-04', None, 'm', 1, chunk_size=40,
                                one_brain=True, require_all=True)
    plan = parsed['_writer_plan']
    assert plan['emails_in'] == 400
    assert plan['emails_read'] == 320 and plan['dropped'] == 80


def test_attachment_shortening_is_counted():
    emails = [_em(i, 2000, pdf=30000) for i in range(160)]
    od.plan_writer_chunks(emails, 40, max_chunks=8, budget=100000,
                          caller='t', children=KIDS)
    plan = od.writer_plan_summary()
    assert plan['attach_shortened'] > 0
    assert plan['shortened'] >= plan['attach_shortened']


def test_prose_only_shortening_is_still_counted():
    emails = [_em(i, 20000) for i in range(160)]
    od.plan_writer_chunks(emails, 40, max_chunks=8, budget=100000,
                          caller='t', children=KIDS)
    plan = od.writer_plan_summary()
    assert plan['shortened'] > 0 and plan['attach_shortened'] == 0


def test_an_uncut_window_reports_nothing_shortened():
    od.plan_writer_chunks([_em(i, 500) for i in range(10)], 40,
                          budget=100000, caller='t')
    assert od.writer_plan_summary()['shortened'] == 0
