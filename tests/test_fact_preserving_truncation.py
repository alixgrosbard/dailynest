"""FIX 3 — truncation must not amputate the actionable fact it selected for.

Real digest rendered "...before 11:00 a.m. Central on…" — the 180-char cut
dropped the very date the actionable sentence was chosen for. truncate_preserving_fact
extends the cut just far enough to keep the last date/time/$ amount, capped, and
is otherwise byte-identical to truncate_at_word so it can never render worse.
"""
import pytest

from title_utils import truncate_at_word, truncate_preserving_fact
from digest_sender import _fact_preserving_truncation_enabled


def test_deadline_just_past_180_is_preserved():
    text = ("Please complete the summer camp registration form and return the "
            "signed medical release along with the deposit payment slip to the "
            "camp front office in person no later than Friday, July 11.")
    assert len(text) > 180
    plain = truncate_at_word(text, 180)
    kept = truncate_preserving_fact(text, 180)
    # The plain cut loses the date; the fact-preserving cut keeps it.
    assert 'July 11' not in plain
    assert 'July 11' in kept
    assert len(kept) <= 260 + 1  # within hard_cap (+ ellipsis)


def test_time_fact_preserved():
    text = ("Drop-off changes this week so please make sure your child arrives "
            "at the side entrance on Elm and is signed in before 11:00 a.m.")
    plain = truncate_at_word(text, 120)
    kept = truncate_preserving_fact(text, 120)
    assert '11:00 a.m' not in plain
    assert '11:00 a.m' in kept


def test_fact_beyond_hard_cap_falls_back():
    # Date pushed well past the 260-char hard cap -> current behavior.
    text = ("Registration details follow. " + ("word " * 60)
            + "the payment is due Friday, July 11.")
    assert text.index('July 11') > 260
    assert truncate_preserving_fact(text, 180) == truncate_at_word(text, 180)


def test_no_actionable_fact_is_identical():
    text = ("The class has been reading about the solar system and the water "
            "cycle and everyone made colorful posters about their favorite "
            "planet this week during our afternoon science block time.")
    assert len(text) > 180
    assert truncate_preserving_fact(text, 180) == truncate_at_word(text, 180)


def test_fact_already_within_limit_is_identical():
    text = ("RSVP by Friday, July 11 for the class picnic, and please also let "
            "the teacher know if you can bring extra snacks for the group.")
    # The date sits near the front, well within 180 -> plain cut keeps it.
    assert truncate_preserving_fact(text, 180) == truncate_at_word(text, 180)


def test_fits_within_limit_unchanged():
    text = "Pay the $40 deposit by July 11."
    assert truncate_preserving_fact(text, 180) == text
    assert truncate_preserving_fact(text, 180) == truncate_at_word(text, 180)


def test_malformed_input_no_exception():
    assert truncate_preserving_fact(None, 180) == ''
    assert truncate_preserving_fact('', 180) == ''
    assert truncate_preserving_fact(12345, 3) == truncate_at_word(12345, 3)
    assert truncate_preserving_fact('anything', 0) == ''


def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('FACT_PRESERVING_TRUNCATION', raising=False)
    assert _fact_preserving_truncation_enabled() is False


def test_flag_on_when_truthy(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'TRUE'):
        monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', v)
        assert _fact_preserving_truncation_enabled() is True
    for v in ('0', 'false', 'no', 'off', ''):
        monkeypatch.setenv('FACT_PRESERVING_TRUNCATION', v)
        assert _fact_preserving_truncation_enabled() is False


def test_amount_fact_preserved():
    text = ("The end of year class gift collection is underway and every "
            "family who wants to take part is asked to chip in around $40.")
    plain = truncate_at_word(text, 110)
    kept = truncate_preserving_fact(text, 110)
    assert '$40' not in plain
    assert '$40' in kept
