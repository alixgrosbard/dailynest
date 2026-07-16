"""Host-note description veto (founder anchor 2026-07-16).

CLASS: invitation-service emails (Paperless Post / Evite / Punchbowl /
Greenvelope / Partiful / RSVPify — parser rule 2i) often carry a freeform host
message. A casual fragment of it ("Omg golf cart riding??") must never become
the event's rendered description and get shown daily.

Layer 2 of a belt-and-suspenders fix (Layer 1 is the parser prompt telling
Claude to omit the host's personal note). This is the deterministic render-time
defense for rows already stored under the old prompt and for parser misses.

At render, for events whose SOURCE SENDER is an invitation service, drop the
description when it matches high-precision CASUAL signatures:
  - a leading interjection (omg / lol / yay / woohoo / aww / haha / ...)
  - 2+ consecutive terminal ?/! ("golf cart riding??", "so excited!!")
  - emoji-only, or a short (<4-word) exclamation
  - second-person chat ("can't wait to see you")

PRECISION GUARD: a description carrying LOGISTICS tokens (an address digit,
bring / wear / RSVP / deadline / a time like noon/am/pm, a $ amount) SURVIVES —
it's real event info even if it also sounds excited.

Founder anchor: 'Omg golf cart riding??' is vetoed; 'Bring a towel and
sunscreen. RSVP by July 20' survives.

Gated behind HOSTNOTE_DESC_GUARD (default OFF, read at call time — house rule:
new behavior ships dark, founder pilots). Fully fail-open: any error leaves the
description untouched.
"""
import re

# Invitation-service sender domains — the same set the parser's party-invite
# backstop uses (claude_parser._PARTY_SENDER_DOMAINS). Kept as a local literal
# so this module has no import-time dependency on the parser.
_INVITATION_SENDER_DOMAINS = (
    'paperlesspost.com', 'evite.com', 'greenvelope.com', 'partiful.com',
    'punchbowl.com', 'rsvpify.com',
)

# Leading interjection — a casual opener that a host note starts with. Anchored
# at the very start (after optional whitespace/punctuation) so it never fires on
# a logistics sentence that merely contains one of these as a substring.
_LEADING_INTERJECTION_RE = re.compile(
    r'^\W*(?:omg|omfg|lol|lmao|rofl|yay+|yayy+|woohoo+|woo+|whoo+|'
    r'aww+|aw+|haha+|hehe+|yikes|eek+|ahh+|omgosh|omigod|oh\s*my\s*gosh|'
    r'squee+|wheee+|yaas+|yass+)\b',
    re.IGNORECASE,
)

# 2+ consecutive terminal marks — the excited "??" / "!!" / "?!" cluster.
_MULTI_TERMINAL_RE = re.compile(r'[!?]\s*[!?]')

# Second-person chat — a message spoken TO the reader, not event info.
_SECOND_PERSON_CHAT_RE = re.compile(
    r"\b(?:can'?t\s+wait\s+to\s+see\s+you|see\s+you\s+(?:there|soon|all)|"
    r"hope\s+(?:you|to\s+see\s+you)|we'?d\s+love\s+to\s+see\s+you|"
    r"so\s+excited\s+to\s+see\s+you|miss\s+you)\b",
    re.IGNORECASE,
)

# LOGISTICS tokens — if the description carries any of these it is real event
# info and SURVIVES regardless of tone. Deliberately broad on the survive side:
# a false "survive" only means we keep a description, never that we drop real
# info.
_LOGISTICS_RE = re.compile(
    r'\d'                                   # any digit (address, time, date)
    r'|\bbring\b|\bwear\b|\bwearing\b'
    r'|\brsvp\b|\bregister\b|\bsign[\s-]?up\b'
    r'|\bdeadline\b|\bdue\b|\bby\s+(?:mon|tue|wed|thu|fri|sat|sun|'
    r'jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)'
    r'|\bnoon\b|\bam\b|\bpm\b|\baddress\b|\blocation\b'
    r'|\bstreet\b|\bave\b|\bavenue\b|\broad\b|\bdrive\b|\bapt\b|\bsuite\b'
    r'|\bdrop[\s-]?off\b|\bpick[\s-]?up\b|\bparking\b'
    r'|\$',                                 # a dollar amount
    re.IGNORECASE,
)

# Emoji / pictographic ranges — a description that is only emoji + punctuation
# is a reaction, not event info.
_EMOJI_RE = re.compile(
    '['
    '\U0001F300-\U0001FAFF'
    '\U00002600-\U000027BF'
    '\U0001F000-\U0001F0FF'
    '\U0000FE00-\U0000FE0F'
    '\U00002190-\U000021FF'
    ']+',
    flags=re.UNICODE,
)


def enabled() -> bool:
    """HOSTNOTE_DESC_GUARD — default OFF, read at CALL TIME so a Render env flip
    takes effect on the next digest with no redeploy. OFF = byte-identical to
    today's render. Fail-closed to OFF on any error."""
    try:
        from user_config import env_flag
        return env_flag('HOSTNOTE_DESC_GUARD', default_on=False)
    except Exception:
        return False


def is_invitation_sender(sender) -> bool:
    """True when the sender address is one of the invitation-service domains.
    Substring match on the lowercased sender (the sender field can be
    'Paperless Post <no-reply@paperlesspost.com>')."""
    s = (sender or '')
    if not isinstance(s, str):
        return False
    s = s.lower()
    return any(dom in s for dom in _INVITATION_SENDER_DOMAINS)


def looks_like_host_note(desc) -> bool:
    """True when `desc` reads as a host's casual personal message rather than
    event logistics. PRECISION-FIRST: any logistics token makes it survive
    (return False). Only then do the casual signatures get a vote."""
    if not desc or not isinstance(desc, str):
        return False
    text = desc.strip()
    if not text:
        return False

    # PRECISION GUARD — real event info survives regardless of tone.
    if _LOGISTICS_RE.search(text):
        return False

    words = re.findall(r"[A-Za-z']+", text)

    # Emoji-only (no letters) reaction.
    if not words and _EMOJI_RE.search(text):
        return True

    # Leading interjection ("Omg ...", "Yay ...").
    if _LEADING_INTERJECTION_RE.search(text):
        return True

    # 2+ consecutive terminal marks ("golf cart riding??", "so excited!!").
    if _MULTI_TERMINAL_RE.search(text):
        return True

    # Second-person chat ("can't wait to see you").
    if _SECOND_PERSON_CHAT_RE.search(text):
        return True

    # Short exclamation (<4 words) ending in a bang — a bare cheer, not info.
    if text.rstrip().endswith('!') and len(words) < 4:
        return True

    return False


def veto_host_note_description(desc, sender) -> bool:
    """Render decision: should this event description be dropped as a host's
    casual note? True ONLY when the guard is enabled, the sender is an
    invitation service, AND the text reads as a host note with no logistics.
    Fully fail-open: any error returns False (keep the description)."""
    try:
        if not enabled():
            return False
        if not is_invitation_sender(sender):
            return False
        return looks_like_host_note(desc)
    except Exception:
        return False
