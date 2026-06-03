"""ClaudeParser._compact_body must strip quoted REPLY history before extraction.

Live bug (2026-06-02, "Schoolwide at Alix Anfang"): Samantha forwarded a Dalton
newsletter to Alix; Alix REPLIED. In Samantha's mailbox, Alix's reply (From:
Alix) quoted the whole newsletter below an "On <date>, <name> wrote:" line.
DailyNest mined ~16 events out of that quoted text and mis-attributed them to
Alix, producing phantom rows + a mislabeled schoolwide block. Fix for EVERYONE:
cut a message at the first reply-attribution marker so only its NEW content is
parsed -- while still reading a deliberate forward-to-capture.
"""
from claude_parser import ClaudeParser


def cb(s):
    return ClaudeParser._compact_body(s)


def test_gmail_apple_reply_quote_stripped():
    body = ("Got it, thanks!\n\n"
            "On Jun 1, 2026, at 9:00 AM, Samantha Rappaport <s@x.com> wrote:\n"
            "> Asian Night Market is June 7 at 5:30pm\n"
            "> PA: POBS Black History Month Trivia Night June 7\n")
    out = cb(body)
    assert "Got it" in out
    assert "Asian Night Market" not in out
    assert "Black History Month" not in out


def test_gmail_inline_attribution_stripped():
    body = ("Yes! See you there.\n\n"
            "On Mon, Jun 1, 2026 at 9:00 AM Samantha <s@x.com> wrote:\n"
            "Camp Vega luggage pickup is June 5\n")
    out = cb(body)
    assert "Yes" in out
    assert "Camp Vega" not in out


def test_outlook_original_message_stripped():
    body = ("Sounds good.\n\n-----Original Message-----\n"
            "From: Dalton Communications\n"
            "Subject: Weekly\n"
            "Dalton Spring Benefit is June 7\n")
    out = cb(body)
    assert "Sounds good" in out
    assert "Spring Benefit" not in out


def test_forward_to_capture_is_kept():
    """A deliberate forward (no reply marker) must STILL be parsed."""
    body = ("---------- Forwarded message ----------\n"
            "From: Dalton Communications <dalton@x.com>\n"
            "Subject: Field Day\n\n"
            "Asian Night Market is June 7 at 5:30pm\n")
    out = cb(body)
    assert "Asian Night Market" in out


def test_plain_newsletter_unchanged():
    body = "Dalton Weekly: Field Day is June 9. Picture Day is June 12."
    out = cb(body)
    assert "Field Day" in out and "Picture Day" in out


def test_trailing_quote_block_stripped():
    body = ("Quick question about the party.\n"
            "> Birthday party for Amelia June 7\n"
            "> RSVP by June 3\n")
    out = cb(body)
    assert "Quick question" in out
    assert "Birthday party" not in out
