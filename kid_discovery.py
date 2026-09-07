"""
Auto-discovery of children from inbox patterns.

When a school or activity email arrives that mentions a kid name (e.g.
"Daniel was great today" or "Daniel's class field trip"), we want to
suggest adding that kid to the parent's profile so future routing works.

This runs after each digest parse. We never auto-add — every suggestion
shows up in Settings → Children with [Add] / [Not my kid] buttons.

Why ask vs. silently learn: a name like "Daniel" can also be a friend, a
teacher, or a classmate. False positives matter when the result is a
miscategorized event in someone's digest. Asking once is cheap; getting
it wrong silently erodes trust.

CRITICAL DESIGN DECISION: we PREFILTER input emails before sending to
Claude. Parent-to-parent forum threads (e.g. "[brearley_unofficial]
Jewelry Repair") look like school emails but contain OTHER parents' kid
names. Sending those to Claude produced 5 false positives for Allison
(Alexa, Arielle, Diana, Nicki, Yara — all Brearley parents posting on
their unofficial mailing list, signing off with their own kids' names).
We now skip those emails entirely on the input side.
"""

import json
import os
import re
from typing import List, Dict, Set

import anthropic
import llm_client


from models import DEFAULT_MODEL

DISCOVERY_MODEL = DEFAULT_MODEL


# Personal email domains — emails from these are individuals, not
# institutions. We skip them for discovery because parent-to-parent
# threads on mailing lists / forwarded chains contain other parents'
# kid names, not the recipient's.
PERSONAL_DOMAINS = {
    'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'live.com',
    'aol.com', 'icloud.com', 'me.com', 'mac.com', 'comcast.net', 'verizon.net',
    'att.net', 'sbcglobal.net', 'protonmail.com', 'proton.me', 'fastmail.com',
}

# Birthday-invitation / event-RSVP services. The kid named in subject/body
# of these emails is the BIRTHDAY KID (someone else's child) — NOT the
# recipient's kid. Allison's first clean-filter run produced 3 false
# positives this way: Anaya, Lainey, VV — all classmates whose parties
# Chloe was invited to.
INVITATION_DOMAINS = {
    'paperlesspost.com', 'evite.com', 'partiful.com', 'punchbowl.com',
    'rsvpify.com', 'mail.evite.com', 'evitemail.com',
    # Greenvelope notifications go through invitation.greenvelope.com — same
    # pattern (host names + party title + link, but NO event date in the body).
    'greenvelope.com', 'invitation.greenvelope.com',
}

# Subject patterns that indicate a parent forum / mailing list / reply
# chain rather than an institutional broadcast.
FORUM_SUBJECT_RE = re.compile(
    r'^\s*(re:|fwd?:|\[[^\]]+_unofficial\]|\[[^\]]+_parents\]|\[[^\]]+_list\]|\[[^\]]+_group\])',
    re.IGNORECASE,
)


