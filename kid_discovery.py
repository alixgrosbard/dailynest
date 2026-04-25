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
"""

import json
import os
from typing import List, Dict, Set

import anthropic


DISCOVERY_MODEL = "claude-sonnet-4-20250514"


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

    api_key = os.environ.get('ANTHROPIC_API_KEY', '')
    if not api_key:
        print("[KidDiscovery] ANTHROPIC_API_KEY missing; skipping discovery")
        return []

    # Cap the input — discovery doesn't need every email; the most recent
    # ~20 are plenty to spot patterns.
    sample = emails[:20]
    formatted = _format_for_discovery(sample)

    existing_lower = {n.strip().lower() for n in existing_child_names if n}
    existing_str = ', '.join(sorted(existing_lower)) or '(none registered yet)'

    prompt = f"""You are helping a parent set up their kid-related email organizer. Your job is to find FIRST NAMES of children that appear repeatedly across these emails, so we can suggest the parent add them to their family profile.

ALREADY-REGISTERED CHILDREN (do NOT suggest these names): {existing_str}

EMAILS:
{formatted}

For each candidate kid name you find, also figure out the most likely SCHOOL or activity provider the kid is associated with. The school/provider is usually the SENDER of the email or appears prominently in the email subject/body. Examples: "Brownstone School", "Brearley", "Karate Center", "Miss Rachel's Dance Studio".

WHAT COUNTS AS A "KID NAME":
- A first name appearing in possessive context: "Daniel's class", "Daniel's teacher", "Maggie's snack day"
- A first name addressed by a school/provider: "Daniel was great today", "Daniel will need...", "Dear Daniel's family"
- A first name in a class roster, attendance note, or progress report

WHAT DOES NOT COUNT (DO NOT SUGGEST):
- Teacher names — usually have titles ("Ms. Lee", "Mr. Smith", "Mrs. Cohen", "Coach", "Dr.")
- Names of senders, school administrators, or office staff
- Adult names (parent of another kid CC'd on a thread)
- Names of celebrities, authors, or characters mentioned in newsletter content
- Already-registered children (listed above)
- Common words that happen to be names ("Christopher" might be a Christopher Columbus reference, etc.)

Be conservative. We'd rather miss a real kid than suggest a teacher's name as someone's child. If you're uncertain about a name, SKIP it.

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
        # Tight timeout — discovery is best-effort and must not block the
        # digest pipeline. If Anthropic is slow, we silently skip this run
        # and try again on the next digest.
        client = anthropic.Anthropic(timeout=30.0)
        response = client.messages.create(
            model=DISCOVERY_MODEL,
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
        )
        text = response.content[0].text.strip()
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

        # Belt-and-suspenders filter: drop anything Claude returned that
        # actually IS in the existing list (case-insensitive).
        filtered = []
        for c in candidates:
            name = (c.get('name') or '').strip()
            if not name:
                continue
            if name.lower() in existing_lower:
                continue
            # Drop if name has a title prefix that slipped through
            if any(name.lower().startswith(t) for t in ('ms.', 'mr.', 'mrs.', 'dr.', 'coach', 'miss ')):
                continue
            filtered.append({
                'name': name,
                'inferred_school': (c.get('inferred_school') or '').strip() or None,
                'sample_subjects': c.get('sample_subjects') or [],
            })
        return filtered
    except Exception as e:
        print(f"[KidDiscovery] discovery failed: {e}")
        return []


def _format_for_discovery(emails: List[Dict]) -> str:
    """Compact formatting — discovery only needs sender, subject, and a body snippet."""
    blocks = []
    for i, email in enumerate(emails, 1):
        body = email.get('body') or email.get('snippet') or ''
        # Discovery doesn't need full bodies — first 800 chars per email is plenty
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
