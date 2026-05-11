"""Dry-run for the Tier 4 AUTO_INCLUDE_KEYWORDS expansion (May 11 2026 batch).

Tests the impact of adding 22 new phrases to
smart_scanner.AUTO_INCLUDE_KEYWORDS. For each candidate keyword, scans
the last N days of processed_emails and reports per-keyword:

  * total       — emails where the new keyword fires (in lowercased
                  sender+subject; see snippet caveat below)
  * already     — of those, how many already have a different existing
                  AUTO_INCLUDE_KEYWORD match (the addition changes
                  nothing for these)
  * newly       — total minus already (emails the addition would newly
                  cause to consider for auto-include)
  * neg_blkd    — of newly, how many also match a NEGATIVE_KEYWORD and
                  would therefore NOT auto-include even after this
                  addition (the safety gate that catches "unsubscribe"
                  / "view in browser" / "your invoice" style marketing)
  * net         — newly minus neg_blkd (the true net delta — but a
                  CONSERVATIVE FLOOR because we don't have snippets;
                  see caveat below)
  * t2.5        — of newly, how many come from a sender domain already
                  covered by the Tier 2.5 activity-platform allowlist.
                  Those would already auto-include via Tier 2.5; the
                  Tier 4 addition is not adding new coverage there.
  * mkt         — of newly, how many have a marketing-looking sender
                  local-part (newsletter@, marketing@, news@, info@)
                  from a non-platform domain. High counts signal
                  the keyword is leaking toward newsletters.

For three "watch list" keywords (teacher gifts, teacher appreciation,
end of year gift), additionally shows two extra sample buckets:
  1. Samples of net-new matches (what would auto-include based on
     subject+sender, modulo the snippet caveat)
  2. Samples that WOULD have fired but were blocked by NEGATIVE_KEYWORDS
     in the subject (rare — most marketing footers are in the snippet)

============================================================
IMPORTANT CAVEAT — processed_emails has no snippet column:
============================================================

Production Tier 4 matches against `sender + subject + snippet`. The
processed_emails table stores subject and sender but NOT the snippet,
so this dry-run is necessarily working with a subset of what
production sees. Two implications:

  (a) "newly" and "net" counts are a FLOOR — production would catch
      more (matches that appear only in the snippet body).
  (b) "neg_blkd" counts are an EVEN HARDER under-estimate, because
      negative keywords like "unsubscribe from" / "view in browser"
      almost only ever appear in snippet footers, not subjects. So
      if you see neg_blkd=0 for a marketing-prone keyword like
      "teacher appreciation," that does NOT mean production would
      fail to filter the marketing variants — it almost certainly
      would via the snippet. Eyeball the "sender" column of the
      net-new samples instead: if the senders are obviously brands
      (sale@etsy.com, marketing@hallmark.com), assume NEGATIVE_KEYWORDS
      catches them in production.

Read-only against the SQLite file. Open in immutable URI mode so even
an accidental write would fail.

Usage on Render shell:

    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/dryrun_tier_4_keyword_expansion.py

Optional --days N to widen or narrow the window (default 90).
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys

# Reuse the production domain extractor so the dry-run cannot drift
# from runtime parsing. sender_utils has no heavy deps (just `re`).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sender_utils import extract_domain


# ============================================================
# Sync-by-hand mirrors of smart_scanner.py constants.
# Inlined so this script can run without importing smart_scanner
# (which pulls in anthropic + googleapi at module top). If you change
# any of these in production code, update them here too.
#
# Sources as of 2026-05-11:
#   EXISTING_AUTO_INCLUDE      smart_scanner.AUTO_INCLUDE_KEYWORDS (lines 321-447)
#   NEGATIVE_KEYWORDS          smart_scanner.NEGATIVE_KEYWORDS    (lines 458-463)
#   ACTIVITY_PLATFORM_DOMAINS  sender_utils.ACTIVITY_PLATFORM_DOMAINS
# ============================================================

EXISTING_AUTO_INCLUDE = [
    'permission slip', 'field trip', 'picture day', 'school closed',
    'no school', 'snow day', 'half day', 'early dismissal', 'report card',
    'spirit day', 'spirit week', 'pajama day', 'book fair', 'science fair',
    'spelling bee', 'field day', 'school supply list', 'back to school night',
    'kindergarten', 'preschool', 'elementary', 'middle school',
    'school lunch', 'lunch balance', 'school bus', 'bus route',
    'school uniform', 'homeroom', 'recess', 'missing assignment',
    'school nurse', 'iep meeting', '504 meeting', 'head lice',
    'lockdown', 'shelter in place',
    'preschool open house', 'kindergarten registration',
    'elementary registration', 'middle school registration',
    'high school registration', 'school of record',
    'your child', 'your son', 'your daughter', 'your student',
    'your camper', 'your player', 'your athlete', 'your dancer',
    'your swimmer', 'your scout', 'your teen',
    'dear families', 'dear parents', 'dear caregivers',
    'pta ', 'pto ', 'ptsa', 'booster club',
    'cub scouts', 'girl scouts', 'boy scouts', 'brownie troop',
    'little league', '4-h',
    'parents association', 'parent association',
    'parent portal', 'family portal',
    'parentsquare', 'classdojo', 'konstella', 'brightwheel',
    'seesaw', 'bloomz', 'myschoolbucks', 'schoolcafe',
    'signupgenius', 'schoolmessenger', 'powerschool',
    'classroom.google.com', 'classroom-noreply',
    'teacherlists', 'scoutbook', 'teamsnap', 'sportsengine',
    'gamechanger', 'leagueapps', 'jackrabbitclass', 'iclasspro',
    'campminder', 'campbrain', 'campdoc',
    'lifetouch', 'mylifetouch',
    'tadpoles', 'himama', 'lillio', 'childpilot',
    'flocknote',
    'veracross', 'operoo', 'membershiptoolkit', 'membership toolkit',
    'finalsite', 'blackbaud', 'smart tuition',
    'sycamore school', 'renweb', 'gradelink', 'edsby',
    'facts family portal', 'factsmgt',
    'wssl', 'soccer stars', 'super soccer stars', 'i9 sports',
    'pop warner', 'youth athletes united',
    'asphalt green', 'asphaltgreen',
    'bluesombrero', 'activityhero', 'hisawyer.com', 'sawyer.com',
    'coursestorm', 'usa football', 'usa hockey', 'usa swimming',
    'us youth soccer', 'membersolutions',
    'baseball game', 'soccer game', 'soccer practice',
    'basketball game', 'basketball practice', 'hockey practice',
    'lacrosse practice', 'volleyball practice', 'football practice',
    'cheerleading practice', 'gymnastics class', 'karate class',
    'martial arts class', 'figure skating', 'ice skating lesson',
    'tennis lesson', 'swim lesson', 'swim meet', 'track meet',
    'wrestling match', 'cross country', 'fencing class',
    'rowing practice', 'rock climbing',
    'violin lesson', 'piano lesson', 'guitar lesson', 'drum lesson',
    'voice lesson', 'singing lesson',
    'music school', 'music academy', 'youth orchestra', 'youth band',
    'youth choir', 'suzuki', 'school of rock', 'kindermusik',
    'dance studio', 'dance class', 'jazz class', 'tap class',
    'modern dance', 'musical theater', 'ballet class',
    'tiny dancers', 'recital fee',
    'drama class', 'theater class', 'theatre class',
    'choir practice', 'band practice', 'orchestra practice',
    'art class', 'pottery class', 'robotics team', 'coding class',
    'chess club', 'stem class',
    'tutoring center', 'private tutor', 'reading tutor', 'math tutor',
    'writing tutor', 'sat tutor', 'act tutor', 'test prep',
    'homework help',
    'kumon', 'mathnasium', 'sylvan', 'huntington learning',
    'code ninjas', 'outschool', 'varsity tutors',
    'summer camp', 'day camp', 'sleepaway camp', 'overnight camp',
    'specialty camp', 'stem camp', 'arts camp', 'sports camp',
    'camp registration', 'camp packing', 'cabin assignment',
    'campfire usa', 'cit program',
    'sunday school', 'hebrew school', 'ccd', 'confirmation class',
    'vacation bible', 'bar mitzvah', 'bat mitzvah', 'first communion',
    'faith formation', 'youth group',
    'shulcloud', 'awana', 'trail life', 'american heritage girls',
    'merit badge', 'court of honor', 'belt test',
    'college prep', 'campus visit', 'common app', 'fafsa',
    'college board', 'psat', 'sat prep', 'act prep',
    'aftercare', 'before care', 'after-school program',
    'extended day', 'latchkey', 'daily report', 'incident report',
    'evite.com', 'paperlesspost.com', 'partiful.com', 'punchbowl.com',
    'rsvpify.com', 'birthday party', 'playdate',
    'spring show', 'winter concert', 'fall festival',
    'practice schedule', 'team photo',
    'parent-teacher conference', 'parent conference',
    'enrollment', 'registration open', 'tuition',
    'fun run', 'spirit wear', 'school fundraiser',
    'pediatric', 'well child', 'well visit', 'well-baby', 'well baby',
    'well-toddler', 'well toddler', 'immunization',
    'orthodontist', 'braces', 'speech therapy', 'occupational therapy',
    'booster shot',
    'speech eval', 'ot eval', 'pt eval', 'developmental eval',
    'early intervention', 'audiologist',
    'pediatric dentist', 'pediatric eye',
    'cpse', 'iep ', '504 plan', 'ifsp',
    'child psychiatrist', 'child psychologist', 'child therapist',
    'hopskipdrive', 'zum app', 'kid rideshare',
    'miss rachel', 'dancewithmissrachel', 'ms rachel',
    'toddler class', 'mommy and me', 'daddy and me',
    'yearbook', 'snack duty', 'carpool',
    'volunteer sign up', 'class parent',
    '.k12.',
]

NEGATIVE_KEYWORDS = [
    'unsubscribe from', 'your order has shipped', 'your payment',
    'your subscription', 'manage preferences', 'view in browser',
    'auto-reply', 'automatic reply', 'out of office',
    'your invoice', 'your receipt', 'your order',
]

ACTIVITY_PLATFORM_DOMAINS = [
    "signupgenius.com", "classdojo.com", "remind.com", "teamsnap.com",
    "sportsengine.com", "gomotionapp.com", "jackrabbitclass.com",
    "jackrabbittech.com", "hisawyer.com", "seesaw.me", "brightwheel.com",
    "procaresoftware.com", "operoo.com", "membershiptoolkit.com",
]


# ============================================================
# The 22 candidate phrases under test (May 11 2026)
# ============================================================

ADDITIONS = [
    # Snack/food coordination
    "snack week",
    "snack signup",
    "snack rotation",
    "snack schedule",
    "snack volunteer",
    # Class parent / room parent roles
    "room parent",
    "class mom",
    "room mom",
    "room rep",
    # Field trip coordination
    "chaperone signup",
    # General volunteer coordination
    "volunteer slot",
    "volunteer signup",
    "parent volunteer",
    # School activities
    "lunch duty",
    "lunch helper",
    "classroom potluck",
    "classroom celebration",
    "teacher gifts",         # watch list
    "teacher appreciation",  # watch list
    "end of year gift",      # watch list
    # Conference scheduling
    "parent teacher conference slot",
    # School day patterns
    "dress up day",
]

WATCH_LIST = {
    "teacher gifts",
    "teacher appreciation",
    "end of year gift",
}

MARKETING_LOCAL_PARTS = {"newsletter", "marketing", "news", "info"}

_ADDR_RE = re.compile(r'<?([\w.+\-]+)@([\w.\-]+)>?')


# ============================================================
# Helpers
# ============================================================

def is_tier_2_5_domain(sender: str) -> bool:
    """True if the sender's extracted domain would have already been
    auto-included by Tier 2.5 (substring match against the activity-
    platform allowlist)."""
    domain = extract_domain(sender or "")
    if not domain:
        return False
    return any(p in domain for p in ACTIVITY_PLATFORM_DOMAINS)


def looks_marketing(sender: str) -> bool:
    """True if the sender's local part is one of newsletter/marketing/
    news/info AND the domain is NOT an activity platform. Activity-
    platform info@ addresses (info@signupgenius.com) are legitimate
    and not flagged."""
    s = (sender or "").lower()
    m = _ADDR_RE.search(s)
    if not m:
        return False
    local, domain = m.group(1), m.group(2)
    if any(p in domain for p in ACTIVITY_PLATFORM_DOMAINS):
        return False
    return local in MARKETING_LOCAL_PARTS


def open_db_readonly(db_path: str) -> sqlite3.Connection:
    """Open SQLite in immutable URI mode so even an accidental write fails."""
    uri = f"file:{db_path}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# ============================================================
# Main
# ============================================================

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=90,
                    help="Window of processed_emails to scan (default 90).")
    args = ap.parse_args()

    db_path = os.environ.get("DATABASE_PATH") or "data/dailynest.db"
    if not os.path.exists(db_path):
        print(f"DB not found: {db_path}", file=sys.stderr)
        return 1

    conn = open_db_readonly(db_path)
    cur = conn.cursor()

    cur.execute(
        f"""
        SELECT pe.sender, pe.subject
          FROM processed_emails pe
         WHERE pe.processed_at >= datetime('now', '-{int(args.days)} days')
        """
    )
    rows = cur.fetchall()
    conn.close()

    stats = {kw: {
        "total": 0,
        "already": 0,
        "newly": 0,
        "neg_blkd": 0,
        "t25": 0,
        "mkt": 0,
        "samples": [],          # net-new samples (subject, sender)
        "blocked_samples": [],  # watch-list-only: blocked-by-negative samples
    } for kw in ADDITIONS}

    total_scanned = 0

    for r in rows:
        total_scanned += 1
        sender = (r["sender"] or "").lower()
        subject = r["subject"] or ""
        text = f"{sender} {subject}".lower()

        any_existing = any(kw in text for kw in EXISTING_AUTO_INCLUDE)
        any_negative = any(kw in text for kw in NEGATIVE_KEYWORDS)

        for kw in ADDITIONS:
            if kw not in text:
                continue
            s = stats[kw]
            s["total"] += 1
            if any_existing:
                s["already"] += 1
                continue
            s["newly"] += 1
            if any_negative:
                s["neg_blkd"] += 1
                if kw in WATCH_LIST and len(s["blocked_samples"]) < 5:
                    s["blocked_samples"].append((subject, sender))
                continue
            if is_tier_2_5_domain(sender):
                s["t25"] += 1
            if looks_marketing(sender):
                s["mkt"] += 1
            sample_cap = 5 if kw in WATCH_LIST else 3
            if len(s["samples"]) < sample_cap:
                s["samples"].append((subject, sender))

    print(f"== Tier 4 keyword-expansion dry-run ({args.days}-day window) ==")
    print(f"Total emails scanned: {total_scanned}")
    print(f"Candidate keywords:   {len(ADDITIONS)}")
    print()
    print("CAVEAT: processed_emails has no snippet column. Production")
    print("Tier 4 matches sender+subject+snippet; this script matches")
    print("sender+subject only. 'newly' and 'net' are floors; 'neg_blkd'")
    print("is an even harder under-estimate (unsubscribe footers live in")
    print("the snippet body). For the watch list, judge marketing risk by")
    print("eyeballing the sender column of the net-new samples below.")
    print()

    print("-- Per-keyword breakdown --")
    print(f"   {'keyword':<36} {'total':>6} {'newly':>6} {'neg_blkd':>9} {'net':>5} {'t2.5':>5} {'mkt':>4}")
    for kw in ADDITIONS:
        s = stats[kw]
        net = s["newly"] - s["neg_blkd"]
        marker = " *" if kw in WATCH_LIST else "  "
        print(f"{marker} {kw:<36} {s['total']:>6} {s['newly']:>6} "
              f"{s['neg_blkd']:>9} {net:>5} {s['t25']:>5} {s['mkt']:>4}")
    print()
    print("Legend:")
    print("  *        = watch-list keyword")
    print("  total    = all matches (whether existing keyword also matched)")
    print("  newly    = matches with NO existing AUTO_INCLUDE_KEYWORD")
    print("  neg_blkd = of newly, blocked by NEGATIVE_KEYWORDS (under-counted)")
    print("  net      = newly - neg_blkd (floor estimate of new auto-includes)")
    print("  t2.5     = of newly, sender on Tier 2.5 activity-platform list")
    print("  mkt      = of newly, sender local-part newsletter/marketing/news/info")
    print()

    print("-- High-risk flags --")
    flags = 0
    for kw in ADDITIONS:
        s = stats[kw]
        if s["newly"] == 0:
            continue
        t25_pct = 100.0 * s["t25"] / s["newly"]
        mkt_pct = 100.0 * s["mkt"] / s["newly"]
        if t25_pct > 50:
            print(f"  Tier 2.5 overlap >50%: {kw!r} ({t25_pct:.0f}%) — already covered by Tier 2.5, not new coverage")
            flags += 1
        if mkt_pct > 25:
            print(f"  Marketing sender >25%: {kw!r} ({mkt_pct:.0f}%) — leaking toward newsletter/marketing senders")
            flags += 1
    if flags == 0:
        print("  (no keywords tripped the >50% Tier 2.5 or >25% marketing thresholds)")
    print()

    print("-- Net-new samples per keyword (up to 3, or 5 for watch list) --")
    for kw in ADDITIONS:
        s = stats[kw]
        marker = " *" if kw in WATCH_LIST else "  "
        print(f"{marker} {kw}:")
        if not s["samples"]:
            print(f"      (no net-new auto-includes)")
            continue
        for subj, sndr in s["samples"]:
            print(f"      - {subj[:90]} | {sndr[:60]}")
    print()

    print("-- Watch-list deep-dive: NEGATIVE_KEYWORDS-blocked samples --")
    print("Subject-only blocks only. Most marketing emails have their")
    print("unsubscribe/manage-preferences footer in the snippet, which")
    print("THIS SCRIPT CANNOT SEE — so empty results here do NOT mean")
    print("production also fails to filter them. Use the sender column")
    print("in the net-new samples above to judge marketing exposure.")
    print()
    for kw in ADDITIONS:
        if kw not in WATCH_LIST:
            continue
        s = stats[kw]
        print(f"  {kw}:")
        if not s["blocked_samples"]:
            print(f"      (no NEGATIVE_KEYWORD-in-subject blocks found)")
            continue
        for subj, sndr in s["blocked_samples"]:
            print(f"      - {subj[:90]} | {sndr[:60]}")
    print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