def discover_kids_from_emails(emails: List[Dict],
                              existing_child_names: Set[str]) -> List[Dict]:
    """
    Scan a batch of kid-related emails for first names that look like kids,
    along with the school/provider context they appear in.

    Returns a list of dicts:
        [
            {
                "name": "Daniel",
                "inferred_school": "Brownstone School",
                "sample_subjects": ["Oak Room Newsletter", "Daniel's class trip"]
            },
            ...
        ]

    Already-registered names (case-insensitive) are filtered out.
    Returns [] on any error so a discovery failure never breaks a digest.
    """
    if not emails:
        return []

    if not llm_client.active_vendor_key_present():
        print("[KidDiscovery] no API key for the active model vendor; "
              "skipping discovery")
        return []

    # PRE-FILTER: drop emails that are clearly parent-to-parent threads,
    # mailing list discussions, or replies. Discovery only runs on emails
    # FROM institutions.
    institutional = [e for e in emails if _is_institutional_email(e)]
    if not institutional:
        print(f"[KidDiscovery] No institutional emails in batch of {len(emails)}; skipping")
        return []

    # Cap input — discovery doesn't need every email
    sample = institutional[:20]
    formatted = _format_for_discovery(sample)

    existing_lower = {n.strip().lower() for n in existing_child_names if n}
    existing_str = ', '.join(sorted(existing_lower)) or '(none registered yet)'

    prompt = f"""You are helping a parent set up their kid-related email organizer. Your job is to find FIRST NAMES of children that appear repeatedly across these emails, so we can suggest the parent add them to their family profile.

ALREADY-REGISTERED CHILDREN (do NOT suggest these names): {existing_str}

EMAILS (these have already been pre-filtered to institutional senders only — no parent-to-parent threads):
{formatted}

For each candidate kid name, figure out the most likely SCHOOL or activity provider. The school/provider is usually the SENDER of the email or appears prominently in the email subject/body. Examples: "Brownstone School", "Brearley", "Karate Center", "Miss Rachel's Dance Studio".

WHAT COUNTS AS A "KID NAME" (be strict — require strong signal):
- A first name in possessive form addressed TO THIS PARENT specifically: "Daniel's class field trip", "Daniel's teacher", "Maggie's snack day this Friday"
- A first name where the school is addressing the kid directly: "Daniel was great today", "Daniel will need a permission slip"
- A first name on a personalized progress report, attendance note, or class assignment FOR THAT KID

WHAT DOES NOT COUNT (DO NOT SUGGEST):
- Teacher / staff names — usually titled (Ms./Mr./Mrs./Dr./Coach/Miss/Father/Sister/Director)
- Sender names, school administrators, headmaster, principal
- Names mentioned in the email body of GENERIC newsletters that aren't addressed to a specific kid (e.g. "Reminder: field trip Friday — please send a packed lunch" — no kid name attached)
- Names that appear ONCE in a long roster or class list
- Names of celebrities, authors, historical figures referenced in newsletter content (e.g. "we're studying about Maya Angelou")
- Already-registered children (listed above)
- Adult names — parents, family members
- Names appearing in fundraiser donor lists, alumni notes, or quoted text
- BIRTHDAY PARTY INVITATIONS: when a kid's name appears in an invitation
  subject like "Anaya's 7th Birthday Party" or "VV's Birthday — RSVP", the
  named kid is the HOST (someone else's child the recipient was invited to
  celebrate). Skip those names. The recipient's child is NOT named — they're
  the GUEST being invited, and their name doesn't appear. Senders to watch
  for: Paperless Post, Evite, Partiful, Punchbowl, RSVPify.

CRITICAL — MULTIPLE NAMES IN ONE EMAIL = SKIP ALL OF THEM:
If a single email mentions 3+ different first names that COULD be kids, that email is almost certainly a class roster, forum thread, or fundraiser list — NOT a personalized communication about one specific kid. Do not suggest ANY names from such emails.

A real "kid email" mentions ONE kid (the recipient's kid) repeatedly with possessive context. If the email mentions 5 different names once each, it's not addressing a specific kid.

Be conservative. We'd rather miss a real kid than suggest random names. If you're uncertain about a name, SKIP it. Returning zero suggestions is a fine outcome.

Return your response as a JSON object:
{{
    "discovered": [
        {{
            "name": "Daniel",
            "inferred_school": "Brownstone School",
            "sample_subjects": ["Oak Room Newsletter Apr 24", "Brownstone field trip permission"]
        }}
    ]
}}

If you find no candidates, return {{"discovered": []}}.

Return ONLY the JSON object, no other text."""

    try:
        client = llm_client.make_client(timeout=llm_client.client_timeout(30.0))
        response = client.messages.create(
            model=DISCOVERY_MODEL,
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
        )
        try:
            from claude_usage import log as _log_claude
            _log_claude(response, caller='kid_discovery', model=DISCOVERY_MODEL)
        except Exception:
            pass
        text = llm_client.response_text(response).strip()
        if text.startswith('```'):
            lines = text.split('\n')
            end_idx = -1
            for i, line in enumerate(lines[1:], 1):
                if line.strip() == '```':
                    end_idx = i
                    break
            text = '\n'.join(lines[1:end_idx]) if end_idx > 0 else '\n'.join(lines[1:])

        result = json.loads(text)
        candidates = result.get('discovered', []) or []

        # POST-FILTER: drop anything from forum-shaped emails that slipped
        # through and drop anything resembling a title-prefixed name
        filtered = []
        for c in candidates:
            name = (c.get('name') or '').strip()
            if not name:
                continue
            if name.lower() in existing_lower:
                continue
            if any(name.lower().startswith(t) for t in ('ms.', 'mr.', 'mrs.', 'dr.', 'coach', 'miss ', 'father ', 'sister ', 'rabbi ')):
                continue
            samples = c.get('sample_subjects') or []
            # If every sample subject looks like a forum thread, skip
            if samples and all(_subject_is_forum_shaped(s) for s in samples):
                continue
            filtered.append({
                'name': name,
                'inferred_school': (c.get('inferred_school') or '').strip() or None,
                'sample_subjects': samples,
            })
        return filtered
    except Exception as e:
        print(f"[KidDiscovery] discovery failed: {e}")
        return []


def _is_institutional_email(email: Dict) -> bool:
    """
    Decide if an email is from an institution (school, activity provider)
    rather than an individual person on a mailing list.

    Skips:
      - Personal-domain senders (gmail/yahoo/hotmail/etc.)
      - Forum / list / reply subjects ([brearley_unofficial], Re:, Fwd:)
      - Threads where the sender is clearly a parent (no institutional name)
    """
    sender = (email.get('sender') or '').lower()
    subject = email.get('subject') or ''

    # Reply / forward / parent-forum prefix → not institutional
    if FORUM_SUBJECT_RE.match(subject):
        return False

    # Pull domain out of the sender. Sender format: "Name <user@domain.com>" or "user@domain.com"
    m = re.search(r'<?([\w.+-]+)@([\w.-]+)>?', sender)
    if not m:
        return False
    domain = m.group(2).lower().strip('>').strip()

    # If the sender's domain is a personal email provider, this email is
    # from an individual on some mailing list — not an institutional sender.
    if domain in PERSONAL_DOMAINS:
        return False

    # Birthday-invitation services (Paperless Post / Evite / Partiful /
    # Punchbowl). The kid named in these emails is the host of the party
    # being thrown — someone else's child, not the recipient's.
    if any(domain == d or domain.endswith('.' + d) for d in INVITATION_DOMAINS):
        return False

    return True


def _subject_is_forum_shaped(subject: str) -> bool:
    """True if the subject looks like a parent forum / mailing list reply."""
    if not subject:
        return False
    return bool(FORUM_SUBJECT_RE.match(subject))


def _format_for_discovery(emails: List[Dict]) -> str:
    """Compact formatting — discovery only needs sender, subject, and a body snippet."""
    blocks = []
    for i, email in enumerate(emails, 1):
        body = email.get('body') or email.get('snippet') or ''
        if len(body) > 800:
            body = body[:800] + ' ... [truncated]'
        blocks.append(
            f"--- EMAIL {i} ---\n"
            f"From: {email.get('sender', '')}\n"
            f"Subject: {email.get('subject', '')}\n\n"
            f"{body}\n"
            f"--- END EMAIL {i} ---"
        )
    return '\n\n'.join(blocks)
