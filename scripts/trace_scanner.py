"""Local debug script for the smart_scanner tier waterfall.

Given a directory of .eml files, simulates Gmail-API-shaped email dicts
and walks each through the scanner's keyword pre-filter tiers, printing
a per-email table showing exactly where each one would land:

  - Tier 2 (EXCLUDE_SENDER_DOMAINS)
  - Tier 4 (AUTO_INCLUDE keywords)
  - STRONG_NEGATIVE check (new B-13 list)
  - OLD NEGATIVE check (pre-B-13 list, for comparison)
  - Whether Tier 4 would auto-include under each rule set

CATEGORY_PROMOTIONS / Gmail-labelIds is server-side info we don't have
from .eml on disk, so we report it as "unknown" — but we flag whether
the email would have been at-risk for Tier 6 drop if the label IS
present in Gmail's classification.

Run:
    python scripts/trace_scanner.py "/Users/alixanfang/Downloads/"

Or with a glob:
    python scripts/trace_scanner.py "/Users/alixanfang/Downloads/*Paperless*.eml"

This script does not touch the DB or hit Gmail. It's a pure local
reproduction so we can compare what SHOULD happen (per the tier
rules) against what DID happen (whatever's in your digest).
"""
import os
import re
import sys
import email
import glob
import quopri
from email.header import decode_header

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner


# Pre-B-13 list — kept here for comparison so the script can show
# whether the new split is what would have unblocked each email.
OLD_NEGATIVE_KEYWORDS = [
    'unsubscribe from', 'your order has shipped', 'your payment',
    'your subscription', 'manage preferences', 'view in browser',
    'auto-reply', 'automatic reply', 'out of office',
    'your invoice', 'your receipt', 'your order',
]


def _decode_header_value(v):
    if not v:
        return ''
    try:
        parts = decode_header(v)
        out = []
        for s, enc in parts:
            if isinstance(s, bytes):
                out.append(s.decode(enc or 'utf-8', errors='replace'))
            else:
                out.append(s)
        return ''.join(out)
    except Exception:
        return str(v)


def _extract_plain_body(msg):
    """Return the plain-text body (first part) decoded from quoted-printable.
    Returns empty string if no plain part found."""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == 'text/plain':
                try:
                    raw = part.get_payload(decode=True) or b''
                    return raw.decode(part.get_content_charset() or 'utf-8',
                                      errors='replace')
                except Exception:
                    continue
        return ''
    else:
        try:
            raw = msg.get_payload(decode=True) or b''
            return raw.decode(msg.get_content_charset() or 'utf-8',
                              errors='replace')
        except Exception:
            return ''


def _simulate_gmail_snippet(plain_body: str) -> str:
    """Approximate Gmail's snippet field. Gmail shows the first ~200
    chars of visible text, stripped of leading whitespace and HTML.
    Conservative: take first 250 chars of plain-text body to be safe
    on the 200-char target."""
    s = re.sub(r'\s+', ' ', plain_body or '').strip()
    return s[:250]


def _parse_eml(path: str) -> dict:
    """Read an .eml file and return a dict shaped like a Gmail API email."""
    with open(path, 'rb') as f:
        msg = email.message_from_binary_file(f)
    subject = _decode_header_value(msg.get('Subject', ''))
    from_hdr = _decode_header_value(msg.get('From', ''))
    plain = _extract_plain_body(msg)
    snippet = _simulate_gmail_snippet(plain)
    # Extract domain from From header
    m = re.search(r'@([^>\s]+)', from_hdr or '')
    domain = (m.group(1) if m else '').lower().strip('>')
    return {
        'subject': subject,
        'from': from_hdr,
        'sender_domain': domain,
        'snippet': snippet,
        'plain_first_500': plain[:500],
        'plain_full_lower': (plain or '').lower(),
        'path': path,
    }


