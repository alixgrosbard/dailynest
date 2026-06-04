"""Root cause of "camp guide read but only one date extracted": a >12k body was
cut to head(40%)+tail(60%) with the MIDDLE deleted. A camp guide's theme-day +
packing lists live in the middle, so they never reached the parser — only the
tail (session list) survived. Camp-augmented bodies (carrying the
'--- LINKED CAMP CONTENT ---' marker) must be kept whole up to the higher camp cap.
"""
from claude_parser import ClaudeParser


def _p():
    p = ClaudeParser.__new__(ClaudeParser)
    p.max_body_length = 12000
    p.max_camp_body_length = 30000
    p.priorities = p.watch_keywords = p.skip_topics = None
    return p


def _email(body):
    return {'sender': 'office@ramapocamp.com', 'subject': '2026 Ramapo Parent Guide',
            'date': 'Tue, 02 Jun 2026 20:15:28 +0000', 'body': body}


# A camp guide ~16k: intro + marker + (theme days in the MIDDLE) + tail session list.
THEME_MARKER = "WACKY DAY Thursday July 16th SUPERHERO DAY Thursday July 30th"
def _camp_body():
    intro = "Welcome to Ramapo. " * 200                      # ~3.8k head
    middle = ("filler ") * 400 + THEME_MARKER + (" filler") * 400   # theme days buried mid-doc
    tail = "Lucie: Flex 6 (Jun 29-Aug 21). " * 200           # ~6k tail (session list)
    return intro + "\n--- LINKED CAMP CONTENT (direct_file) ---\n" + middle + tail


def test_camp_guide_middle_survives():
    body = _camp_body()
    assert len(body) > 12000 and len(body) < 30000           # would be truncated under the old 12k cap
    out = _p()._format_emails_for_prompt([_email(body)])
    assert THEME_MARKER in out, "theme days in the middle of a camp guide must NOT be truncated away"
    assert "[middle truncated" not in out


def test_non_camp_long_body_still_truncates():
    # Regression: an ordinary >12k email (no camp marker) still gets the
    # head+tail truncation — we did not change behavior for normal mail.
    body = "x" * 5000 + "UNIQUE_MIDDLE_TOKEN" + "y" * 15000   # 20k, no camp marker
    out = _p()._format_emails_for_prompt([_email(body)])
    assert "[middle truncated" in out
    assert "UNIQUE_MIDDLE_TOKEN" not in out


def test_camp_body_over_camp_cap_still_truncates():
    # A camp body beyond the 30k camp cap still truncates (bounded prompt cost).
    body = ("a" * 16000) + "\n--- LINKED CAMP CONTENT (direct_file) ---\n" + ("MIDTOK") + ("b" * 16000)
    assert len(body) > 30000
    out = _p()._format_emails_for_prompt([_email(body)])
    assert "[middle truncated" in out
