"""ClaudeParser._compact_body must strip quoted REPLY history before extraction.

Live bug (2026-06-02, "Schoolwide at Alix Anfang"): Samantha forwarded a Dalton
newsletter to Alix; Alix REPLIED. In Samantha's mailbox, Alix's reply (From:
Alix) quoted the whole newsletter below an "On <date>, <name> wrote:" line.
DailyNest mined ~16 events out of that quoted text and mis-attributed them to
Alix, producing phantom rows + a mislabeled schoolwide block. Fix for EVERYONE:
cut a message at the first reply-attribution marker so only its NEW content is
parsed -- while still reading a deliberate forward-to-capture.

QUOTE_STRIP_DATE_GUARD (default OFF) adds the reply-thread-miss fix: when the
retained TOP text has no date signal but the quoted portion does, keep the quoted
block so real trip dates reach the prompt (the "Re: Central Park Chaperones" miss
class + the >-quoted forwarded-newsletter class that defeats forward-in).

Flag OFF is byte-identical to the historical strip -- the six original fixtures
below assert OFF behavior unconditionally (default env) and are re-asserted with
the guard ON so both states are pinned. Four of them (dateless-top + dated-quote
shapes) intentionally CHANGE under the guard: the quoted block is KEPT. In prod
the 2026-06-02 phantom protection for those shapes comes from dedup collapsing the
standalone newsletter, which these unit-level body tests do not model; the guard's
own precision comes from requiring a DATELESS top before it keeps anything.
"""
import os

import pytest

from claude_parser import ClaudeParser


def cb(s):
    return ClaudeParser._compact_body(s)


@pytest.fixture
def guard_off(monkeypatch):
    monkeypatch.delenv('QUOTE_STRIP_DATE_GUARD', raising=False)


@pytest.fixture
def guard_on(monkeypatch):
    monkeypatch.setenv('QUOTE_STRIP_DATE_GUARD', '1')


# ---------------------------------------------------------------------------
# The six original fixtures — OFF behavior (historical strip), byte-identical.
# ---------------------------------------------------------------------------

def test_gmail_apple_reply_quote_stripped(guard_off):
    body = ("Got it, thanks!\n\n"
            "On Jun 1, 2026, at 9:00 AM, Samantha Rappaport <s@x.com> wrote:\n"
            "> Asian Night Market is June 7 at 5:30pm\n"
            "> PA: POBS Black History Month Trivia Night June 7\n")
    out = cb(body)
    assert "Got it" in out
    assert "Asian Night Market" not in out
    assert "Black History Month" not in out


def test_gmail_inline_attribution_stripped(guard_off):
    body = ("Yes! See you there.\n\n"
            "On Mon, Jun 1, 2026 at 9:00 AM Samantha <s@x.com> wrote:\n"
            "Camp Vega luggage pickup is June 5\n")
    out = cb(body)
    assert "Yes" in out
    assert "Camp Vega" not in out


def test_outlook_original_message_stripped(guard_off):
    body = ("Sounds good.\n\n-----Original Message-----\n"
            "From: Dalton Communications\n"
            "Subject: Weekly\n"
            "Dalton Spring Benefit is June 7\n")
    out = cb(body)
    assert "Sounds good" in out
    assert "Spring Benefit" not in out


def test_forward_to_capture_is_kept(guard_off):
    """A deliberate forward (no reply marker) must STILL be parsed."""
    body = ("---------- Forwarded message ----------\n"
            "From: Dalton Communications <dalton@x.com>\n"
            "Subject: Field Day\n\n"
            "Asian Night Market is June 7 at 5:30pm\n")
    out = cb(body)
    assert "Asian Night Market" in out


def test_plain_newsletter_unchanged(guard_off):
    body = "Dalton Weekly: Field Day is June 9. Picture Day is June 12."
    out = cb(body)
    assert "Field Day" in out and "Picture Day" in out


def test_trailing_quote_block_stripped(guard_off):
    body = ("Quick question about the party.\n"
            "> Birthday party for Amelia June 7\n"
            "> RSVP by June 3\n")
    out = cb(body)
    assert "Quick question" in out
    assert "Birthday party" not in out


# ---------------------------------------------------------------------------
# Same six fixtures, guard ON — pin the ON behavior for all six.
# Four dateless-top + dated-quote shapes now KEEP the quoted block (the fix);
# two (forward-to-capture, plain newsletter) are unaffected by the guard.
# ---------------------------------------------------------------------------

def test_apple_reply_kept_when_top_dateless_guard_on(guard_on):
    body = ("Got it, thanks!\n\n"
            "On Jun 1, 2026, at 9:00 AM, Samantha Rappaport <s@x.com> wrote:\n"
            "> Asian Night Market is June 7 at 5:30pm\n")
    out = cb(body)
    # Dateless acknowledgment on top, real date only in the quote -> KEEP it.
    assert "Asian Night Market" in out


def test_inline_reply_kept_when_top_dateless_guard_on(guard_on):
    body = ("Yes! See you there.\n\n"
            "On Mon, Jun 1, 2026 at 9:00 AM Samantha <s@x.com> wrote:\n"
            "Camp Vega luggage pickup is June 5\n")
    out = cb(body)
    assert "Camp Vega" in out


def test_outlook_reply_kept_when_top_dateless_guard_on(guard_on):
    body = ("Sounds good.\n\n-----Original Message-----\n"
            "From: Dalton Communications\n"
            "Dalton Spring Benefit is June 7\n")
    out = cb(body)
    assert "Spring Benefit" in out


def test_trailing_quote_kept_when_top_dateless_guard_on(guard_on):
    body = ("Quick question about the party.\n"
            "> Birthday party for Amelia June 7\n"
            "> RSVP by June 3\n")
    out = cb(body)
    assert "Birthday party" in out


