"""A kid named August (or May, Grace, Joy) is still searched for in older
mail -- by the shapes a month or a common word never takes.

Founder 2026-09-09, on Emily Arsenault's first letter, after being told
the app skips "August" as a search word because it is a month: "The kid's
name is August." Every positive case here is how a school or program
writes about a child; every negative case is how mail writes about the
month (several are real subjects from her inbox that the 1.0 scanner's
bare-word match pulled in wrongly).
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od  # noqa: E402
from database import Database  # noqa: E402

FLAG = 'LOOKBACK_FAMILY_TERMS'


@pytest.mark.parametrize('text', [
    "August's teacher sent the supply list",
    "Dear August, welcome to Keewaydin",
    "August will need cleats on Monday",
    "August and Molly are in the same class",
    "Molly and August had a great week",
    "Please register August Arsenault for Pack 38",
    "August is registered for KidoKinetics",
    "Hi August!",
    "Congratulations August",
])
def test_a_child_named_august_is_recognised(text):
    assert od.name_shaped_mention(text, 'August') is True


@pytest.mark.parametrize('text', [
    "Your Mpls Kids Invoice for August is ready",
    "School starts in August",
    "August 10 is the first day",
    "August 2026 newsletter",
    "early August update",
    "August Newsletter: back to school",
    "Enrollment through August 15",
    "we spent august at the lake",
    "The August edition",
    "Camp runs June through August.",
    "Registration opens August 1st",
    "August Update",
    "2024 Amended Tax Returen",          # real subjects the bare word matched
    "Re: you stink",
    "Fwd: Maeve Brennan resume",
    "",
])
def test_the_month_and_unrelated_mail_are_not(text):
    assert od.name_shaped_mention(text, 'August') is False


def test_other_generic_names_use_the_same_shapes():
    assert od.name_shaped_mention("Grace's recital is Friday", 'Grace')
    assert not od.name_shaped_mention("with grace and ease", 'Grace')
    assert od.name_shaped_mention("May will bring her violin", 'May')
    assert not od.name_shaped_mention("May 5 is the deadline", 'May')
    assert not od.name_shaped_mention("You may register online", 'May')


def test_the_query_gets_phrases_never_the_bare_word():
    q = od.build_lookback_query('base', od.name_shaped_query_terms(['August']))
    assert "August's" in q and '"dear August"' in q and '"August will"' in q
    # the bare word would fetch the whole inbox
    assert ' OR August OR ' not in q and not q.endswith(' OR August)')


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'gk.db'))


def test_generic_kid_names_reads_only_the_stoplisted_kids(db):
    uid = db.create_user('em@example.com', 'g-em', 'Em')
    db.add_child(user_id=uid, name='August', school='Keewaydin Elementary')
    db.add_child(user_id=uid, name='Paisley Ann', school='Keewaydin Elementary')
    assert od.generic_kid_names(db, uid) == ['August']
    # Paisley is a plain query term; August is not (still stoplisted there)
    terms = od.family_lookback_terms(db, uid)
    assert 'paisley' in terms and 'august' not in terms


def _emails():
    return [
        {'gmail_id': '1', 'subject': 'Registration confirmation',
         'body': 'enrolled', 'date': '2026-06-01'},
        {'gmail_id': '2', 'subject': "August's fall soccer signup",
         'body': 'MPRB youth soccer 8U', 'date': '2026-06-02'},
        {'gmail_id': '3', 'subject': 'August newsletter',
         'body': 'what is happening in August', 'date': '2026-06-03'},
        {'gmail_id': '4', 'subject': 'Pack 38 welcome',
         'body': 'Dear August, welcome to Cub Scouts', 'date': '2026-06-04'},
        {'gmail_id': '5', 'subject': 'Your Hulu bill',
         'body': 'pay up', 'date': '2026-06-05'},
    ]


def test_older_mail_that_names_the_kid_is_gathered(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setattr(od, 'family_lookback_terms', lambda d, u: ['keewaydin'])
    monkeypatch.setattr(od, 'generic_kid_names', lambda d, u: ['August'])
    kept = od.gather_lookback_emails('uid-x', as_of='2026-08-30', emails=_emails())
    subjects = ' | '.join(e['subject'] for e in kept)
    assert 'Registration confirmation' in subjects
    assert "August's fall soccer signup" in subjects
    assert 'Pack 38 welcome' in subjects
    assert 'August newsletter' not in subjects, 'the month is not the kid'
    assert 'Hulu' not in subjects


def test_flag_off_leaves_the_old_gather_alone(monkeypatch):
    monkeypatch.setenv(FLAG, '0')
    monkeypatch.setattr(od, 'generic_kid_names', lambda d, u: ['August'])
    kept = od.gather_lookback_emails('uid-x', as_of='2026-08-30', emails=_emails())
    subjects = ' | '.join(e['subject'] for e in kept)
    assert 'Registration confirmation' in subjects
    assert 'August' not in subjects