def _check_tiers(email_dict: dict) -> dict:
    """Run the relevant tier checks. Returns a dict of results."""
    sender = (email_dict.get('from') or '').lower()
    subject = (email_dict.get('subject') or '').lower()
    snippet = (email_dict.get('snippet') or '').lower()
    text = f"{sender} {subject} {snippet}"
    full = email_dict.get('plain_full_lower') or ''

    # Tier 2: EXCLUDE_SENDER_DOMAINS
    excluded = [d for d in SmartScanner.EXCLUDE_SENDER_DOMAINS if d in sender]

    # Tier 4 keyword checks (run on sender+subject+snippet, NOT full body)
    auto_hits_snippet = [k for k in SmartScanner.AUTO_INCLUDE_KEYWORDS if k in text]
    strong_neg_hits_snippet = [k for k in SmartScanner.STRONG_NEGATIVE_KEYWORDS if k in text]
    old_neg_hits_snippet = [k for k in OLD_NEGATIVE_KEYWORDS if k in text]

    # Also check the full body — useful for understanding what's in
    # the email but might never reach Tier 4 (which only looks at snippet)
    auto_hits_full = [k for k in SmartScanner.AUTO_INCLUDE_KEYWORDS if k in full]
    strong_neg_hits_full = [k for k in SmartScanner.STRONG_NEGATIVE_KEYWORDS if k in full]
    old_neg_hits_full = [k for k in OLD_NEGATIVE_KEYWORDS if k in full]

    # Tier 4 decisions
    tier4_pass_old = bool(auto_hits_snippet) and not old_neg_hits_snippet
    tier4_pass_new = bool(auto_hits_snippet) and not strong_neg_hits_snippet

    return {
        'excluded_by_tier_2': bool(excluded),
        'excluded_reason': excluded,
        'auto_hits_snippet': auto_hits_snippet,
        'strong_neg_hits_snippet': strong_neg_hits_snippet,
        'old_neg_hits_snippet': old_neg_hits_snippet,
        'tier4_pass_OLD_rules': tier4_pass_old,
        'tier4_pass_NEW_rules_B13': tier4_pass_new,
        'auto_hits_full_body': auto_hits_full,
        'strong_neg_hits_full_body': strong_neg_hits_full,
        'old_neg_hits_full_body': old_neg_hits_full,
    }


def _render_report(email_dict: dict, tiers: dict):
    print('=' * 80)
    print(f"FILE: {os.path.basename(email_dict['path'])}")
    print(f"  Subject: {email_dict['subject']!r}")
    print(f"  From:    {email_dict['from']!r}")
    print(f"  Domain:  {email_dict['sender_domain']!r}")
    print(f"  Snippet (first 250 of body): {email_dict['snippet'][:140]!r}...")
    print()

    print("  SCANNER VERDICT (no DB / no Gmail labels — labels checked separately):")
    if tiers['excluded_by_tier_2']:
        print(f"    [TIER 2] EXCLUDED — sender domain matches: {tiers['excluded_reason']}")
        print("    -> Email never reaches Tier 4. Hard suppressed.")
        return

    print(f"    [TIER 4 inputs — checked against sender+subject+snippet]")
    print(f"      AUTO_INCLUDE matches: {tiers['auto_hits_snippet'] or 'NONE'}")
    print(f"      STRONG_NEGATIVE (B-13): {tiers['strong_neg_hits_snippet'] or 'NONE'}")
    print(f"      OLD NEGATIVE (pre B-13): {tiers['old_neg_hits_snippet'] or 'NONE'}")

    old_v = tiers['tier4_pass_OLD_rules']
    new_v = tiers['tier4_pass_NEW_rules_B13']
    print()
    print(f"    UNDER OLD RULES:  Tier 4 auto-include = {old_v}")
    print(f"    UNDER B-13 RULES: Tier 4 auto-include = {new_v}")
    if (not old_v) and new_v:
        print("    *** B-13 IS WHAT FIXES THIS EMAIL ***")
    elif old_v and new_v:
        print("    -> Both rule sets auto-include. Tier 4 was NOT the blocker.")
    elif (not old_v) and (not new_v):
        print("    -> NEITHER rule set auto-includes via Tier 4. Email would fall")
        print("       through to Tier 5 (learned senders) or Tier 6 (CATEGORY_PROMOTIONS drop).")
        print("       If Gmail labeled this CATEGORY_PROMOTIONS, it would have been SUPPRESSED.")

    # Optional: full-body diagnostic
    if tiers['auto_hits_full_body'] != tiers['auto_hits_snippet']:
        print()
        print(f"    [DIAGNOSTIC — full body, not used by Tier 4]")
        print(f"      AUTO_INCLUDE in full body: {tiers['auto_hits_full_body']}")
        print(f"        ^^ These are SIGNALS Tier 4 doesn't see because they're past the snippet cut.")
    if tiers['strong_neg_hits_full_body'] != tiers['strong_neg_hits_snippet']:
        print(f"      STRONG_NEGATIVE in full body: {tiers['strong_neg_hits_full_body']}")


def main(argv):
    if len(argv) < 2:
        print("Usage: python scripts/trace_scanner.py <path-or-glob>")
        print("Example: python scripts/trace_scanner.py '/Users/alix/Downloads/*Paperless*.eml'")
        sys.exit(1)

    pattern = argv[1]
    if os.path.isdir(pattern):
        paths = sorted(glob.glob(os.path.join(pattern, '*.eml')))
    else:
        paths = sorted(glob.glob(pattern))

    if not paths:
        print(f"No .eml files matched: {pattern!r}")
        sys.exit(1)

    print(f"Tracing {len(paths)} email(s) through smart_scanner tiers...")
    print()

    for path in paths:
        try:
            ed = _parse_eml(path)
            tr = _check_tiers(ed)
            _render_report(ed, tr)
            print()
        except Exception as e:
            print(f"FAILED to parse {path}: {e}")
            import traceback
            traceback.print_exc()


if __name__ == '__main__':
    main(sys.argv)