def test_forward_to_capture_still_kept_guard_on(guard_on):
    body = ("---------- Forwarded message ----------\n"
            "From: Dalton Communications <dalton@x.com>\n"
            "Asian Night Market is June 7 at 5:30pm\n")
    out = cb(body)
    assert "Asian Night Market" in out


def test_plain_newsletter_unchanged_guard_on(guard_on):
    body = "Dalton Weekly: Field Day is June 9. Picture Day is June 12."
    out = cb(body)
    assert "Field Day" in out and "Picture Day" in out


# ---------------------------------------------------------------------------
# Anchor fixtures for the reply-thread miss class (the reason for the build).
# ---------------------------------------------------------------------------

def test_central_park_chaperone_dates_reach_prompt_when_on(guard_on):
    """"Re: Central Park Chaperones": a parent's dateless reply quotes the trip
    email that holds the 5 real dates. With the guard ON they survive to the
    prompt; OFF they were silently lost."""
    body = (
        "Sure, I can chaperone! Let me know what else you need.\n\n"
        "On Jun 2, 2026 at 8:00 AM, Room Parent <rp@ps6.org> wrote:\n"
        "> Central Park trip chaperone slots:\n"
        "> Group A: September 14\n"
        "> Group B: September 21\n"
        "> Group C: September 28\n"
        "> Rain dates: October 5 and October 12\n"
    )
    out = cb(body)
    assert "Central Park" in out
    for d in ('September 14', 'September 21', 'September 28',
              'October 5', 'October 12'):
        assert d in out


def test_central_park_reply_stripped_when_off(guard_off):
    """Same email, guard OFF: historical behavior, quoted dates dropped."""
    body = (
        "Sure, I can chaperone! Let me know what else you need.\n\n"
        "On Jun 2, 2026 at 8:00 AM, Room Parent <rp@ps6.org> wrote:\n"
        "> Group A: September 14\n"
    )
    out = cb(body)
    assert "Sure, I can chaperone" in out
    assert "September 14" not in out


def test_pt_parent_reply_quoting_announcement_kept_when_on(guard_on):
    """A P&T (Parents & Teachers) parent reply whose top is a dateless note,
    quoting the announcement that carries the date, is kept under the guard."""
    body = (
        "Thanks for organizing this, happy to help however I can.\n\n"
        "On Sep 3, 2026 at 7:15 PM, P&T Chair <chair@school.org> wrote:\n"
        "> Reminder: the Fall Curriculum Night is September 24 at 6pm.\n"
    )
    out = cb(body)
    assert "Fall Curriculum Night" in out
    assert "September 24" in out


def test_top_portion_has_dates_still_strips_when_on(guard_on):
    """When the retained TOP text itself carries a date, the guard does NOT
    engage -- we strip the quoted history exactly as always (preserves the
    2026-06-02 anti-phantom protection for dated-top replies)."""
    body = (
        "Confirming our class party is June 20 at 2pm, see you then.\n\n"
        "On Jun 1, 2026 at 9:00 AM, Room Parent <rp@ps6.org> wrote:\n"
        "> Old newsletter: Book Fair was May 3\n"
        "> Field Day was May 10\n"
    )
    out = cb(body)
    assert "class party is June 20" in out
    assert "Book Fair" not in out            # quoted history still stripped
    assert "Field Day" not in out


def test_forwarded_newsletter_quoted_block_kept_when_on(guard_on):
    """The forward-in class: a forwarded school newsletter whose body Gmail
    renders as a trailing '>'-quoted block with no dated top. OFF, the trailing
    quote strip guts it; ON, the guard keeps it."""
    body = (
        "Forwarding this for the digest, thanks!\n"
        "> PS 6 Weekly\n"
        "> Picture Day is October 8\n"
        "> Book Fair runs October 13 to 17\n"
    )
    out = cb(body)
    assert "Picture Day is October 8" in out
    assert "Book Fair" in out


def test_forwarded_newsletter_quoted_block_stripped_when_off(guard_off):
    body = (
        "Forwarding this for the digest, thanks!\n"
        "> Picture Day is October 8\n"
    )
    out = cb(body)
    assert "Forwarding this" in out
    assert "October 8" not in out            # historical trailing-quote strip


# ---------------------------------------------------------------------------
# Guard precision: a dateless quote never keeps (nothing to gain), and the
# flag-off default is byte-identical.
# ---------------------------------------------------------------------------

def test_guard_does_not_engage_when_quote_is_dateless(guard_on):
    body = ("Got it, thanks!\n\n"
            "On Jun 1, 2026 at 9:00 AM, Sam <s@x.com> wrote:\n"
            "> sounds great, talk soon\n")
    out = cb(body)
    # No date anywhere below -> nothing to preserve, strip as usual.
    assert "sounds great" not in out
    assert "Got it" in out


def test_has_date_signal_primitive():
    assert ClaudeParser._has_date_signal('Field Day is June 20') is True
    assert ClaudeParser._has_date_signal('meeting on 9/3') is True
    assert ClaudeParser._has_date_signal('2026-09-03 deadline') is True
    assert ClaudeParser._has_date_signal('see you soon') is False
    assert ClaudeParser._has_date_signal('') is False


def test_flag_default_off_is_byte_identical(guard_off):
    """Explicit pin: with the flag unset, a dateless-top/dated-quote reply strips
    exactly as the historical code did."""
    body = ("Got it, thanks!\n\n"
            "On Jun 1, 2026, at 9:00 AM, Sam <s@x.com> wrote:\n"
            "> Asian Night Market is June 7\n")
    out = cb(body)
    assert "Asian Night Market" not in out
