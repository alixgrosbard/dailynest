"""Durable-judgment PART B — content-following (born-hide) topic rematch.

Covers the red-team-mandated guards on the strict matcher + the DB seed/veto/
escape-hatch surface:
  F1 — a candidate whose child_name resolves to a registered kid (incl.
       comma-multi) is protected (caller-side skip).
  F2 — a shared/Family hidden topic never buries a kid-scoped candidate.
  F3 — an event-hide never buries an action (never cross kind).
  F5 — get_hidden_topics seeds ONLY from judge_relevance(+:topic_rematch).
  F9 — get_user_unhidden_topics keys on user_unhidden_at only.
"""
import uuid

import pytest

from database import Database, _reason_is_floored
from canonical_assembly import matches_hidden_topic_strict
import judge_sweep as js


REG = [{'name': 'Ari'}, {'name': 'Jack'}]


# --------------------------------------------------------------- strict matcher

def _hidden(title, kid='Family', kind='event'):
    return {'title': title, 'kid': kid, 'kind': kind}


def test_identical_resend_matches_when_both_shared():
    h = [_hidden('Alumni Weekend Reunion', kid='Family', kind='event')]
    assert matches_hidden_topic_strict(
        'Alumni Weekend Reunion', 'Family', 'event', h, REG)


def test_f2_shared_hidden_never_buries_kid_candidate():
    h = [_hidden('Alumni Weekend Reunion', kid='Family', kind='event')]
    # Same topic, but the candidate is scoped to a registered kid -> NO match.
    assert not matches_hidden_topic_strict(
        'Alumni Weekend Reunion', 'Ari', 'event', h, REG)


def test_f2_kid_hidden_never_buries_shared_candidate():
    h = [_hidden('Soccer Practice Field', kid='Ari', kind='event')]
    assert not matches_hidden_topic_strict(
        'Soccer Practice Field', 'Family', 'event', h, REG)
    # ...but the SAME kid candidate does match.
    assert matches_hidden_topic_strict(
        'Soccer Practice Field', 'Ari', 'event', h, REG)


def test_f2_sibling_never_buried():
    h = [_hidden('Soccer Practice Field', kid='Ari', kind='event')]
    assert not matches_hidden_topic_strict(
        'Soccer Practice Field', 'Jack', 'event', h, REG)


def test_f3_event_hide_never_buries_action():
    h = [_hidden('Alumni Weekend Reunion', kid='Family', kind='event')]
    assert not matches_hidden_topic_strict(
        'Alumni Weekend Reunion', 'Family', 'action', h, REG)


def test_no_hidden_topics_no_match():
    assert not matches_hidden_topic_strict('Anything At All', 'Family', 'event', [], REG)


# ------------------------------------------------------------------- F1 protection

def test_f1_comma_multi_resolves_registered():
    assert js._child_resolves_registered('Ari,Jack', REG)
    assert js._child_resolves_registered('Ari', REG)
    assert not js._child_resolves_registered('Family', REG)
    assert not js._child_resolves_registered('Zoe', REG)  # unregistered


# --------------------------------------------------------------------- floored

def test_topic_rematch_reason_is_floored():
    assert _reason_is_floored('judge_relevance')
    assert _reason_is_floored('judge_relevance:topic_rematch')
    # sender/source-class hides never floored
    assert not _reason_is_floored('marketing_sender')
    assert not _reason_is_floored('family_noise')


# --------------------------------------------------------------------- DB surface

@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'tr.db'))


def _mk_user(db):
    return db.create_user('u@x.com', 'g-' + uuid.uuid4().hex[:8])


def _ev(db, uid, title, child='Family', date='2026-07-20'):
    eid = str(uuid.uuid4())
    return db.add_pending_event(event_id=eid, title=title, start_time=date,
                                child_name=child, user_id=uid) or eid


def test_get_hidden_topics_seeds_only_judge(db):
    uid = _mk_user(db)
    j = _ev(db, uid, 'Zimriyah Concert')
    m = _ev(db, uid, 'Marketing Blast')
    f = _ev(db, uid, 'Family Noise Item')
    tr = _ev(db, uid, 'Rematch Item')
    db.mark_event_hidden(uid, j, 'judge_relevance')
    db.mark_event_hidden(uid, m, 'marketing_sender')
    db.mark_event_hidden(uid, f, 'family_noise')
    db.mark_event_hidden(uid, tr, 'judge_relevance:topic_rematch')
    titles = {t['title'] for t in db.get_hidden_topics(uid)}
    assert 'Zimriyah Concert' in titles
    assert 'Rematch Item' in titles           # the :topic_rematch child seeds too
    assert 'Marketing Blast' not in titles    # F5: sender-class never seeds
    assert 'Family Noise Item' not in titles


def test_get_user_unhidden_topics_keys_on_unhidden_at(db):
    uid = _mk_user(db)
    e = _ev(db, uid, 'Recovered Recital')
    db.mark_event_hidden(uid, e, 'judge_relevance')
    db.unhide_event(uid, e)   # NULLs hidden_at + hidden_reason, sets user_unhidden_at
    titles = {t['title'] for t in db.get_user_unhidden_topics(uid)}
    assert 'Recovered Recital' in titles


def test_mass_unhide_escape_hatch(db):
    uid = _mk_user(db)
    a = _ev(db, uid, 'Zimriyah Spring Concert', date='2026-07-20')
    b = _ev(db, uid, 'Alumni Homecoming Weekend', date='2026-07-21')
    keep = _ev(db, uid, 'Board Fundraiser Gala', date='2026-07-22')
    db.mark_event_hidden(uid, a, 'judge_relevance:topic_rematch')
    db.mark_event_hidden(uid, b, 'judge_relevance:topic_rematch')
    db.mark_event_hidden(uid, keep, 'judge_relevance')   # NOT a rematch -> untouched
    dry = db.mass_unhide_topic_rematch(execute=False)
    assert dry['count'] == 2 and dry['executed'] is False
    ex = db.mass_unhide_topic_rematch(execute=True)
    assert ex['count'] == 2 and ex['executed'] is True
    # rematch rows recovered; the plain judge_relevance drop still hidden
    hidden = {r['id'] for r in db.get_hidden_judge_relevance_rows(user_id=uid)}
    assert keep in hidden
    # a + b no longer hidden
    after = db.mass_unhide_topic_rematch(execute=False)
    assert after['count'] == 0
