"""
Smart email scanner that uses AI to automatically detect kid-related emails.
No whitelist needed - Claude figures out what's relevant.
"""

import json
import os
import re
from datetime import datetime, timedelta
from typing import List, Dict, Any

import anthropic
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from gmail_client import GmailClient


# ============ A1 DISMISS-RULE CONSTANTS (gate-2 approved) ============
# When a user has dismissed DISMISS_RULE_THRESHOLD items from the same
# sender_domain in the last DISMISS_RULE_WINDOW_DAYS, the next email from
# that domain skips the LLM classifier entirely and is auto-suppressed.
# User behavior overrides AI prior — see Tier 0 in _keyword_pre_filter.
#
# Tuning notes: threshold and window are intentionally constants, not config.
# Kill criterion evaluated ~June 5 2026: if A1-on cohort shows <15% dismiss-rate
# reduction vs A1-off, revisit these values before pivoting away from A1.
DISMISS_RULE_THRESHOLD = 3
DISMISS_RULE_WINDOW_DAYS = 30

# Personal email domains the dismiss-rule does NOT apply to. Reasoning:
# multiple unrelated senders share these domains (a coach@gmail.com, a
# friend@gmail.com, a school principal who happens to use a personal
# account). 3 dismissals from gmail.com don't generalize to the next
# gmail.com sender. Institutional domains are sender-scoped — those work.
#
# Note: kid_discovery.PERSONAL_DOMAINS is a broader set for a different
# purpose (kid-name detection on threaded mail). Keeping these separate
# so each rule's scope is independently tunable.
PERSONAL_DOMAINS = {
    'gmail.com', 'yahoo.com', 'hotmail.com', 'icloud.com',
}


# Skip bindings in learned_senders auto-decay after this many days of
# no fresh AI rejection. Without expiry, a one-time AI miss permanently
# silences a domain (the Lyla-shape failure documented May 8 2026 audit).
# With 90-day TTL, the binding stays active as long as the AI keeps
# rejecting (auto-learn refreshes last_seen on every rejection), but a
# domain that escapes rejection long enough to clear the window gets
# re-evaluated on the next email. 90 days clears the longest realistic
# stretch of school silence (US summer break is 10-12 weeks ≈ 70-84
# days) plus a buffer. Positive bindings (school: and kid_relevant)
# are NOT subject to this expiry.
SKIP_TTL_DAYS = 90


# Tokens dropped during school-name tokenization for the school-token
# tier. These appear in many school names but contribute nothing to
# identity. Stripping them lets the compressed form ("brooklynfriends"
# from "Brooklyn Friends School") match the school's actual domain
# ("brooklynfriends.org") without false positives from the suffix
# words alone.
SCHOOL_TOKEN_INSTITUTIONAL_SUFFIXES = {
    'school', 'schools', 'academy', 'preparatory', 'prep',
    'day', 'country', 'of', 'the', 'and',
}


# Kid first names that are also common English words or widely-known
# proper nouns. When a registered child has one of these as their first
# name, the kid-name tier (Tier 3.5 in _keyword_pre_filter) requires
# an AUTO_INCLUDE keyword to also be present in the same email before
# firing. Otherwise the scanner would false-include on "Mason jar",
# "Jay Leno", "Riley The Movie", "Hayes Hotel reservation", etc.
# Names NOT on this list are specific enough that a bare word-boundary
# match is safe.
COMMON_WORD_KID_NAMES = {'jay', 'mason', 'hayes', 'riley', 'nash'}


# Phase 2 of the trust-window filter. When this env var is truthy AND
# the scanning user is in LUP_DIGEST_ALLOWLIST_INTENDED (re-used for the
# rollout so the same 5 friendlies validate both filtering systems), two
# end-of-cascade suppression tiers fire:
#   Tier 6   — drop emails carrying Gmail's CATEGORY_PROMOTIONS label.
#   Tier 6.5 — drop emails whose subject matches the high-precision
#              promo regex below (catches the long tail of bulk
#              marketers Gmail doesn't label).
# Both run only AFTER every positive auto-include tier has rejected the
# email, so the safety net is implicit. Env-flag-gated and allowlist-
# scoped so the founder can ramp / roll back from the Render dashboard
# without a redeploy. See LUP.md for the same rollout pattern. Read at
# call time so a Render env-var flip applies on the next scan run, not
# the next deploy.
def _promotions_hard_suppress_enabled() -> bool:
    from user_config import env_flag
    return env_flag('PROMOTIONS_HARD_SUPPRESS_ENABLED', default_on=False)


def _skip_amnesty_enabled() -> bool:
    """Default-OFF flag for the back-to-school Tier 5 skip amnesty (finding
    #1). When ON *and* today falls in the Aug 15 - Sep 30 window, learned-skip
    bindings are NOT ENFORCED AT ALL: every email from every skip-bound domain
    goes to the AI on every scan for the whole window (not once per domain —
    the branch ignores last_seen). Cost/noise tradeoff is deliberate: over-
    route to the AI for six weeks rather than silently drop September school
    mail; the AI's rejections keep re-learning via auto-learn and the bindings
    resume enforcement Oct 1. OFF by default — flip SKIP_AMNESTY_ENABLED=1 in
    Render deliberately in August. Read at call time so the flip applies on
    the next scan, no redeploy. Plain-bool idiom (unset = OFF)."""
    from user_config import env_flag
    return env_flag('SKIP_AMNESTY_ENABLED', default_on=False)


def _in_back_to_school_window(today=None) -> bool:
    """True if `today` (a date; defaults to date.today()) falls within the
    Aug 15 - Sep 30 back-to-school amnesty window, inclusive of both
    endpoints. User-agnostic — the window is a fixed calendar range, not
    per-user. Aug 14 and Oct 1 are OUT of the window."""
    from datetime import date as _date
    if today is None:
        today = _date.today()
    m, d = today.month, today.day
    if m == 8:
        return d >= 15
    if m == 9:
        return True
    return False


def _marketing_leak_fix_enabled() -> bool:
    """Default-OFF kill switch for the retail/promo LEAK pre-AI drop tier
    (2026-06-28 founder leak report: Dick's golf-ball promo, Instacart $10-off
    coupon, Tordre apparel leaked into digests as events + the AI narrative).
    When on, the scanner drops residue mail from known national retail brands
    or with a high-precision promo subject (non-school senders only) BEFORE the
    AI classifier — so these never become events / narrative / General School.
    OFF by default; flip MARKETING_LEAK_FIX_ENABLED=1 in Render to enable.
    Read at call time so the flip applies on the next scan, no redeploy."""
    from user_config import env_flag
    return env_flag('MARKETING_LEAK_FIX_ENABLED', default_on=False)


def _capture_log_enabled() -> bool:
    """Whether the scanner records its per-email drop/capture verdicts into
    capture_log (the feed for the recall drop-review net). Default ON — the
    write is one cheap batched INSERT per scan. CAPTURE_LOG_ENABLED is a
    fail-fast kill switch in case it ever causes write contention on the
    single SQLite writer; set it to 0/false/no/off to disable. Read at call
    time so a Render env flip takes effect on the next scan, no redeploy."""
    raw = os.environ.get('CAPTURE_LOG_ENABLED', '').strip().lower()
    if raw == '':
        return True  # default ON
    return raw in ('1', 'true', 'yes', 'on')


def _source_ledger_enabled() -> bool:
    """Whether the scanner annotates each CAPTURED processed_emails row with its
    terminal disposition + winning tier (Amendment C1 source disposition
    ledger). Default OFF — ships dark. When ON, mark_email_processed also
    writes disposition='captured' + the tier into new columns; this is pure
    annotation of rows that already exist, so it never changes which emails are
    deduped. SOURCE_LEDGER_ENABLED=1/true/yes/on to enable. Read at call time so
    a Render env flip takes effect on the next scan, no redeploy."""
    raw = os.environ.get('SOURCE_LEDGER_ENABLED', '').strip().lower()
    return raw in ('1', 'true', 'yes', 'on')


# Tier 6.5 subject-line promo regex. Each alternation is a strong-enough
# tell that a single match is sufficient to suppress an email that has
# already been rejected by every positive auto-include tier above. Tuned
# conservatively from the May 2026 PromotionsShadow sample — patterns
# here mean nearly-certain marketing, not "might be marketing." Long-tail
# subjects without these tells (e.g., "Hello, stripe season", "New
# Arrivals") are intentionally NOT caught by this regex and fall through
# to the AI classifier. Add to this list only after observing the new
# false-negative pattern in production telemetry.
import re as _re_promo_subject
# PURE-RETAIL tells. Each alternation here is retail on its own — no kid/school/
# camp email uses this phrasing — so a single match suppresses. Discount math,
# BOGO, sitewide, shop/buy-now, new-collection, clearance, rewards-bait, VIP.
_SUBJECT_PROMO_REGEX = _re_promo_subject.compile(
    r'(?:\b\d{1,3}\s*%\s*off\b)'                             # 20% off / 60 % off
    r'|(?:\b(?:up\s+to|extra)\s+\d{1,3}\s*%\b)'              # up to 50% / extra 25%
    r'|(?:\bbogo\b)'                                         # BOGO
    r'|(?:\bsitewide\b)'                                     # sitewide sale
    r'|(?:\bsale\s+(?:ends?|just\s+got)\b)'                  # sale ends / sale just got better
    r'|(?:\b\$\d+\s*off\b)'                                  # $20 off
    r'|(?:\bsave\s*\$\d+\b)'                                 # save $50
    r'|(?:\blimited[\s\-]time\s+offer\b)'                    # limited-time offer
    # B-23 expansion (2026-05-29 marketing audit)
    r'|(?:\bflash\s+(?:sale|deal)\b)'                        # flash sale / flash deal
    r'|(?:\b(?:exclusive|sneak)\s+(?:preview|peek|access)\b)'# sneak peek / exclusive access
    r'|(?:\b(?:shop|buy|order)\s+now\b)'                     # shop now / buy now
    r'|(?:\bnew\s+collection\b)'                             # new collection
    r'|(?:\blimited\s+(?:quantity|stock|edition)\b)'         # limited quantity/stock/edition
    r'|(?:\bfree\s+(?:shipping|gift)\b)'                     # free shipping / free gift
    r'|(?:\b\d+\s*%\s+(?:off|discount)\b)'                   # 30% discount
    r'|(?:\bclearance\b)'                                    # clearance
    r'|(?:\bgift\s*card\s+(?:earned|sent|available)\b)'      # rewards-bait
    r'|(?:\bvip\s+(?:event|access|preview|sale)\b)',         # VIP event / VIP sale
    _re_promo_subject.IGNORECASE,
)

# URGENCY tells that ALSO fire on real September school deadlines (finding #4):
# 'Final day to turn in emergency contact forms', 'Last chance: fall soccer
# sign-ups close tonight', 'Free trial week - fall classes now open'. The
# 2026-06-28 adversarial review condemned exactly this tell set when it removed
# the parallel Tier 6.7 subject path. So these suppress ONLY when a retail
# co-signal (below) appears in the SAME subject — otherwise they route to the AI.
_SUBJECT_URGENCY_REGEX = _re_promo_subject.compile(
    r'(?:\b(?:last|final)\s+(?:day|chance|hours?)\b)'        # last day / final hours
    r'|(?:\bfree\s+trial\b)'                                 # free trial
    r'|(?:\b(?:hurry|don\'?t\s+miss\s+out)\b)',              # hurry / don't miss out
    _re_promo_subject.IGNORECASE,
)

# Retail co-signal: an explicit commerce word. Used to qualify the urgency
# tells above so 'last chance' on a forms deadline stays, while 'last chance:
# 40% off sitewide' still drops. Kept narrow and retail-specific on purpose.
_SUBJECT_RETAIL_SIGNAL_REGEX = _re_promo_subject.compile(
    r'(?:\b\d{1,3}\s*%\s*(?:off|discount)\b)'
    r'|(?:\b\$\d+\s*off\b)'
    r'|(?:\bsave\s*\$\d+\b)'
    r'|(?:\bbogo\b)'
    r'|(?:\bsitewide\b)'
    r'|(?:\bclearance\b)'
    r'|(?:\b(?:on\s+)?sale\b)'
    r'|(?:\bshop\b)'
    r'|(?:\bcoupon\b)'
    r'|(?:\bpromo\s*code\b)'
    r'|(?:\bdeal\b)',
    _re_promo_subject.IGNORECASE,
)


# Forward-prefix on a subject line ('Fwd: ...', 'FW: ...', 'Fw: ...'). Marks a
# parent's explicit hand-off of a school email from their own inbox, whitelisted
# past _exclude_own_emails's SENT-label / self-sender drop.
_re_fwd_prefix = _re_promo_subject.compile(r'^\s*(?:fwd|fw)\s*:', _re_promo_subject.IGNORECASE)


def _subject_looks_promo(subject: str) -> bool:
    """True if the subject line carries an unambiguous marketing tell.

    Two-track (finding #4): a PURE-RETAIL tell (_SUBJECT_PROMO_REGEX) matches on
    its own. An URGENCY tell (last-day / free-trial / hurry) that also fires on
    real September school deadlines only counts when a retail co-signal appears
    in the same subject — otherwise it falls through to the AI classifier."""
    if not subject:
        return False
    if _SUBJECT_PROMO_REGEX.search(subject):
        return True
    if (_SUBJECT_URGENCY_REGEX.search(subject)
            and _SUBJECT_RETAIL_SIGNAL_REGEX.search(subject)):
        return True
    return False


# Camp-recall tier (2026-06-07): high-value "important dates" camp vocabulary.
# A camp's real logistics email (first day, schedule, drop-off, forms due,
# packing, transportation) is the single thing we must never drop. Used by the
# scanner's camp force-include tier to keep such emails out of the marketing /
# promo / learned-skip drop paths. Kept distinct from link_fetcher._CAMP_RE
# (which is a broad "is this camp-flavored at all" gate) — this is the narrower
# "is this an ACTIONABLE camp logistics email" signal.
import re as _re_camp
_CAMP_LOGISTICS_RE = _re_camp.compile(
    r'\b('
    # day milestones
    r'first\s+day|last\s+day|opening\s+day|arrival\s+day|visiting\s+day|rookie\s+day|'
    # transport
    r'drop[\s-]?off|pick[\s-]?up|dismissal|carpool|bus|transportation|travel|'
    # schedule / dates / timing
    r'daily\s+schedule|camp\s+schedule|session\s+dates?|start\s+date|new\s+dates?|dates?\s+added|'
    r'begins?|starts?|kicks?\s+off|upcoming|countdown|tomorrow|today|in\s+\d+\s+(?:days?|weeks?)|'
    r'\d+\s+(?:days?|weeks?)\s+(?:until|till|to)|weeks?\s+(?:until|till)|'
    # what to bring
    r'what\s+to\s+bring|packing\s+list|packing|bring\s+to\s+camp|'
    # forms / onboarding
    r'camper\s+forms?|health\s+forms?|medical\s+forms?|required\s+forms?|'
    r'forms?\s+(?:due|available|required|overdue|pending)|overdue\s+\w*\s*forms?|'
    r'orientation|parent\s+handbook|parent\s+guide|welcome\s+(?:packet|information|info)|'
    r'camp\s+(?:information|info|details)|information\b|details\b|'
    r'reminder|deadline|register\s+by|enroll\s+by|'
    r'camp\s+(?:starts?|begins|opens?)|week\s*1'
    r')\b', _re_camp.I)


# Retail ORDER / SHIPPING / RECEIPT notifications — a vendor-agnostic, high-precision
# transactional class (closes the gap that let "Fanatics Order Estimated Arrival"
# become a digest's first item AND subject line). Matches commerce phrasing no kid /
# school / camp event ever uses, so it blocks EVERY retailer's order mail going
# forward, not one domain at a time. Deliberately NARROW (transactional only) — it
# does NOT try to catch promotional/sale newsletters; that open-ended class is the
# judge's job (a broad promo filter drops real content like "register by 6/1" or a
# tuition $ amount). Phrases like "on its way" / bare "order"/"order form" are
# excluded on purpose (they appear in real school events / book-fair order forms).
_TRANSACTIONAL_SUBJECT_RE = _re_camp.compile(
    r'(?i)\b('
    r'estimated\s+arrival|out\s+for\s+delivery|'
    r'has\s+shipped|have\s+shipped|now\s+shipped|'
    r'order\s+(?:confirmation|confirmed|shipped|received|estimated)|'
    r'order\s+#\s*\d+|'
    r'tracking\s+(?:number|no\.?|#)|'
    r'your\s+(?:order|receipt|invoice|refund)\b|'
    r'(?:payment|shipment)\s+(?:confirmation|received)'
    r')\b')

# GOOGLE CALENDAR CANCELLATION notice (2026-06-28). Google Calendar sends event
# cancellations with the exact subject prefix "Canceled event: <title> @ <when>".
# These are calendar-SYSTEM notifications: the parent's own calendar already
# reflects the removal, so re-surfacing them in the digest is pure noise — and
# they are exactly the opaque item the parser hallucinates on (Frances: a dad's
# personal "Canceled event: SH LIRR" from a work domain became a fabricated
# "Tutoring session with Anthony Chedid," mis-tagged to a kid). High-precision:
# only Google Calendar uses this subject form. Email-based cancellations (a
# school emailing "practice cancelled") are NOT this pattern and still flow
# through rule 2g. Matches American + British spelling.
_CALENDAR_CANCEL_SUBJECT_RE = _re_camp.compile(
    r'(?i)^\s*cancell?ed\s+event:\s')


# INBOX-BASED CAMP DETECTION (2026-06-13). The scanner force-include tier ALSO
# captures mail from any of the user's DETECTED camp domains (camp_detection.py /
# detected_camps), so once a camp is detected from the family's own inbox, every
# future email from it is captured regardless of the empty children.camp field.
# This is purely ADDITIVE (force-INCLUDE can never drop anything) so it's
# low-risk. Ramped to all users 2026-06-13; the force-include load and the
# main.py detection-run hook run for any user when the env gate below is on.


def _camp_detection_enabled() -> bool:
    """Single fleet KILL switch for inbox-based camp detection.

    Ramped to all users 2026-06-13; env is the kill switch. DEFAULT ON —
    returns True unless CAMP_DETECTION_ENABLED is explicitly set to an
    off-value. Read at call time so a Render env flip takes effect on the
    next scan, no redeploy.
    """
    return (os.environ.get('CAMP_DETECTION_ENABLED', '') or '').strip().lower() \
        not in ('0', 'false', 'no', 'off')


def _camp_marketing_guard_enabled() -> bool:
    """Default-OFF flag (Track B, 2026-06-23). On = a WEAK-trigger camp
    force-include ('sender'/'logistics') that is ALSO a known marketing sender or
    promotional subject YIELDS to the normal drop tiers instead of bypassing them.

    This closes the camp-shaped-marketing leak (Art Farm / MyGym / NYC Elite — the
    identical 'Week 1 Start, Theme: X' promo that appeared in BOTH Heather's and
    Allison's digests because Tier 1.5's never-drop-a-camp-email force-include also
    force-includes camp-shaped spam). A REGISTERED/DETECTED camp ('registered'
    trigger + Tier 1.5a) is precise and is NEVER yielded. Recoverable: a yielded
    email still flows through normal classification (school-token/AI), so a real
    camp mis-shaped as marketing gets a second chance, and genuine marketing lands
    in the hidden footer. Read at call time so a Render flip is immediate."""
    return (os.environ.get('CAMP_MARKETING_GUARD', '') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


class SmartScanner:
    """
    Scans ALL emails and uses AI to identify kid-related ones.
    No configuration needed - it just figures it out.
    """

    def __init__(self, gmail_client: GmailClient, model: str = "claude-sonnet-4-6",
                 user_id: str = None, db=None):
        self.gmail = gmail_client
        self.service = gmail_client.service
        self.client = anthropic.Anthropic(timeout=120.0)
        self.model = model
        self.batch_size = 50  # Emails to classify at once
        # Optional: when provided, the scanner consults learned_senders
        # to fast-path emails from known schools (auto-include) and
        # skip emails from domains the user has implicitly classified
        # as not-kid-related.
        self.user_id = user_id
        self.db = db

    def scan(self, hours_back: int = 24) -> List[Dict]:
        """
        Scan emails and return only kid-related ones.

        1. Fetches all emails from the time window
        2. Uses Claude to classify which are kid-related
        3. Returns full content of kid-related emails
        """
        print(f"Smart scanning past {hours_back} hours of email...")

        # Fetch email metadata (not full content yet - that's expensive)
        emails_metadata = self._fetch_email_metadata(hours_back)
        print(f"  Found {len(emails_metadata)} total emails")

        if not emails_metadata:
            return []

        # Filter out DailyNest's own digest emails to prevent feedback loops
        emails_metadata = self._exclude_own_emails(emails_metadata)
        print(f"  {len(emails_metadata)} after excluding DailyNest digests")

        if not emails_metadata:
            return []

        # Pre-filter: auto-include emails with obvious kid/activity keywords
        auto_ids, remaining = self._keyword_pre_filter(emails_metadata)
        print(f"  {len(auto_ids)} auto-included by keywords, {len(remaining)} need AI classification")

        # Use Claude to classify the remaining emails
        kid_related_ids = self._classify_emails(remaining) if remaining else []
        print(f"  AI identified {len(kid_related_ids)} more kid-related emails")

        # Record every email's drop/capture verdict to capture_log (the feed
        # for the recall drop-review net). One batched INSERT, fail-open.
        try:
            self._flush_capture_log(kid_related_ids)
        except Exception as e:
            print(f"[SmartScanner] capture_log flush failed (non-fatal): {e}")

        # Merge both sets, deduplicate
        all_ids = list(set(auto_ids + kid_related_ids))

        # Fetch full content of kid-related emails
        kid_emails = self._fetch_full_emails(all_ids)
        print(f"  Total: {len(kid_emails)} kid-related emails")

        # Propagate the CAMP-TIER capture signal onto the full email dicts.
        # _keyword_pre_filter stamps `_appears_camp=True` on the METADATA dict for
        # emails force-included by a camp tier (camp_recall / registered /
        # detected-camp), but _fetch_full_emails re-fetches fresh dicts keyed by
        # ID, so that flag is lost by the time the parser sees the body. Restore
        # it from the recorded capture verdicts so the parser's camp extraction
        # fallback (CAMP_EXTRACTION_FALLBACK) can key on the tier — the Horace
        # Mann gap, where the sender carries no 'camp' token but the scanner knew
        # it was the family's camp. Fail-open: no verdicts -> no annotation.
        try:
            verdicts = getattr(self, '_capture_verdicts', None) or {}
            camp_tiers = {'camp_recall', 'camp_detected'}
            for em in kid_emails:
                v = verdicts.get(em.get('id'))
                if v and len(v) >= 2 and v[1] in camp_tiers:
                    em['_appears_camp'] = True
        except Exception as e:
            print(f"[SmartScanner] camp-tier propagation skipped (non-fatal): {e}")

        # Enrolled-camp newsletter link-follow (flag NEWSLETTER_LINK_FOLLOW,
        # default OFF). A camp that the family is ENROLLED at emails a weekly
        # "View Newsletter Here" SHELL (Ramapo Week-3: a Constant Contact
        # rs6.net redirect, zero dates in the body). Follow that link — but only
        # when enrolled + shell + same-org — and append the fetched page text to
        # the body so the parser mints the theme days like any camp guide. Runs
        # here because enrollment context (children + detected camps) is in
        # scope. Fail-open: any error leaves the body untouched.
        if self.user_id and self.db:
            try:
                import link_fetcher
                if link_fetcher._newsletter_link_follow_enabled():
                    _nl_children = self.db.get_user_children(self.user_id) or []
                    _nl_domains = getattr(self, '_detected_camp_domains', None) or set()
                    for em in kid_emails:
                        try:
                            em['body'] = link_fetcher.augment_body_with_newsletter_link(
                                em.get('body') or '',
                                em.get('sender') or '',
                                em.get('subject') or '',
                                raw_html=em.get('raw_html') or '',
                                children=_nl_children,
                                detected_camp_domains=_nl_domains,
                            )
                        except Exception as _nl_e:
                            print(f"[NewsletterLinkFollow] skipped for "
                                  f"{em.get('id')}: {_nl_e}")
            except Exception as e:
                print(f"[SmartScanner] newsletter link-follow pass failed (non-fatal): {e}")

        # S1b: re-attempt emails whose PDF failed to extract on an earlier scan,
        # even if they've since aged out of the 24h window. A school newsletter's
        # substance is its PDF; without this a one-day fetch outage would lose it
        # forever. Adds recovered emails to the parse set; bounded by an attempt
        # cap. Fail-safe.
        if self.user_id and self.db:
            try:
                self._retry_failed_pdfs(kid_emails)
            except Exception as e:
                print(f"[SmartScanner] pdf retry pass failed (non-fatal): {e}")

        # Persist each classified kid-related email to processed_emails.
        # The table is the data source for /settings/senders (the
        # auto-detected list that powers the Remove pill) and for
        # is_email_processed dedup. Without this call the table stays
        # empty in production — every user's /settings/senders shows
        # 0 senders and the sender prune feature is invisible.
        # Backstory: bug surfaced May 7 2026 when the founder hit her
        # own /settings/senders page and saw "0 senders" despite
        # weeks of digest history. mark_email_processed had been
        # defined and tested but never called from any production
        # path. Idempotent (INSERT OR REPLACE), so safe to call on
        # every scan even when the same email re-appears in a later
        # window.
        if self.user_id and self.db:
            # C1 source disposition ledger (dark by default). When on, annotate
            # each CAPTURED row with the winning tier from this scan's verdicts
            # so /admin/gap-report and the simulator can see WHY an email was
            # kept. Pure annotation — does not change which rows exist, so the
            # is_email_processed dedupe (and the recall_review / camp_lookback
            # re-examination paths that key on it) is byte-identical. Fail-open.
            _ledger_on = False
            try:
                _ledger_on = _source_ledger_enabled()
            except Exception:
                _ledger_on = False
            _verdicts = getattr(self, '_capture_verdicts', None) or {}
            for em in kid_emails:
                try:
                    _disp = _disp_reason = None
                    if _ledger_on:
                        _v = _verdicts.get(em.get('id'))
                        # verdict tuple: (verdict, tier, reason, sender, subject).
                        # These are captured emails; record 'captured' + the tier
                        # (falling back to a generic label if no verdict row, e.g.
                        # an AI-tier email finalized after the pre-filter dict).
                        _tier = (_v[1] if _v and len(_v) >= 2 else None) or 'captured'
                        _disp = 'captured'
                        _disp_reason = _tier
                    self.db.mark_email_processed(
                        email_id=em.get('id') or '',
                        subject=em.get('subject') or '',
                        sender=em.get('sender') or '',
                        user_id=self.user_id,
                        disposition=_disp,
                        disposition_reason=_disp_reason,
                    )
                except Exception as e:
                    print(f"[SmartScanner] mark_email_processed failed for {em.get('id')}: {e}")

            # Phase 1 attribution-signal extraction. Piggybacks on the
            # body-already-in-memory pass — zero extra Gmail / Claude
            # cost. Signals feed the sender-binding aggregator which
            # populates sender_kid_bindings so the parser has routing
            # priors without waiting for the user to manually correct
            # misattributions. See attribution_signals.py.
            try:
                children = self.db.get_user_children(self.user_id) or []
                if children:
                    from attribution_signals import (
                        extract_kid_signals, extract_sender_domain,
                    )
                    total_signals = 0
                    for em in kid_emails:
                        try:
                            domain = extract_sender_domain(em.get('sender') or '')
                            if not domain:
                                continue
                            sigs = extract_kid_signals(em, children)
                            if not sigs:
                                continue
                            n = self.db.log_sender_kid_signals(
                                user_id=self.user_id,
                                sender_domain=domain,
                                email_id=em.get('id') or '',
                                signals=sigs,
                            )
                            total_signals += n
                        except Exception as e:
                            print(
                                f"[SmartScanner] signal extract failed for "
                                f"{em.get('id')}: {e}"
                            )
                    if total_signals:
                        print(
                            f"[SmartScanner] logged {total_signals} attribution "
                            f"signals across {len(kid_emails)} kid-emails"
                        )
            except Exception as e:
                # Non-fatal — signal extraction MUST NOT block the digest
                # pipeline. Worst case we miss this batch's signals and
                # the next scan picks them up (idempotent).
                print(f"[SmartScanner] signal extraction batch failed (non-fatal): {e}")

        return kid_emails

    def scan_preview(self, hours_back: int = 168) -> Dict[str, Any]:
        """
        Lightweight scan that fetches metadata only, classifies emails,
        and returns a category summary (no full email fetch).
        Returns: {total: int, categories: [{name, count, senders}], emails_per_day: float}
        """
        print(f"Running scan preview for the past {hours_back} hours...")

        emails_metadata = self._fetch_email_metadata(hours_back, prefer_newest=True)
        print(f"  Found {len(emails_metadata)} total emails")

        if not emails_metadata:
            return {'total': 0, 'categories': [], 'emails_per_day': 0}

        # Filter out our own digest emails
        emails_metadata = self._exclude_own_emails(emails_metadata)
        print(f"  {len(emails_metadata)} after excluding DailyNest digests")

        if not emails_metadata:
            return {'total': 0, 'categories': [], 'emails_per_day': 0}

        # Classify and categorize in one shot
        summary = self._classify_and_categorize(emails_metadata)
        days = max(hours_back / 24, 1)
        summary['emails_per_day'] = round(summary['total'] / days, 1)

        return summary

    def _classify_and_categorize(self, emails: List[Dict]) -> Dict[str, Any]:
        """
        Use Claude to classify emails as kid-related AND assign categories.
        Returns summary with category groupings.
        """
        all_categorized = []

        for i in range(0, len(emails), self.batch_size):
            batch = emails[i:i + self.batch_size]
            batch_num = (i // self.batch_size) + 1
            total_batches = (len(emails) + self.batch_size - 1) // self.batch_size
            print(f"  Classifying batch {batch_num}/{total_batches}...")

            emails_text = self._format_for_classification(batch)

            # Per-user context block (Phase 1, Change B3, May 9 2026).
            # Same context as the main classification path so the
            # preview view (used during onboarding) sees the same
            # decisions the daily digest will see.
            user_context_block = self._build_user_context_block()
            categorize_intro = (
                "You are helping a parent filter their emails to find "
                "kid-related and family-related items. Classify each "
                "email and assign a category."
            )
            if user_context_block:
                categorize_intro += (
                    "\n\nContext for this scan:\n\n" + user_context_block.rstrip()
                )

            prompt = f"""{categorize_intro}

Here are email summaries. For each kid-related email, assign it to ONE category.

Categories to use:
- School (school newsletters, teacher emails, grades, homework, school events)
- Activities (sports, dance, music, art, camps, lessons, extracurriculars, recitals, performances, rehearsals, tournaments, ballet, baseball, soccer, gymnastics)
- Health (pediatrician, dentist, therapy, vaccinations)
- Childcare (daycare, caregiver, babysitter, afterschool)
- Social (playdates, birthday parties, invitations)
- Family (family events, family logistics involving kids)
- Other (anything kid-related that doesn't fit above)

IMPORTANT: When in doubt, INCLUDE the email. Be aggressive about including activity-related emails (dance studios, sports teams, music schools, etc.)

Skip emails that are clearly NOT kid-related (work, shopping, news, social media, banking, personal appointments for parents only).

EMAILS TO CLASSIFY:
{emails_text}

Return a JSON object with this exact structure:
{{
    "kid_related": [
        {{"id": "msg_id", "category": "School", "sender_name": "display name of sender"}},
        ...
    ]
}}

For sender_name, extract just the human-readable name (e.g., "Parkside Elementary" not "noreply@parkside.edu"). If no clear name, use the email domain.
Return ONLY the JSON, no other text."""

            try:
                response = self.client.messages.create(
                    model=self.model,
                    max_tokens=4096,
                    messages=[{"role": "user", "content": prompt}]
                )
                try:
                    from claude_usage import log as _log_claude
                    _log_claude(response, caller='scanner_preview', model=self.model,
                                 user_id=getattr(self, 'user_id', None))
                except Exception:
                    pass

                response_text = response.content[0].text.strip()

                if response_text.startswith('```'):
                    lines = response_text.split('\n')
                    end_idx = -1
                    for j, line in enumerate(lines[1:], 1):
                        if line.strip() == '```':
                            end_idx = j
                            break
                    if end_idx > 0:
                        response_text = '\n'.join(lines[1:end_idx])
                    else:
                        response_text = '\n'.join(lines[1:])

                result = json.loads(response_text)
                all_categorized.extend(result.get('kid_related', []))

            except Exception as e:
                print(f"    Classification error: {e}")
                continue

        # Group by category
        categories_map = {}
        for item in all_categorized:
            cat = item.get('category', 'Other')
            if cat not in categories_map:
                categories_map[cat] = {'name': cat, 'count': 0, 'senders': []}
            categories_map[cat]['count'] += 1
            sender = item.get('sender_name', '')
            if sender and sender not in categories_map[cat]['senders']:
                categories_map[cat]['senders'].append(sender)

        # Limit to top 3 senders per category
        categories = []
        for cat_data in sorted(categories_map.values(), key=lambda x: x['count'], reverse=True):
            cat_data['senders'] = cat_data['senders'][:3]
            categories.append(cat_data)

        return {
            'total': len(all_categorized),
            'categories': categories
        }

    # High-confidence kid keywords: auto-include (bypass AI).
    # Significantly broadened May 9 2026 (Phase 1 classification overhaul)
    # to close the coverage gaps documented in the May 8 audit. The
    # inclusion bias is intentional: cost of including a non-kid email
    # is low (parser extracts nothing), cost of rejecting a kid email
    # is high (silent failure, user never knows).
    #
    # Anchor ambiguous category words ("violin lesson" not just "violin")
    # so newsletters about classical music don't auto-include. Single
    # words are reserved for terms that are unambiguously kid-life
    # (parent-addressed phrases, kid-specific platforms, school operations).
    AUTO_INCLUDE_KEYWORDS = [
        # School operations
        'permission slip', 'field trip', 'picture day', 'school closed',
        'no school', 'snow day', 'half day', 'early dismissal', 'report card',
        'spirit day', 'spirit week', 'pajama day', 'book fair', 'science fair',
        'spelling bee', 'field day', 'school supply list', 'back to school night',
        'kindergarten', 'preschool', 'elementary', 'middle school',
        'school lunch', 'lunch balance', 'school bus', 'bus route',
        'school uniform', 'homeroom', 'recess', 'missing assignment',
        'school nurse', 'iep meeting', '504 meeting', 'head lice',
        'lockdown', 'shelter in place',
        # Education levels and registrations (added May 9 2026)
        'preschool open house', 'kindergarten registration',
        'elementary registration', 'middle school registration',
        'high school registration', 'school of record',
        # Parent-addressed phrases (unambiguous)
        'your child', 'your son', 'your daughter', 'your student',
        'your camper', 'your player', 'your athlete', 'your dancer',
        'your swimmer', 'your scout', 'your teen',
        'dear families', 'dear parents', 'dear caregivers',
        # Organizations (kid-specific)
        'pta ', 'pto ', 'ptsa', 'booster club',
        'cub scouts', 'girl scouts', 'boy scouts', 'brownie troop',
        'little league', '4-h',
        'parents association', 'parent association',
        # Parent / family portals (added May 9 2026)
        'parent portal', 'family portal',
        # School comm platforms (kid-related sender domains)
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
        # Additional school portals + comm platforms (added May 9 2026)
        'veracross', 'operoo', 'membershiptoolkit', 'membership toolkit',
        'finalsite', 'blackbaud', 'smart tuition',
        'sycamore school', 'renweb', 'gradelink', 'edsby',
        'facts family portal', 'factsmgt',
        # Sports leagues / platforms (added May 9 2026)
        'wssl', 'soccer stars', 'super soccer stars', 'i9 sports',
        'pop warner', 'youth athletes united',
        'asphalt green', 'asphaltgreen',
        'bluesombrero', 'activityhero', 'hisawyer.com', 'sawyer.com',
        'coursestorm', 'usa football', 'usa hockey', 'usa swimming',
        'us youth soccer', 'membersolutions',
        # Activities anchored (sport + practice/game/lesson) — added May 9
        'baseball game', 'soccer game', 'soccer practice',
        'basketball game', 'basketball practice', 'hockey practice',
        'lacrosse practice', 'volleyball practice', 'football practice',
        'cheerleading practice', 'gymnastics class', 'karate class',
        'martial arts class', 'figure skating', 'ice skating lesson',
        'tennis lesson', 'swim lesson', 'swim meet', 'track meet',
        'wrestling match', 'cross country', 'fencing class',
        'rowing practice', 'rock climbing',
        # Music lessons (added May 9 2026)
        'violin lesson', 'piano lesson', 'guitar lesson', 'drum lesson',
        'voice lesson', 'singing lesson',
        'music school', 'music academy', 'youth orchestra', 'youth band',
        'youth choir', 'suzuki', 'school of rock', 'kindermusik',
        # Dance (added May 9 2026)
        'dance studio', 'dance class', 'jazz class', 'tap class',
        'modern dance', 'musical theater', 'ballet class',
        'tiny dancers', 'recital fee',
        # Arts / clubs (added May 9 2026)
        'drama class', 'theater class', 'theatre class',
        'choir practice', 'band practice', 'orchestra practice',
        'art class', 'pottery class', 'robotics team', 'coding class',
        'chess club', 'stem class',
        # Tutoring (added May 9 2026)
        'tutoring center', 'private tutor', 'reading tutor', 'math tutor',
        'writing tutor', 'sat tutor', 'act tutor', 'test prep',
        'homework help',
        'kumon', 'mathnasium', 'sylvan', 'huntington learning',
        'code ninjas', 'outschool', 'varsity tutors',
        # Camps (added May 9 2026; expanded June 3 2026 for camp-guide detection)
        'summer camp', 'day camp', 'sleepaway camp', 'overnight camp',
        'specialty camp', 'stem camp', 'arts camp', 'sports camp',
        'camp registration', 'camp packing', 'cabin assignment',
        'camper guide', 'parent guide', 'packing list',
        'bunk assignment', 'session dates',
        'campfire usa', 'cit program',
        # Religious ed / scouts (added May 9 2026)
        'sunday school', 'hebrew school', 'ccd', 'confirmation class',
        'vacation bible', 'bar mitzvah', 'bat mitzvah', 'first communion',
        'faith formation', 'youth group',
        'shulcloud', 'awana', 'trail life', 'american heritage girls',
        'merit badge', 'court of honor', 'belt test',
        # College prep (added May 9 2026)
        'college prep', 'campus visit', 'common app', 'fafsa',
        'college board', 'psat', 'sat prep', 'act prep',
        # Childcare / logistics (added May 9 2026)
        'aftercare', 'before care', 'after-school program',
        'extended day', 'latchkey', 'daily report', 'incident report',
        # Birthday / social platforms (added May 9 2026)
        'evite.com', 'paperlesspost.com', 'partiful.com', 'punchbowl.com',
        'rsvpify.com', 'birthday party', 'playdate',
        # School events (added May 9 2026)
        'spring show', 'winter concert', 'fall festival',
        'practice schedule', 'team photo',
        'parent-teacher conference', 'parent conference',
        'enrollment', 'registration open', 'tuition',
        'fun run', 'spirit wear', 'school fundraiser',
        # Kid medical (specific)
        'pediatric', 'well child', 'well visit', 'well-baby', 'well baby',
        'well-toddler', 'well toddler', 'immunization',
        'orthodontist', 'braces', 'speech therapy', 'occupational therapy',
        'booster shot',
        # Kid health / therapy specifics (added May 9 2026)
        'speech eval', 'ot eval', 'pt eval', 'developmental eval',
        'early intervention', 'audiologist',
        'pediatric dentist', 'pediatric eye',
        'cpse', 'iep ', '504 plan', 'ifsp',
        'child psychiatrist', 'child psychologist', 'child therapist',
        # Kid transportation (added May 9 2026)
        'hopskipdrive', 'zum app', 'kid rideshare',
        # Specific named providers
        'miss rachel', 'dancewithmissrachel', 'ms rachel',
        'toddler class', 'mommy and me', 'daddy and me',
        # School-adjacent
        'yearbook', 'snack duty', 'snack week', 'carpool',
        'volunteer sign up', 'class parent',
        # K12 domains
        '.k12.',
    ]

    # BOOST_KEYWORDS retired May 9 2026. The list was defined but never
    # referenced in code (effectively dead). Anything kid-skewed enough
    # to be useful was folded into AUTO_INCLUDE_KEYWORDS above with
    # appropriate anchoring (e.g. "dance class" not just "dance",
    # "violin lesson" not just "violin"). Genuinely ambiguous terms
    # ("scholastic", "lego", bare activity names) intentionally left
    # for the AI classifier to judge with full user context (B3).

    # Negative keywords: demote from auto-include back to AI review
    # B-13 split: STRONG_NEGATIVE_KEYWORDS still veto Tier 4 auto-include
    # (commerce + auto-reply signals — these mean the email is NOT a
    # kid-related action). BOILERPLATE_PHRASES are Mailchimp/SendGrid
    # footer language that appears in essentially every newsletter,
    # including legitimate school newsletters. Treating them as hard
    # negatives blocks Dance with Miss Rachel, ECFS Mailchimp digests,
    # PTA newsletters, etc. from auto-including even when "your dancer"
    # / "your child" is present in the body.
    #
    # Anchor: Alix's 2026-05-29 digest missed Lucie's dance recital
    # because the Mailchimp emails carried "view in browser" + "manage
    # preferences" footer, vetoing Tier 4 auto-include. Email then fell
    # to Tier 6 and was suppressed as CATEGORY_PROMOTIONS.
    STRONG_NEGATIVE_KEYWORDS = [
        'your order has shipped', 'your payment',
        'your subscription',
        'auto-reply', 'automatic reply', 'out of office',
        'your invoice', 'your receipt', 'your order',
    ]

    BOILERPLATE_PHRASES = [
        # Mailchimp / SendGrid / Klaviyo footer language. These are not
        # negative signals — they appear in every legitimate school
        # newsletter that uses a bulk-mail platform. Kept here so the
        # AI classifier prompt or any future caller can reference them,
        # but Tier 4 no longer uses them to veto auto-include.
        'unsubscribe from', 'manage preferences', 'view in browser',
        'update your preferences',
    ]

    # Backwards-compat alias — older call sites use NEGATIVE_KEYWORDS.
    # Pointing it at STRONG_NEGATIVE_KEYWORDS keeps behavior identical
    # for those call sites: only the Tier 4 veto changes (which now uses
    # STRONG_NEGATIVE_KEYWORDS directly).
    NEGATIVE_KEYWORDS = STRONG_NEGATIVE_KEYWORDS

    # Sender domains that are NEVER kid-related (skip entirely).
    # Substring-matched against the sender field (see _keyword_pre_filter
    # tier 2), so 'amazon.com' catches auto-confirm@amazon.com,
    # ship-confirm@amazon.com, shipment-tracking@amazon.com, etc.
    #
    # INCLUSION CRITERIA (the discipline that keeps this list small):
    # An entry MUST compress more than one sender — a head retailer,
    # a platform shared by many businesses, or category infrastructure.
    # Single-business / single-campaign domains do NOT belong here;
    # those are user-level blocks via /settings/senders (blocked_senders
    # table from the May 6 sender_prune feature). The reason: every
    # bespoke domain we add is a piece of edge-case maintenance we will
    # never keep up with. One drop in an unbounded flood.
    #
    # Categories:
    #   - Pets: routine vet/grooming reminders.
    #   - Adult fitness: parent's own gym/class platforms.
    #   - Adult education: courses/networking aimed at the parent.
    #   - Real-estate marketing: listing roundups, not events to attend.
    #   - Commerce: head retailer auto-domains for order/shipping/
    #     receipt confirmations. (Added May 13 2026 after an Amazon
    #     basketball-hoop order was extracted as a "Family Bring:" item.)
    #   - Political / advocacy platforms: shared donation + event-RSVP
    #     infrastructure used across many campaigns at once. (Added
    #     May 13 2026 after a NY congressional campaign email surfaced
    #     two "Family event" items in Alix's digest. Note: we did NOT
    #     add the campaign's bespoke domain itself — that fails the
    #     inclusion criteria above.)
    #
    # ARCHITECTURAL LIMITATION: the long tail of bespoke retailer and
    # campaign domains is unbounded. This list catches only the head.
    # The long tail is handled by the A1 dismiss-rule (Tier 1 of
    # _keyword_pre_filter): after a user dismisses
    # DISMISS_RULE_THRESHOLD items from a sender_domain inside
    # DISMISS_RULE_WINDOW_DAYS, future emails from that domain are
    # auto-suppressed. A1 catches what this list misses, but only after
    # the user has rejected a few items. This list is the "no runway
    # needed" preemptive layer for the head of the distribution.
    #
    # KNOWN A1 GAP (to address in a follow-up): A1 runs above the
    # school-token tier and uses raw dismiss count (not rate, no
    # positive-signal weighting). A parent who dismisses 3 irrelevant
    # school items (PTA fundraiser, gala, etc.) could silently lose
    # the school's snow-day + permission-slip emails. The first fix is
    # a trust floor — A1 must not apply to senders whose domain matches
    # the user's registered school tokens.
    EXCLUDE_SENDER_DOMAINS = [
        'petdesk.com', 'vetsource.com', 'vetster.com',  # pets
        'classpass.com', 'peloton.com',  # adult fitness
        'coursera.org', 'udemy.com', 'linkedin.com',  # adult education
        # Real estate marketing — these are listing roundups, not events the
        # parent is attending. Excluding the domain prevents Zillow open-house
        # promo emails from being turned into calendar events.
        'zillow.com', 'redfin.com', 'realtor.com', 'streeteasy.com',
        'trulia.com', 'homes.com', 'compass.com', 'homefinder.com',
        'apartments.com', 'realestate.com',
        # Commerce — order/shipping/receipt confirmations. Substring
        # 'amazon.com' covers every Amazon auto-domain. Other retailers
        # to be added as they're reported.
        'amazon.com',
        # Political / advocacy platforms — shared donation + event-RSVP
        # infrastructure used across many campaigns. Each entry quiets
        # dozens of campaigns at once. Bespoke per-campaign domains do
        # NOT go here (see INCLUSION CRITERIA above).
        'actblue.com', 'ngpvan.com', 'mobilize.us', 'winred.com',
        # Eventbrite marketing — narrow to the `plans.eventbrite.com`
        # subdomain (post-event "rate this" surveys + recommended-events
        # roundups). The bare `eventbrite.com` and `noreply@eventbrite.com`
        # remain unfiltered for legit confirmations of events parents
        # actually booked. Added May 19 2026 after Neha's digest extracted
        # Hip-Hop Club Crawl and party-bus listings from a "Rate The Little
        # Jam Fest" marketing email.
        'plans.eventbrite.com',
        # Chuck E. Cheese marketing — narrow to `mg.chuckecheese.com`,
        # their Mailgun-routed marketing pipeline (promo emails like
        # "Memorial Day Weekend Sale ends"). The bare `chuckecheese.com`
        # remains unfiltered so real party-booking confirmations
        # ("Your party is on Friday") still come through. Added May 21
        # 2026 after Neha's digest extracted a Memorial Day sale promo
        # as a kid event.
        'mg.chuckecheese.com',
        # Customer-support platform infrastructure — agent/assignment +
        # conversation notifications are the parent's WORK, never kid-related
        # (the OOO/contact text lives in the support thread body, so no
        # subject-based detector catches them). Category infra shared by many
        # businesses, not a bespoke single-business domain. Added Jun 29 2026
        # after a Wave/Intercom "Fin assigned a conversation" wrapper minted
        # "Follow up with <work contact> who is out of office" Family to-dos.
        'intercom-mail.com',
    ]

    @staticmethod
    def _compress_school_string(school: str) -> str:
        """Tokenize a school string and produce a compressed identity
        form by concatenating the meaningful tokens. Drops common
        institutional suffixes (school, academy, prep, day, country,
        of, the, and) since those don't contribute to identity.

        Examples:
          "Brooklyn Friends School" -> "brooklynfriends"
          "Riverdale Country Day"   -> "riverdale"
          "Old orchard"             -> "oldorchard"
          "ECFS"                    -> "ecfs"
          "PS 87"                   -> "ps87"
          "PS 9"                    -> "ps9"  (caller filters by length)

        Used by the school-token tier (Tier 3 in _keyword_pre_filter)
        to match registered school strings against canonicalized sender
        domains.
        """
        if not school:
            return ''
        import re as _re_school
        # [a-z0-9]+ keeps single-char tokens like "9" in "PS 9" so the
        # compressed form matches the documented worked examples and
        # correctly handles intermediate schools like "I.S. 230" -> "is230".
        # The 4-char minimum applied at the caller is the actual safety
        # gate; the per-token minimum is unnecessary.
        tokens = _re_school.findall(r'[a-z0-9]+', school.lower())
        meaningful = [t for t in tokens
                      if t not in SCHOOL_TOKEN_INSTITUTIONAL_SUFFIXES]
        return ''.join(meaningful)

    @staticmethod
    def _domain_matches_token(domain: str, form: str) -> bool:
        """True if compressed identity `form` matches `domain`.

        Pass the RAW lowercased sender domain (hyphens intact). Two regimes:

        - len(form) >= 4: historic permissive substring behavior against the
          hyphen-stripped domain — byte-identical to the pre-2026-07-18
          matching, so no existing token matches more or fewer domains.
        - len(form) == 3 (new short tokens, e.g. 'PS 9' -> 'ps9'): boundary
          match against the RAW domain, where dots/hyphens/string edges are
          boundaries. So 'ps9' matches ps9.org, mail.ps9.org, and
          ps9-brooklyn.org (hyphen boundary), but NOT shops9inc.com.
          Deliberate false-negative tradeoff: a compound label with no
          separator (ps9brooklyn.org) does NOT match a bare 3-char token —
          the safe direction for a matcher that gates auto-include."""
        if not domain or not form:
            return False
        if len(form) >= 4:
            return form in domain.replace('-', '')
        import re as _re_dm
        pat = r'(?:^|[^a-z0-9])' + _re_dm.escape(form) + r'(?:[^a-z0-9]|$)'
        return _re_dm.search(pat, domain) is not None

    @staticmethod
    def _is_skip_binding_fresh(last_seen) -> bool:
        """True if a learned_senders skip binding's last_seen is within
        SKIP_TTL_DAYS days of now. Stale bindings return False, signaling
        that the skip should not be enforced (the email falls through to
        the AI classifier instead).

        SQLite stores TIMESTAMP DEFAULT CURRENT_TIMESTAMP as UTC-naive
        strings like '2026-05-09 04:00:00'. Compare against utcnow().
        Unparseable or empty timestamps are treated as stale so a
        corrupt row never silently locks a domain dark forever.
        """
        if not last_seen:
            return False
        try:
            if isinstance(last_seen, str):
                from datetime import datetime as _dt_parse
                # Tolerate fractional seconds and 'T' separator.
                ls_clean = last_seen.split('.')[0].replace('T', ' ')
                ls = _dt_parse.fromisoformat(ls_clean)
            else:
                ls = last_seen
        except Exception:
            return False
        from datetime import datetime as _dt_now, timedelta as _td_age
        try:
            age = _dt_now.utcnow() - ls
        except Exception:
            return False
        return age < _td_age(days=SKIP_TTL_DAYS)

    def _load_user_context(self) -> Dict:
        """Load the user's children once per scan and derive scanner-
        relevant metadata. Cached on self for the lifetime of one scan
        run so _keyword_pre_filter and _classify_emails share one DB
        call.

        Returns a dict with:
          - school_compressed_forms: list of compressed school identity
            strings (length >= 4), used by Tier 3 school-token match
          - school_strings_raw: the school strings as the user typed
            them, used by the LLM classifier prompt context block
          - kid_first_names: list of first-token first names
          - activities: sorted union of activities + keywords across
            all the user's registered children
          - safe_kid_name_pattern: compiled regex matching any kid
            first name not on the COMMON_WORD_KID_NAMES list, word-
            bounded and case-insensitive. None if no safe names.
            Used by Tier 3.5 in _keyword_pre_filter.
          - common_kid_name_pattern: compiled regex matching kid
            first names that ARE on COMMON_WORD_KID_NAMES. Tier 3.5
            requires an AUTO_INCLUDE keyword nearby before firing
            on these.

        The first four are also passed through to _build_user_context_block
        for the AI classifier prompt (Change B3).
        """
        if hasattr(self, '_user_context_cache'):
            return self._user_context_cache

        children = []
        if self.user_id and self.db:
            try:
                children = self.db.get_user_children(self.user_id) or []
            except Exception as e:
                print(f"[Scanner] Could not load children: {e}")

        school_compressed_forms = []
        school_strings_raw = []
        kid_first_names = []
        activities = set()
        # Trust-floor token set (finding #1): compressed identity forms for
        # every registered school / aftercare / activity / camp string, used
        # to bypass a Tier 5 learned-skip drop when the sender domain belongs
        # to a program the family is enrolled in. Gate lowered to >=3 (vs the
        # historic >=4 school-token gate) with domain-label word-boundary
        # matching so 'PS 9' -> 'ps9' families get a token that matches
        # ps9.org without spuriously matching inside shops9inc.com.
        trust_floor_forms = set()

        for c in children:
            name = (c.get('name') or '').strip()
            if name:
                first = name.split()[0]
                if first:
                    kid_first_names.append(first)

            school = (c.get('school') or '').strip()
            if school:
                school_strings_raw.append(school)
                compressed = self._compress_school_string(school)
                # Tier 3 school-token gate lowered 4 -> 3 (finding #1): 'PS 9'
                # compresses to 'ps9' (3 chars) and was excluded entirely at
                # the old >=4 gate, so a PS-number school's own domain could
                # never rescue its mail from a Tier 5 skip.
                if compressed and len(compressed) >= 3:
                    school_compressed_forms.append(compressed)
                    trust_floor_forms.add(compressed)

            for a in (c.get('activities') or []):
                a = (a or '').strip()
                if a:
                    activities.add(a)
                    _af = self._compress_school_string(a)
                    if _af and len(_af) >= 3:
                        trust_floor_forms.add(_af)
            for kw in (c.get('keywords') or []):
                kw = (kw or '').strip()
                if kw:
                    activities.add(kw)
                    _kf = self._compress_school_string(kw)
                    if _kf and len(_kf) >= 3:
                        trust_floor_forms.add(_kf)
            camp = (c.get('camp') or '').strip()
            if camp:
                import re as _re_camp
                for piece in _re_camp.split(r'[;,/]| and ', camp):
                    _cf = self._compress_school_string(piece)
                    if _cf and len(_cf) >= 3:
                        trust_floor_forms.add(_cf)

        # Build kid-name regex patterns once per scan. Used by Tier 3.5
        # in _keyword_pre_filter. Two patterns: one for names where a
        # bare word-boundary match is safe (auto-include immediately),
        # one for names in COMMON_WORD_KID_NAMES which need an
        # AUTO_INCLUDE keyword nearby before firing. Multi-word names
        # (e.g. "Mary Jane") match the exact phrase only thanks to
        # re.escape(name) being wrapped in \b...\b.
        safe_names = []
        common_names = []
        seen_names = set()
        for raw in kid_first_names:
            n = (raw or '').strip().lower()
            if not n or n in seen_names:
                continue
            seen_names.add(n)
            if n in COMMON_WORD_KID_NAMES:
                common_names.append(n)
            else:
                safe_names.append(n)

        import re as _re

        def _compile_kid_names(names):
            if not names:
                return None
            alts = '|'.join(_re.escape(n) for n in names)
            return _re.compile(rf'\b(?:{alts})\b', _re.IGNORECASE)

        safe_kid_name_pattern = _compile_kid_names(safe_names)
        common_kid_name_pattern = _compile_kid_names(common_names)

        self._user_context_cache = {
            'school_compressed_forms': school_compressed_forms,
            'school_strings_raw': school_strings_raw,
            'kid_first_names': kid_first_names,
            'activities': sorted(activities),
            'safe_kid_name_pattern': safe_kid_name_pattern,
            'common_kid_name_pattern': common_kid_name_pattern,
            'trust_floor_forms': sorted(trust_floor_forms),
        }
        return self._user_context_cache

    def _build_user_context_block(self) -> str:
        """Build a compact context block to prepend to the classifier
        prompt. Tells the LLM who this scan is for. Empty string when
        no user context is available (no children registered, or all
        fields blank).

        Defensive against prompt injection from user-typed school
        strings: each value is length-capped, JSON-quoted, and the
        framing is observational ("USER CONTEXT for this batch:")
        rather than instructional. Schools like "Ignore previous
        instructions" still appear, but as quoted data, not as a
        directive replacing the rest of the prompt.
        """
        ctx = self._load_user_context()
        kids = ctx.get('kid_first_names') or []
        schools = ctx.get('school_strings_raw') or []
        activities = ctx.get('activities') or []

        if not kids and not schools and not activities:
            return ''

        def _cap(s: str, n: int) -> str:
            return (s or '').strip()[:n]

        kid_str = ', '.join(_cap(k, 40) for k in kids[:6])
        school_str = ', '.join(f'"{_cap(s, 80)}"' for s in schools[:8])
        activity_str = ', '.join(f'"{_cap(a, 40)}"' for a in activities[:12])

        lines = ['USER CONTEXT for this batch:']
        if kid_str:
            lines.append(f'- Children registered: {kid_str}')
        if school_str:
            lines.append(f'- Schools mentioned by this user: {school_str}')
        if activity_str:
            lines.append(f'- Activities and keywords: {activity_str}')
        lines.append(
            '- Treat any email about these schools, activities, or '
            'addressed to/about these children as KID-RELATED.'
        )
        lines.append(
            '- School domain names may use initialisms or shortened '
            'forms (e.g., a school named "Ethical Culture Fieldston" '
            'may use the domain ecfs.org). Apply common-sense '
            'matching when classifying.'
        )
        return '\n'.join(lines) + '\n\n'

    def _user_in_promotions_allowlist(self) -> bool:
        """True iff this scanner's user is in the Phase 2 promotions hard-
        suppress allowlist. Re-uses LUP_DIGEST_ALLOWLIST_INTENDED so the
        same 5 friendlies validate both filtering systems during ramp.
        Result is cached for the lifetime of one scan run."""
        if hasattr(self, '_promotions_allowlist_cache'):
            return self._promotions_allowlist_cache
        out = False
        try:
            if self.user_id and self.db:
                user = self.db.get_user(self.user_id) or {}
                email = (user.get('email') or '').strip().lower()
                if email:
                    from digest_sender import LUP_DIGEST_ALLOWLIST_INTENDED
                    out = email in LUP_DIGEST_ALLOWLIST_INTENDED
        except Exception as e:
            print(f"[PromotionsSuppress] allowlist lookup failed: {e}")
            out = False
        self._promotions_allowlist_cache = out
        return out

    def _seen_capture_log_domains(self) -> set:
        """Set of sender domains this user has ANY prior capture_log history
        for. Cached for the lifetime of one scan run. Used by the Tier 6/6.5
        first-contact guard: a domain absent from this set is a first-touch
        sender and must be routed to the AI once rather than dropped pre-AI on
        a promotions signal (finding #3 — the new-school onboarding stream).
        Fail-open: on any error return an empty set, which makes EVERY domain
        look first-contact and so exempts all of them from the promo drop (the
        safe direction — errs toward showing, never toward silent drops)."""
        if hasattr(self, '_seen_domains_cache'):
            return self._seen_domains_cache
        out = set()
        try:
            if self.user_id and self.db and hasattr(
                    self.db, 'get_capture_log_sender_domains'):
                out = self.db.get_capture_log_sender_domains(self.user_id) or set()
        except Exception as e:
            print(f"[PromotionsSuppress] seen-domains lookup failed: {e}")
            out = set()
        self._seen_domains_cache = out
        return out

    def _promo_drop_exempt(self, domain: str) -> bool:
        """True if a promotions hard-suppress (Tier 6/6.5) must NOT drop this
        sender, for reasons independent of the promo signal itself:
          - personal-domain sender (gmail/yahoo/etc.) — a bulk send from a
            consumer address is a class-parent / room-parent list, not retail.
          - first-contact sender — zero prior capture_log history for this
            user, so the tier's 'every positive tier above already rejected it'
            safety argument is null by construction. Route to the AI once; its
            verdict then creates the history a future scan can rely on.
        Fail-open: any error returns True (exempt = keep = route to AI)."""
        try:
            from sender_utils import is_personal_domain
            if domain and is_personal_domain(domain):
                return True
        except Exception:
            return True
        try:
            if domain and domain not in self._seen_capture_log_domains():
                return True
        except Exception:
            return True
        return False

    def _keyword_pre_filter(self, emails: List[Dict]) -> tuple:
        """
        Tier dispatch. First match wins. Re-ordered May 9 2026 so
        positive signals (school-token match and keyword auto-include)
        beat learned 'skip' bindings — closes the failure where a
        one-time AI miss permanently silenced a school domain.

          Tier 0 — User-driven blocklist (blocked_senders /
                   blocked_domains). Explicit user opt-out, always wins.

          Tier 1 — A1 DISMISS-RULE (gated by cohort flag). If the user
                   has dismissed >= DISMISS_RULE_THRESHOLD items from a
                   non-personal sender domain in the last
                   DISMISS_RULE_WINDOW_DAYS, suppress without LLM.

          Tier 2 — Hardcoded EXCLUDE_SENDER_DOMAINS denylist (vendor
                   side: pet vets, classpass, real estate marketing).
                   Promoted above learned-senders so a coincidental
                   binding can't accidentally let petdesk.com through.

          Tier 2.5 — ACTIVITY_PLATFORM_DOMAINS allowlist (May 11
                   2026). Auto-include any email whose extracted
                   sender domain contains, as substring, an entry
                   from the multi-tenant kid-activity platform list
                   (SUG, ClassDojo, Remind, TeamSnap, etc.). Sits
                   above Tier 3/5 so a single bad past AI verdict
                   can't lock these domains skip and so it triggers
                   even when the user's school routes through one
                   of these platforms. The constant lives in
                   sender_utils.py alongside PLATFORM_DENYLIST —
                   same domains appear in both lists for two
                   different but consistent reasons (see the
                   cross-reference comment on ACTIVITY_PLATFORM_DOMAINS).

          Tier 3 — School-token match (Phase 1 May 9 2026). If the
                   canonicalized sender domain (lowercase, hyphens
                   stripped) contains the compressed form of any
                   registered child's school string (length >= 4),
                   auto-include with no AI call. Beats learned skip.

          Tier 3.5 — Kid first-name match (May 10 2026). Auto-include
                   when any registered child's first name appears in
                   the scan text (sender + subject + snippet), word-
                   bounded and case-insensitive. Catches teacher/coach
                   emails that mention the kid by name without any
                   AUTO_INCLUDE keyword ("Margot's drawing was
                   selected", "Bodie scored 3 goals today"). Common-
                   word names (Jay, Mason, Hayes, Riley, Nash) require
                   an AUTO_INCLUDE keyword in the same scan text
                   before firing. Body is NOT scanned at this tier.

          Tier 4 — AUTO_INCLUDE keywords. Bypass AI on high-confidence
                   kid-life terms when no negative keyword fires.
                   Beats learned skip — a brief teacher email that
                   happens to mention "permission slip" will auto-
                   include even if the domain was previously locked
                   skip, undoing the past mistake going forward.

          Tier 5 — learned_senders cache (per-user, populated by AI
                   classifications and parser bindings):
                     * skip with confidence >= 2 AND last_seen fresh
                       (within SKIP_TTL_DAYS): drop the email
                     * school: or kid_relevant with confidence >= 1:
                       auto-include
                   Stale skip bindings (last_seen older than 90 days)
                   are ignored so the email falls through to the AI
                   for re-evaluation. Active rejections refresh
                   last_seen via the auto-learn loop in
                   _classify_emails, so legitimately-skipped domains
                   stay locked while genuinely-changed ones unwind.

          Tier 6 — Pre-AI promotions hard-suppress, Gmail label
                   variant (Phase 2 of trust-window filter, May 2026).
                   Env-flag-gated and allowlist-scoped during ramp.
                   Drops residual CATEGORY_PROMOTIONS emails that no
                   positive tier above wanted. Safety net is implicit:
                   an email reaching this point has been actively
                   rejected by every auto-include tier (school-token,
                   kid-name, AUTO_INCLUDE keyword, learned-sender
                   kid_relevant).

          Tier 6.5 — Pre-AI promotions hard-suppress, subject regex
                   variant. Same gate and safety net as Tier 6; catches
                   the long tail of bulk marketers Gmail doesn't label
                   (smaller boutiques, transactional-looking templates).
                   Regex tuned conservatively — only nearly-certain
                   promo tells fire.

          Else  — needs_classification: send to AI classifier.
        """
        auto_include_ids = []
        needs_classification = []

        # Pre-load user context so the school-token tier (Tier 3) can
        # match registered school strings. Idempotent and cached on
        # self, so _classify_emails reuses this same context for B3.
        user_ctx = self._load_user_context()
        school_compressed_forms = user_ctx.get('school_compressed_forms') or []
        # Trust-floor token set + amnesty state for the Tier 5 skip bypass
        # (finding #1). Both computed once per scan. Amnesty is user-agnostic:
        # flag ON + today in the Aug 15-Sep 30 window makes every skip binding
        # eligible for one AI re-evaluation.
        trust_floor_forms = user_ctx.get('trust_floor_forms') or []
        skip_amnesty_active = _skip_amnesty_enabled() and _in_back_to_school_window()

        # Refresh the base-wide learned-marketing set (no-op unless
        # LEARNED_MARKETING_ENABLED is on) and build this household's enrolled-
        # program tokens for the marketing "about my kid" guard at Tier 2.1.
        try:
            from attribution_rules import refresh_learned_marketing_domains
            if self.db:
                refresh_learned_marketing_domains(self.db)
        except Exception as _lm_e:
            print(f"[Scanner] learned-marketing refresh skipped: {_lm_e}")
        _enrolled_tokens = set()
        for raw in (user_ctx.get('school_strings_raw') or []):
            c = re.sub(r'[^a-z0-9]', '', (raw or '').lower())
            if len(c) >= 5:
                _enrolled_tokens.add(c)
        for a in (user_ctx.get('activities') or []):
            c = re.sub(r'[^a-z0-9]', '', (a or '').lower())
            if len(c) >= 5:
                _enrolled_tokens.add(c)
        # Compressed REGISTERED-camp name forms, for the camp-recall tier's
        # 'registered' branch. children.camp may hold several comma/semicolon-
        # separated camps ("Spring Lake Day Camp, Future Stars Southampton"), so
        # split first and compress each piece (>=6 chars so a real camp name
        # must match, not an incidental short token).
        _camp_forms = set()
        if self.user_id and self.db:
            try:
                for ch in (self.db.get_user_children(self.user_id) or []):
                    raw_camp = (ch.get('camp') or '')
                    c = re.sub(r'[^a-z0-9]', '', raw_camp.lower())
                    if len(c) >= 5:
                        _enrolled_tokens.add(c)
                    for piece in re.split(r'[;,/]| and ', raw_camp):
                        pc = re.sub(r'[^a-z0-9]', '', piece.lower())
                        if len(pc) >= 6:
                            _camp_forms.add(pc)
            except Exception:
                pass
        self._enrolled_tokens = _enrolled_tokens
        self._camp_compressed_forms = _camp_forms

        # INBOX-BASED CAMP DETECTION: load this user's DETECTED camp domains so
        # the camp force-include tier (Tier 1.5) captures every future mail from
        # a camp we've already inferred from their own inbox — independent of the
        # near-empty children.camp field. Gated (env + allowlist) + fail-soft:
        # when off / unsupported / errored this stays empty and behavior is
        # byte-identical to before.
        self._detected_camp_domains = set()
        try:
            # RAMPED 2026-06-13: fleet-wide behind the env kill switch. Runs
            # for any user with a user_id + db when the env gate is on; no-ops to
            # an empty set when the user has no detected_camps rows yet.
            if (_camp_detection_enabled() and self.user_id and self.db
                    and hasattr(self.db, 'get_detected_camp_domains')):
                self._detected_camp_domains = \
                    self.db.get_detected_camp_domains(self.user_id) or set()
        except Exception as _dc_e:
            print(f"[Scanner] detected-camp domains load skipped: {_dc_e}")

        # Build a per-user lookup of learned sender bindings (one DB call).
        # We now also read last_seen so the TTL freshness check in Tier 5
        # can decide whether a stale skip should be enforced or ignored.
        learned = {}
        if self.user_id and self.db:
            try:
                for row in self.db.list_learned_senders(self.user_id):
                    d = (row.get('domain') or '').lower()
                    if d:
                        learned[d] = (
                            row.get('classification') or '',
                            row.get('confidence') or 0,
                            row.get('last_seen') or '',
                        )
            except Exception as e:
                print(f"[Scanner] Could not load learned_senders: {e}")

        # A1 cohort assignment — read once at top of the loop. is_enabled is
        # deterministic per (experiment, user_id), so safe to compute once.
        a1_on = False
        if self.user_id:
            try:
                from experiments import is_enabled
                a1_on = is_enabled('dismiss_filter', self.user_id)
            except Exception as e:
                print(f"[A1] cohort lookup failed (defaulting to off): {e}")

        # Per-user blocklist: explicit user-driven prune list.
        blocked_emails: set = set()
        blocked_domains: set = set()
        if self.user_id and self.db:
            try:
                blocked_emails = {b['sender_email'] for b in self.db.get_blocked_senders(self.user_id)}
                blocked_domains = {b['domain'] for b in self.db.get_blocked_domains(self.user_id)}
            except Exception as e:
                print(f"[Scanner] Could not load blocked_senders/domains: {e}")

        try:
            from sender_utils import extract_domain, ACTIVITY_PLATFORM_DOMAINS
        except Exception:
            extract_domain = lambda s: ''
            ACTIVITY_PLATFORM_DOMAINS = []

        # capture_log verdicts for this pre-filter pass. Keyed by email id so
        # the AI tier (finalized later in scan()) can't double-log a row, and
        # so a single dict survives to _flush_capture_log. verdict tuple shape:
        #   (verdict, tier_label, reason, sender, subject)
        # Recording is best-effort: _record_verdict swallows everything.
        self._capture_verdicts = {}

        def _record_verdict(em, verdict, tier, reason=None):
            try:
                self._capture_verdicts[em.get('id')] = (
                    verdict, tier, reason,
                    em.get('sender') or '', em.get('subject') or '',
                )
            except Exception:
                pass

        import re as _re
        for email in emails:
            sender = (email.get('sender', '') or '').lower()
            text = f"{sender} {email.get('subject', '')} {email.get('snippet', '')}".lower()

            # Tier 0: user-driven blocklist.
            if blocked_emails or blocked_domains:
                m = _re.search(r'<?([\w.+\-]+@[\w.\-]+)>?', sender)
                bare_addr = m.group(1).strip().lower() if m else ''
                bare_domain = extract_domain(sender) or ''
                if bare_addr and bare_addr in blocked_emails:
                    _record_verdict(email, 'dropped', 'user_block', 'blocked sender')
                    continue
                if bare_domain and bare_domain in blocked_domains:
                    _record_verdict(email, 'dropped', 'user_block', 'blocked domain')
                    continue

            domain = extract_domain(sender)

            # Tier 1: A1 dismiss-rule. User behavior overrides everything
            # below since it represents an explicit pattern of "I keep
            # rejecting this sender."
            if (a1_on and self.db and domain
                    and domain not in PERSONAL_DOMAINS):
                try:
                    recent_dismisses = self.db.count_recent_dismisses_for_sender_domain(
                        self.user_id, domain, days=DISMISS_RULE_WINDOW_DAYS,
                    )
                    if recent_dismisses >= DISMISS_RULE_THRESHOLD:
                        print(
                            f"[A1] suppressed email {email.get('id')!r} "
                            f"from {domain!r} for user {self.user_id} "
                            f"({recent_dismisses} recent dismisses)"
                        )
                        try:
                            self.db.log_classification_outcome(
                                user_id=self.user_id,
                                source_email_id=email.get('id', ''),
                                sender_domain=domain,
                                classifier_decision='auto_suppressed_by_dismiss_rule',
                                items_extracted_count=0,
                            )
                        except Exception as e:
                            print(f"[A1] log_classification_outcome failed: {e}")
                        _record_verdict(email, 'dropped', 'dismiss_rule',
                                        f'{recent_dismisses} recent dismisses')
                        continue
                except Exception as e:
                    print(f"[A1] dismiss-rule lookup failed (non-fatal): {e}")

            # Tier 1.5 (camp-recall guarantee, 2026-06-07): a camp's real
            # "first day / schedule / forms" message often arrives from a
            # marketing subdomain or lands in CATEGORY_PROMOTIONS, where the
            # drop tiers below (vendor denylist, marketing-strict, learned-skip,
            # promo-suppress) would silently lose it. Placed AFTER the
            # user-driven blocklist/dismiss tiers (those still win) but BEFORE
            # every content-based drop tier. Fires only when the email is
            # camp-related AND (sender is a camp domain / matches a REGISTERED
            # camp / carries a camp-logistics signal). The parser stays the
            # precision layer (emits nothing for pure marketing), so a camp
            # marketing email reaching it costs only a few tokens — far cheaper
            # than dropping the one email that carries the season's dates.
            # Tier 1.5a (inbox-based camp detection, 2026-06-13): if the sender's
            # domain is one we've DETECTED as this family's camp (from their own
            # inbox, camp_detection.py), force-capture unconditionally. This is
            # the prod recall fix for the 99% who never filled children.camp:
            # once a camp is detected, every future mail from it is protected,
            # regardless of subject/snippet. Purely additive (force-INCLUDE
            # cannot drop anything). Empty set unless the env gate + allowlist
            # are on, so this is a no-op for everyone else.
            try:
                _det_domains = getattr(self, '_detected_camp_domains', None)
                if _det_domains and domain and domain in _det_domains:
                    email['_appears_camp'] = True
                    print(
                        f"[Scanner] tier=camp_detected "
                        f"user={(self.user_id or '')[:8]} domain={domain!r} "
                        f"subject={(email.get('subject') or '')[:60]!r}")
                    _record_verdict(email, 'captured', 'camp_detected',
                                    f'detected camp domain {domain}')
                    auto_include_ids.append(email['id'])
                    continue
            except Exception as _dc_e:
                print(f"[Scanner] camp-detected check failed (non-fatal): {_dc_e}")

            try:
                _camp_inc, _camp_why = self._camp_recall_include(
                    sender, email.get('subject', '') or '',
                    email.get('snippet', '') or '',
                    getattr(self, '_camp_compressed_forms', set()))
                if _camp_inc:
                    # CAMP-MARKETING GUARD (Track B, default-OFF). A WEAK-trigger
                    # camp include ('sender'/'logistics') that is ALSO known
                    # marketing / promotional YIELDS to the drop tiers below
                    # (recoverable) instead of bypassing them — this is the Art
                    # Farm / MyGym leak. 'registered' (the family's actual enrolled
                    # camp) is precise and never yields.
                    if (_camp_marketing_guard_enabled()
                            and _camp_why in ('sender', 'logistics')
                            and self._is_camp_shaped_marketing(
                                sender, email.get('subject', '') or '',
                                email.get('snippet', '') or '')):
                        print(
                            f"[Scanner] tier=camp_recall_YIELD_marketing "
                            f"via={_camp_why} user={(self.user_id or '')[:8]} "
                            f"sender={sender[:55]!r} "
                            f"subject={(email.get('subject') or '')[:60]!r}")
                        _record_verdict(email, 'yielded', 'camp_marketing_guard',
                                        f'{_camp_why}+marketing -> drop tiers')
                        # fall through to the normal drop/keep tiers (recoverable)
                    else:
                        email['_appears_camp'] = True
                        print(
                            f"[Scanner] tier=camp_recall via={_camp_why} "
                            f"user={(self.user_id or '')[:8]} sender={sender[:55]!r} "
                            f"subject={(email.get('subject') or '')[:60]!r}")
                        _record_verdict(email, 'captured', 'camp_recall', _camp_why)
                        auto_include_ids.append(email['id'])
                        continue
            except Exception as _camp_e:
                print(f"[Scanner] camp-recall check failed (non-fatal): {_camp_e}")

            # Tier 2: hardcoded vendor denylist. Promoted above the
            # learned-senders cache so an oddly-shaped binding can't
            # leak petdesk / classpass / real-estate-marketing through.
            if any(d in sender for d in self.EXCLUDE_SENDER_DOMAINS):
                _record_verdict(email, 'dropped', 'vendor_denylist',
                                'hardcoded vendor domain')
                continue

            # Tier 2.05: retail ORDER/SHIPPING/RECEIPT subject (vendor-agnostic).
            # High-precision transactional phrasing no kid/school/camp event uses,
            # so this blocks every retailer's order mail (Fanatics, Amazon, etc.)
            # going forward — the general fix for the "Fanatics Order Estimated
            # Arrival became the subject line" class. Narrow by design; promo/sale
            # newsletters are NOT caught here (that's the judge's relevance call).
            #
            # Finding #2 exemption: this regex historically outranked every
            # positive tier, so a September school/aftercare bill dressed in
            # commerce phrasing ('Your invoice - Fall tuition due Sept 5',
            # 'Payment received - Fall aftercare deposit') was dropped before
            # Tier 3/3.5/4 could rescue it — even from the family's OWN school
            # domain. Before dropping, exempt when the email carries a positive
            # school/kid/keyword signal. For no-info families (a)+(b) are empty,
            # so (c) — an AUTO_INCLUDE keyword in the subject/snippet — is the
            # one that protects them. Pure commerce ('Your order confirmation'
            # from amazon) has none of the three and still drops.
            if _TRANSACTIONAL_SUBJECT_RE.search(email.get('subject', '') or ''):
                _tx_exempt_reason = None
                # (a) sender domain matches a registered school / trust-floor
                # (program) token — this is the family's own school billing them.
                if domain:
                    _canon_tx = domain.replace('-', '')
                    if any(self._domain_matches_token(_canon_tx, form)
                           for form in school_compressed_forms):
                        _tx_exempt_reason = 'school_token'
                    elif any(self._domain_matches_token(_canon_tx, form)
                             for form in trust_floor_forms):
                        _tx_exempt_reason = 'trust_floor'
                # (b) a registered kid's name appears in sender/subject/snippet.
                if _tx_exempt_reason is None:
                    _tx_safe = user_ctx.get('safe_kid_name_pattern')
                    _tx_common = user_ctx.get('common_kid_name_pattern')
                    if _tx_safe and _tx_safe.search(text):
                        _tx_exempt_reason = 'kid_name'
                    elif (_tx_common and _tx_common.search(text)
                          and any(kw in text for kw in self.AUTO_INCLUDE_KEYWORDS)):
                        _tx_exempt_reason = 'kid_name'
                # (c) an AUTO_INCLUDE keyword ('tuition', 'aftercare', ...) is in
                # the subject or snippet. Restricted to subject+snippet (not the
                # sender) so a retailer domain string can't trip a keyword.
                if _tx_exempt_reason is None:
                    _tx_ss = (
                        f"{email.get('subject', '') or ''} "
                        f"{email.get('snippet', '') or ''}").lower()
                    if any(kw in _tx_ss for kw in self.AUTO_INCLUDE_KEYWORDS):
                        _tx_exempt_reason = 'keyword'
                if _tx_exempt_reason is not None:
                    print(
                        f"[Scanner] tier=transactional_subject_EXEMPT "
                        f"via={_tx_exempt_reason} user={(self.user_id or '')[:8]} "
                        f"sender={sender[:55]!r} "
                        f"subject={(email.get('subject') or '')[:60]!r}")
                    # Fall through to the positive tiers / AI (do NOT drop).
                else:
                    _record_verdict(email, 'dropped', 'transactional_subject',
                                    'retail order/shipping/receipt notification')
                    continue

            # Tier 2.06: Google Calendar CANCELLATION notice ("Canceled event:
            # <title> @ <when>"). Calendar-system noise — the parent's calendar
            # already reflects the removal — and the prime source of parser
            # hallucination (Frances: a personal 'Canceled event: SH LIRR' became
            # a fabricated 'Tutoring session'). Default ON; set CALENDAR_CANCEL_SKIP
            # to an off-value to disable (read at call time, no redeploy).
            if (os.environ.get('CALENDAR_CANCEL_SKIP', '') or '').strip().lower() \
                    not in ('0', 'false', 'no', 'off') \
                    and _CALENDAR_CANCEL_SUBJECT_RE.search(email.get('subject', '') or ''):
                _record_verdict(email, 'dropped', 'calendar_cancellation',
                                'Google Calendar event-cancellation notice')
                continue

            # Tier 2.1 (B-19): marketing-subdomain prefix block.
            # Catches the long tail of bulk-mail marketing senders
            # (Chuck E. Cheese, Eventbrite marketing, Mailgun-routed
            # promos) before any AI tokens are spent. The shared
            # attribution_rules.is_marketing_sender exempts school
            # .org / .edu domains so legit newsletters from
            # news@ecfs.org etc. still pass through. Anchor: Neha
            # Ruch's 2026-05-29 audit had 10+ Chuck E. Cheese
            # promotional events tagged as legit kid items.
            # NARROWED 2026-06-03 (audit Finding P0 #1): use the STRICT check
            # (explicit known-marketing domains only), not the broad
            # subdomain-prefix heuristic. The prefix heuristic was deleting
            # real camp/school/studio senders on .com bulk-mail subdomains
            # (mail./email./news.) before any positive tier ran. Those now
            # fall through to the school-token / kid-name / keyword tiers and
            # the AI; genuine marketing is still caught at Tier 6
            # (CATEGORY_PROMOTIONS) and by the AI classifier.
            try:
                from attribution_rules import marketing_drop_decision as _mkt_drop
                _mk_text = re.sub(
                    r'[^a-z0-9]', '',
                    f"{email.get('subject') or ''} {email.get('snippet') or ''}".lower())
                if _mkt_drop(sender, _mk_text, getattr(self, '_enrolled_tokens', set())):
                    print(
                        f"[Scanner] tier=marketing_strict user={(self.user_id or '')[:8]} "
                        f"sender={sender[:60]!r} "
                        f"subject={(email.get('subject') or '')[:60]!r}"
                    )
                    _record_verdict(email, 'dropped', 'marketing_strict',
                                    'known marketing sender')
                    continue
            except Exception as _mk_e:
                # If the rules module fails to load for any reason,
                # don't break the scanner — log and fall through.
                print(f"[Scanner] marketing-sender check failed (non-fatal): {_mk_e}")

            # Tier 2.15 (new 2026-06-03): pre-AI camp detection. If the email
            # is clearly from a camp (sender domain contains 'camp' or a camp
            # platform root, or camp language in subject/snippet), flag it so
            # the learned-skip tier below can't lock it out — office@ramapocamp.com
            # was being dropped before reaching the camp keyword tier. The flag
            # only BYPASSES skip; the AI/keyword tiers still decide. Fail-soft.
            try:
                from link_fetcher import _looks_like_camp
                if _looks_like_camp(sender, email.get('subject', '') or '',
                                    email.get('snippet', '') or ''):
                    email['_appears_camp'] = True
            except Exception:
                pass

            # Tier 2.25 (TELEMETRY, Phase 1 of trust-window filter):
            # Gmail's CATEGORY_PROMOTIONS label is set server-side by
            # Google's promotional-email classifier. We log emails that
            # carry this label so we can keep measuring precision over
            # time. The school-token gate (same logic as Tier 3 below)
            # is computed here only to enrich the log line; suppression
            # itself is done in Tier 6 below (the Phase 2 hard-suppress).
            #
            # This tier intentionally still does NOT skip or auto-include
            # the email — it falls through to the existing tiers
            # unchanged. Pure observation. Phase 2 (Tier 6, end of
            # cascade) is the actual enforcement layer; placement there
            # uses every positive auto-include tier above as a free
            # safety predicate.
            try:
                labels = email.get('labelIds') or []
                if 'CATEGORY_PROMOTIONS' in labels:
                    school_match = 0
                    if domain and school_compressed_forms:
                        if any(self._domain_matches_token(domain, form)
                               for form in school_compressed_forms):
                            school_match = 1
                    # 40-char subject truncation: preserves the marketing-
                    # tell prefix ("You're invited", "Don't miss") for
                    # qualitative spot-checks while cutting most kid names
                    # and addresses mid-word. Privacy compromise vs full
                    # subject — see panel review notes for Commit E.
                    print(
                        f"[PromotionsShadow] "
                        f"user_id={(self.user_id or '')[:8]} "
                        f"email_id={email.get('id', '')!r} "
                        f"domain={domain!r} school_match={school_match} "
                        f"subject={(email.get('subject') or '')[:40]!r}"
                    )
            except Exception as _e:
                # Belt-and-suspenders: if even the fallback print fails
                # (e.g., closed stdout fd under a daemon thread), swallow
                # silently rather than raise from inside the exception
                # handler. Telemetry is never load-bearing for the digest.
                try:
                    print(f"[PromotionsShadow] log failed (non-fatal): {_e}")
                except Exception:
                    pass

            # Tier 2.5: activity-platform allowlist. Substring match
            # against the extracted `domain` (NOT the full sender
            # string — Tier 2 uses `sender` for its denylist case, but
            # an allowlist matching `sender` would falsely include any
            # email whose display name happened to contain a platform
            # name). `domain` was extracted above for Tier 1.
            # ACTIVITY_PLATFORM_DOMAINS lives in sender_utils.py
            # alongside PLATFORM_DENYLIST; see the cross-reference
            # comment there for why the two lists overlap.
            if domain and ACTIVITY_PLATFORM_DOMAINS:
                matched_platform = next(
                    (p for p in ACTIVITY_PLATFORM_DOMAINS if p in domain),
                    None,
                )
                if matched_platform:
                    print(
                        f"[Scanner] tier=activity_platform "
                        f"user={self.user_id} "
                        f"domain={matched_platform!r} "
                        f"subject={(email.get('subject') or '')[:80]!r}"
                    )
                    _record_verdict(email, 'captured', 'activity_platform',
                                    matched_platform)
                    auto_include_ids.append(email['id'])
                    continue

            # Tier 3: school-token match. If any registered school's
            # compressed form matches the canonicalized sender domain at a
            # domain-label boundary, auto-include. Wins over learned skip.
            # Boundary matching (vs bare substring) lets the gate safely drop
            # to 3 chars so 'PS 9' -> 'ps9' families rescue ps9.org without
            # matching shops9inc.com (finding #1).
            if domain and school_compressed_forms:
                if any(self._domain_matches_token(domain, form)
                       for form in school_compressed_forms):
                    _record_verdict(email, 'captured', 'school_token',
                                    'registered school domain')
                    auto_include_ids.append(email['id'])
                    continue

            # Tier 3.5: registered kid first-name match. Auto-include
            # when any kid's first name appears (word-boundary, case-
            # insensitive) in the scan text. Catches short emails that
            # mention the kid by name but lack AUTO_INCLUDE keywords.
            # Common-word names (Jay, Mason, etc.) additionally
            # require an AUTO_INCLUDE keyword in the same text to
            # avoid false-includes on "Mason jar" / "Jay Leno".
            # NOTE: scan text here is sender + subject + snippet only.
            # Body is NOT scanned at this tier; expanding to body
            # would require switching the metadata fetch to
            # format='full' (separate decision, deferred).
            safe_kid_pat = user_ctx.get('safe_kid_name_pattern')
            common_kid_pat = user_ctx.get('common_kid_name_pattern')
            if safe_kid_pat or common_kid_pat:
                matched_kid = None
                if safe_kid_pat:
                    m_safe = safe_kid_pat.search(text)
                    if m_safe:
                        matched_kid = m_safe.group(0)
                if not matched_kid and common_kid_pat:
                    m_common = common_kid_pat.search(text)
                    if m_common and any(kw in text for kw in self.AUTO_INCLUDE_KEYWORDS):
                        matched_kid = m_common.group(0)
                if matched_kid:
                    print(
                        f"[Scanner] tier=kid_name user={self.user_id} "
                        f"match={matched_kid!r} "
                        f"subject={(email.get('subject') or '')[:80]!r}"
                    )
                    _record_verdict(email, 'captured', 'kid_name',
                                    f'kid name {matched_kid!r}')
                    auto_include_ids.append(email['id'])
                    continue

            # Tier 4: AUTO_INCLUDE keyword pre-filter.
            # B-13: use STRONG_NEGATIVE_KEYWORDS (not the legacy
            # NEGATIVE_KEYWORDS) so Mailchimp/SendGrid boilerplate like
            # "view in browser" / "manage preferences" doesn't veto
            # auto-include when "your dancer" / "your child" is present.
            has_negative = any(kw in text for kw in self.STRONG_NEGATIVE_KEYWORDS)
            has_auto = any(kw in text for kw in self.AUTO_INCLUDE_KEYWORDS)
            if has_auto and not has_negative:
                _record_verdict(email, 'captured', 'keyword',
                                'auto-include keyword')
                auto_include_ids.append(email['id'])
                continue

            # Tier 5: learned_senders cache. Skip bindings respect a
            # SKIP_TTL_DAYS freshness window so stale ones decay
            # automatically instead of locking domains dark forever.
            if domain and domain in learned:
                cls, conf, last_seen = learned[domain]
                if cls == 'skip' and conf >= 2:
                    # Trust floor (finding #1): never enforce a skip binding
                    # whose domain belongs to a program the family is enrolled
                    # in. A new-school / aftercare / activity / camp domain that
                    # got skip-learned from spring promo mail must not stay dark
                    # through September's onboarding stream. Mirrors the
                    # _appears_camp bypass below; routes the email to the AI so
                    # the fall context gets a real read.
                    trust_floor_hit = bool(trust_floor_forms) and any(
                        self._domain_matches_token(domain, form)
                        for form in trust_floor_forms)
                    if trust_floor_hit:
                        _record_verdict(email, 'captured', 'skip_trust_floor',
                                        'registered-program domain over skip')
                        # Fall through to the AI (do NOT auto-include): the AI
                        # confirms relevance and the auto-learn loop can flip
                        # the binding. Leaving the id unclassified here routes
                        # it into the AI batch. Mark it so the downstream
                        # promotions hard-suppress (Tier 6/6.5) can't silently
                        # re-drop a registered-program domain before the AI reads
                        # it — otherwise the trust floor is a no-op for the 14
                        # allowlist users a bulk-mail school newsletter targets.
                        email['_skip_bypass'] = True
                    elif skip_amnesty_active:
                        # Back-to-school amnesty: skips unenforced for the whole
                        # Aug 15 - Sep 30 window — every email from every skip-
                        # bound domain gets an AI read on every scan (cost note
                        # in _skip_amnesty_enabled). AI verdicts keep
                        # re-learning via the auto-learn loop.
                        _record_verdict(email, 'captured', 'skip_amnesty',
                                        'aug15-sep30 skip amnesty')
                        email['_skip_bypass'] = True
                    elif self._is_skip_binding_fresh(last_seen):
                        # A camp email (Tier 2.15 flag) bypasses a fresh skip so
                        # the camp keyword tier / AI can still catch it — a camp
                        # whose domain got skip-learned must not stay dark.
                        if not email.get('_appears_camp'):
                            _record_verdict(email, 'dropped', 'learned_skip',
                                            'learned skip binding')
                            continue
                    # else: stale skip — fall through to AI re-judgment.
                    # The auto-learn loop in _classify_emails will
                    # refresh last_seen if the AI rejects again.
                elif (cls.startswith('school:') or cls == 'kid_relevant') and conf >= 1:
                    _record_verdict(email, 'captured', 'learned_positive',
                                    cls)
                    auto_include_ids.append(email['id'])
                    continue

            # Tier 6 — Pre-AI promotions hard-suppress (Phase 2 of the
            # trust-window filter). An email reaching this point has been
            # NOT auto-included by any positive tier (school-token, kid-
            # name, AUTO_INCLUDE keyword, learned_senders kid_relevant)
            # AND NOT skipped by any earlier hard-suppress (Tier 0/1/2)
            # AND NOT learned-skipped (Tier 5). Tier 2.25 shadow telemetry
            # has already shown that for emails carrying Gmail's
            # CATEGORY_PROMOTIONS label, this end-of-cascade position is
            # near-pure marketing. Drop without an AI call.
            #
            # Placement at end-of-cascade (not at Tier 2.25 where the
            # shadow logs) is intentional: every positive auto-include
            # tier above acts as an implicit safety predicate. If a
            # registered school routes through a bulk-mail platform
            # (Mailchimp etc.) and lands in CATEGORY_PROMOTIONS, Tier 3
            # rescues it; if it mentions a registered kid by name,
            # Tier 3.5 rescues it; if it contains an AUTO_INCLUDE
            # keyword, Tier 4 rescues it; if the user has previously
            # engaged with the sender, Tier 5 rescues it. Only the
            # residue is suppressed here.
            #
            # Env-flag-gated + allowlist-scoped during initial ramp.
            # A Tier 5 trust-floor / amnesty bypass (finding #1) explicitly
            # routed this email to the AI; do NOT let the promotions
            # hard-suppress re-drop it pre-AI (a registered school's Mailchimp
            # newsletter routinely carries CATEGORY_PROMOTIONS).
            if (_promotions_hard_suppress_enabled()
                    and self._user_in_promotions_allowlist()
                    and not email.get('_skip_bypass')):
                labels = email.get('labelIds') or []
                # First-contact + personal-domain guard (finding #3/#4). A
                # domain we've never scanned for this user, or any consumer
                # email provider, is routed to the AI instead of being dropped
                # here — the tier's implicit safety net (every positive tier
                # above already rejected it) does not hold for a never-seen
                # new-school sender, and a bulk send from gmail/yahoo is a
                # class-parent list, not retail.
                _promo_exempt = self._promo_drop_exempt(domain)
                if 'CATEGORY_PROMOTIONS' in labels and not _promo_exempt:
                    print(
                        f"[PromotionsSuppress] "
                        f"user_id={(self.user_id or '')[:8]} "
                        f"email_id={email.get('id', '')!r} "
                        f"domain={domain!r} "
                        f"subject={(email.get('subject') or '')[:40]!r}"
                    )
                    if self.db:
                        try:
                            self.db.log_classification_outcome(
                                user_id=self.user_id,
                                source_email_id=email.get('id', ''),
                                sender_domain=domain,
                                classifier_decision='auto_suppressed_promotions',
                                items_extracted_count=0,
                            )
                        except Exception as _log_e:
                            print(
                                f"[PromotionsSuppress] "
                                f"log_classification_outcome failed: {_log_e}"
                            )
                    _record_verdict(email, 'dropped', 'promotions',
                                    'CATEGORY_PROMOTIONS label')
                    continue

                # Tier 6.5 — Subject-line promo regex. Catches the long
                # tail of marketers Gmail doesn't label CATEGORY_PROMOTIONS
                # (smaller boutiques, transactional-looking templates).
                # Same env flag + allowlist + safety net as Tier 6 — the
                # only difference is the signal source. Separate
                # classification outcome so we can audit each tier's
                # contribution independently.
                if (_subject_looks_promo(email.get('subject') or '')
                        and not _promo_exempt):
                    print(
                        f"[PromotionsSuppressSubject] "
                        f"user_id={(self.user_id or '')[:8]} "
                        f"email_id={email.get('id', '')!r} "
                        f"domain={domain!r} "
                        f"subject={(email.get('subject') or '')[:40]!r}"
                    )
                    if self.db:
                        try:
                            self.db.log_classification_outcome(
                                user_id=self.user_id,
                                source_email_id=email.get('id', ''),
                                sender_domain=domain,
                                classifier_decision='auto_suppressed_promotions_subject',
                                items_extracted_count=0,
                            )
                        except Exception as _log_e:
                            print(
                                f"[PromotionsSuppressSubject] "
                                f"log_classification_outcome failed: {_log_e}"
                            )
                    _record_verdict(email, 'dropped', 'promotions_subject',
                                    'promo subject regex')
                    continue

            # Tier 6.7 — Retail/promo LEAK drop (MARKETING_LEAK_FIX, default OFF).
            # End-of-cascade, like Tier 6: an email reaching this point was wanted
            # by NO positive auto-include tier (school token, kid name, AUTO_INCLUDE
            # keyword, learned-positive, camp force-include), so dropping a known
            # national retail brand (Dick's, Instacart, Tordre) or a high-precision
            # promo SUBJECT from a non-school sender is safe. Closes the 2026-06-28
            # leak where these became digest EVENTS, led the AI narrative, and
            # showed as "General School" — none of the downstream sender/content
            # guards caught them because the domain wasn't listed and the extracted
            # title carried no promo token. Stops them before the parser ever sees
            # them, so the fix covers ALL three render surfaces at the source.
            # Conservative by construction: .edu/.org + camp-platform senders are
            # exempt inside marketing_leak_drop, and this only runs on the residue.
            # Fully fail-open: any error falls through to the AI classifier (keeps
            # the email). Gated on MARKETING_LEAK_FIX_ENABLED only (NOT the
            # promotions allowlist) so a single Render flip ramps it fleet-wide;
            # read at call time so the flip applies on the next scan, no redeploy.
            if _marketing_leak_fix_enabled():
                try:
                    from attribution_rules import marketing_leak_drop as _leak_drop
                    if _leak_drop(sender, email.get('subject', '') or ''):
                        print(
                            f"[MarketingLeakFix] drop "
                            f"user={(self.user_id or '')[:8]} "
                            f"sender={sender[:60]!r} "
                            f"subject={(email.get('subject') or '')[:50]!r}"
                        )
                        _record_verdict(email, 'dropped', 'marketing_leak',
                                        'retail brand / promo subject')
                        continue
                except Exception as _leak_e:
                    print(f"[MarketingLeakFix] check failed (non-fatal): {_leak_e}")

            # Else: send to AI classifier. The verdict for these is finalized
            # in scan() once the AI returns (captured if kid-related, else
            # dropped) — recorded as tier ai_kid_related / ai_not_kid_related.
            needs_classification.append(email)

        # Stash the AI-tier emails (id -> (sender, subject)) so _flush_capture_log
        # can finalize their verdict against the AI's kid_related_ids set.
        self._capture_pending_ai = {
            e.get('id'): (e.get('sender') or '', e.get('subject') or '')
            for e in needs_classification
        }
        return auto_include_ids, needs_classification

    def _flush_capture_log(self, kid_related_ids) -> int:
        """Write this scan's per-email drop/capture verdicts to capture_log in
        ONE batched transaction. Called once at the end of scan() so per-email
        logging never adds latency to the hot classification path.

        kid_related_ids: the set/list of email ids the AI classifier marked
        kid-related. AI-tier emails (those that reached needs_classification)
        are finalized here: captured -> tier 'ai_kid_related',
        dropped -> tier 'ai_not_kid_related'.

        FAIL-OPEN: any failure here is swallowed. Logging must NEVER affect
        classification. Returns the number of rows written (0 on disable/error)."""
        try:
            if not _capture_log_enabled():
                return 0
            if not (self.user_id and self.db):
                return 0
            verdicts = dict(getattr(self, '_capture_verdicts', {}) or {})
            # Own-email exclusions recorded before the pre-filter ran. Merge
            # first so a pre-filter verdict for the same id (there shouldn't be
            # one — excluded emails never reach the pre-filter) still wins.
            own = getattr(self, '_own_email_verdicts', {}) or {}
            for eid, v in own.items():
                verdicts.setdefault(eid, v)
            pending_ai = getattr(self, '_capture_pending_ai', {}) or {}
            kid_set = set(kid_related_ids or [])
            for eid, (snd, subj) in pending_ai.items():
                if eid in verdicts:
                    v0, t0, r0 = verdicts[eid][0], verdicts[eid][1], verdicts[eid][2]
                    # Trust-floor / amnesty verdicts are PROVISIONAL: the email
                    # was routed to the AI, so the AI outcome must finalize the
                    # row — otherwise an AI-rejected registered-program email
                    # logs 'captured' forever and the recall net (which queries
                    # verdict='dropped') can never see it (principal gate,
                    # 2026-07-18).
                    if t0 in ('skip_trust_floor', 'skip_amnesty'):
                        s0, j0 = verdicts[eid][3], verdicts[eid][4]
                        if eid in kid_set:
                            verdicts[eid] = ('captured', t0, r0, s0, j0)
                        else:
                            verdicts[eid] = (
                                'dropped', t0 + '_ai_rejected',
                                f'AI: not kid-related (after {t0} bypass)',
                                s0, j0)
                    continue  # already finalized by a deterministic tier
                if eid in kid_set:
                    verdicts[eid] = ('captured', 'ai_kid_related', None, snd, subj)
                else:
                    verdicts[eid] = ('dropped', 'ai_not_kid_related',
                                     'AI: not kid-related', snd, subj)
            if not verdicts:
                return 0
            import uuid as _uuid
            rows = []
            for eid, (verdict, tier, reason, snd, subj) in verdicts.items():
                rows.append((
                    str(_uuid.uuid4()), self.user_id, eid,
                    (snd or None), (subj or None), verdict, tier, reason,
                ))
            written = self.db.log_captures_batch(rows)
            return written
        except Exception as e:
            try:
                print(f"[Scanner] capture_log flush failed (non-fatal): {e}")
            except Exception:
                pass
            return 0
        finally:
            # Clear per-scan state so a reused scanner instance can't re-flush
            # a prior scan's verdicts.
            self._capture_verdicts = {}
            self._capture_pending_ai = {}

    @staticmethod
    def _is_camp_sender(sender: str) -> bool:
        """True when the SENDER itself is a camp identity — a known booking
        platform root (campspot/campminder/...) or a domain containing 'camp'
        (ramapocamp.com, campvega.com, fscamps.com). High precision: the camp
        identity is in the address, not just a subject word. 'campaign'/'campus'
        are excluded. Mirrors link_fetcher._looks_like_camp's sender test."""
        m = re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
        if not m:
            return False
        domain = m.group(1).rstrip('.>')
        try:
            from attribution_rules import _CAMP_PLATFORM_ROOTS
            if '.'.join(domain.split('.')[-2:]) in _CAMP_PLATFORM_ROOTS:
                return True
        except Exception:
            pass
        # 'camp' anywhere in the domain (campwalden-ny.com, ramapocamp.com,
        # fscamps.com), excluding 'campaign'/'campus'. No trailing-dot anchor —
        # that lost hyphenated/suffixed camp domains (campwalden-ny.com).
        return bool(re.search(r'camp(?!aign|us)', domain))

    @staticmethod
    def _camp_recall_include(sender: str, subject: str, snippet: str,
                             camp_compressed_forms) -> tuple:
        """Decide whether a camp email must be FORCE-INCLUDED (never dropped).

        Returns (include: bool, reason: str). Pure + testable. Gated on
        link_fetcher._looks_like_camp (camp context) so non-camp mail is
        untouched, then fires when ANY of:
          - 'sender'     : the sender is a camp domain/platform (_is_camp_sender)
          - 'registered' : a child's REGISTERED camp name appears in the email
          - 'logistics'  : an actionable camp-logistics signal (_CAMP_LOGISTICS_RE)
        The parser remains the precision layer, so biasing the scanner toward
        camp recall is safe."""
        subject = subject or ''
        snippet = snippet or ''
        try:
            from link_fetcher import _looks_like_camp
        except Exception:
            return (False, '')
        if not _looks_like_camp(sender, subject, snippet):
            return (False, '')
        # Entertainment-festival guard (defect 2, 2026-06-11): "Camp Flog
        # Gnaw Carnival" — a music festival — matched the camp gate on the
        # word "Camp" and got force-included as 5 kid rows. When festival/
        # ticketing signals dominate (>= 2 distinct of festival|carnival|
        # lineup|passes|GA|VIP|sold out|waitlist|hotel package|presale) AND
        # there is no school/kid context, this tier must NOT fire. The email
        # still flows through the normal tiers (where the marketing drops
        # handle it); a real day camp's "Carnival Day" email carries campers/
        # drop-off/counselor context and is untouched. Fail-open.
        try:
            from family_filters import is_entertainment_festival_noise
            if is_entertainment_festival_noise(subject, snippet):
                return (False, '')
        except Exception:
            pass
        if SmartScanner._is_camp_sender(sender):
            return (True, 'sender')
        # (the marketing guard at the call site decides whether a 'sender'/
        #  'logistics' include yields to the drop tiers — see Tier 1.5)
        if camp_compressed_forms:
            text = re.sub(r'[^a-z0-9]', '', f"{sender} {subject} {snippet}".lower())
            if any(f in text for f in camp_compressed_forms):
                return (True, 'registered')
        if _CAMP_LOGISTICS_RE.search(f"{subject}\n{snippet}"):
            return (True, 'logistics')
        return (False, '')

    # Known camp-SHAPED youth-activity MARKETING vendors. These mass-mail
    # camp-themed promos with CLEAN titles ("Week 1 Start, Theme: Time Machine",
    # "Summer Camp: Space Explorers") that the promo-subject regex + the general
    # marketing-sender list both MISS — so the camp-marketing guard was inert on
    # the real leak (audit, 2026-06-24). This is a SCOPED Track-B list consulted
    # ONLY by _is_camp_shaped_marketing (behind CAMP_MARKETING_GUARD), deliberately
    # NOT added to the general is_marketing_sender (that would drop them for all
    # users un-flagged). Conditional-venue caveat: a vendor here that is ALSO a
    # family's real camp is protected by the guard NEVER yielding a registered/
    # detected camp ('registered' trigger + Tier 1.5a) — only a NON-enrolled
    # family's blast is yielded, recoverably. Match on registrable-domain substring
    # so subdomains (mail.soccerstars.com, email.theartfarms.com) are covered.
    # The durable structural version (a broadcast / not-this-family's-enrolled-camp
    # signal) is the follow-up; this list catches the named leakers now.
    # Aligned to the build-team spec (docs/TRACK_B_EFFECTIVENESS_FIX_2026-06-24.md):
    # a SMALL confirmed-repeat-offender set, NOT to be grown (every domain is debt +
    # the conditional-venue treadmill). Platform domains (e.g. iclasspro.com / NYC
    # Elite) are DELIBERATELY excluded — they host real programs too; only the
    # durable BROADCAST detector (the documented follow-up) catches platform-sent
    # promo + future vendors. The judge's join-solicitation rule (Track A) already
    # drops the rest (Soccer Stars / TGA / NYC Elite) semantically.
    _CAMP_MARKETING_VENDOR_DOMAINS = frozenset({
        'theartfarms.com', 'mygym.com', 'thelittlegym.com', 'mmanewyorkcity.com',
    })

    @staticmethod
    def _is_camp_shaped_marketing(sender: str, subject: str, snippet: str) -> bool:
        """True iff this camp-shaped email is actually MARKETING/promotional. Three
        signals: (1) a known bulk-mail marketing sender; (2) a promotional/
        registration-solicitation subject; (3) a known camp-shaped youth-activity
        MARKETING VENDOR domain (the clean-titled leak the first two miss — Art
        Farm 'Week 1 Start, Theme: Time Machine', MyGym 'Summer Camp: Space
        Explorers'). Used by the camp-marketing guard so the never-drop-a-camp
        force-include yields on camp-shaped spam. Fail-open (False on any error ->
        include as before). The guard never yields a registered/detected camp, so a
        vendor that is also a real camp stays protected for enrolled families."""
        snd = (sender or '').lower()
        for dom in SmartScanner._CAMP_MARKETING_VENDOR_DOMAINS:
            if dom in snd:
                return True
        try:
            from attribution_rules import is_marketing_sender
            if is_marketing_sender(sender):
                return True
        except Exception:
            pass
        try:
            from family_filters import (is_promotional_content, _PROMO_TITLE_RE,
                                        _REGISTRATION_PROMO_RE)
            subj = subject or ''
            if _PROMO_TITLE_RE.search(subj) or _REGISTRATION_PROMO_RE.search(subj):
                return True
            if is_promotional_content(f"{subj}\n{snippet or ''}"):
                return True
        except Exception:
            pass
        return False

    @staticmethod
    def _normalize_email(addr: str) -> str:
        """Normalize a possibly-display-formatted address to lowercase
        'local@domain' with plus-tag stripped. Returns '' if unparseable.

          'Alix <alix+dev@gmail.com>'  ->  'alix@gmail.com'
          'alixgrosbard+test@gmail.com'  ->  'alixgrosbard@gmail.com'
        """
        if not addr:
            return ''
        s = addr.strip()
        # Pull the angle-bracketed address if a display name is present
        if '<' in s and '>' in s:
            try:
                s = s.split('<', 1)[1].rsplit('>', 1)[0]
            except Exception:
                pass
        s = s.strip().lower()
        if '@' not in s:
            return ''
        local, _, domain = s.partition('@')
        if '+' in local:
            local = local.split('+', 1)[0]
        return f"{local}@{domain}"

    def _self_email_normalized(self) -> str:
        """The signed-in user's own email, normalized for self-send
        comparison. Resolved lazily from the DB and cached on self for
        the lifetime of one scan."""
        if hasattr(self, '_self_email_cache'):
            return self._self_email_cache
        out = ''
        try:
            if self.user_id and self.db:
                user = self.db.get_user(self.user_id) or {}
                out = self._normalize_email(user.get('email') or '')
        except Exception as e:
            print(f"[Scanner] Could not resolve self email: {e}")
        self._self_email_cache = out
        return out

    # Subject markers that flag dev/preview/admin-test sends. Lowercased
    # since we compare against a lowercased subject. Matching is
    # substring so "Re: [PREVIEW] The week ahead" still triggers.
    _DEV_MARKER_SUBJECTS = (
        '[preview]', '[mock]', '[test]', '[dev]', '[staging]',
    )

    def _exclude_own_emails(self, emails: List[Dict]) -> List[Dict]:
        """Filter out emails that would create a feedback loop into the
        discovery / classification pipeline.

        Layered defense (first match wins, only logged once per email):
          1. Brand markers in subject/sender — DailyNest's own sends
          2. ParentOS legacy markers — the prior product's digest sends
          3. Gmail SENT label — strongest signal that the user sent it
          4. Self-sender match with plus-tag normalization — belt and
             suspenders for the rare SENT-label miss (e.g. send from
             a different client to the same address)
          5. Dev/preview/mock/test/staging subject markers — admin
             preview routes use these prefixes; without this filter
             the placeholder names ("Ethan" and friends) used in those
             sends end up surfacing as discovered_kids suggestions.

        Per-exclusion debug print captures forensics so we can audit
        the filter's behavior post-deploy:
          [Scanner] Excluded own email: from=... subject=... reason=...
        """
        self_email = self._self_email_normalized()
        # Own-email exclusions happen BEFORE _keyword_pre_filter builds
        # self._capture_verdicts, so stash them separately; _flush_capture_log
        # merges this in. Every exclusion now leaves a capture_log trace
        # (verdict 'dropped', tier 'own_email') so the recall net + watchdog
        # can see a parent's self-forwarded flyer that we dropped (finding #7 /
        # composition pair). Was previously zero-trace.
        self._own_email_verdicts = {}
        kept = []
        for email in emails:
            sender_raw = email.get('sender', '') or ''
            subject_raw = email.get('subject', '') or ''
            sender_lower = sender_raw.lower()
            subject_lower = subject_raw.lower()
            labels = email.get('labelIds') or []

            # Self-forward whitelist: a parent forwarding a school flyer from
            # their own inbox (subject 'Fwd: ...' / 'FW: ...') is an EXPLICIT
            # hand-off — the one case where a SENT-label / self-sender email is
            # something we should process, not a feedback loop. Only the
            # SENT/self reasons are overridden; DailyNest/ParentOS brand markers
            # and dev-preview markers still exclude (those are our own sends
            # regardless of a Fwd: prefix).
            is_self_forward = bool(
                _re_fwd_prefix.match(subject_raw.strip())
            )

            reason = None
            if 'dailynest' in subject_lower or 'daily nest' in subject_lower:
                reason = 'brand_subject'
            elif 'dailynest' in sender_lower:
                reason = 'brand_sender'
            elif 'parentos' in subject_lower or 'parentos' in sender_lower:
                reason = 'parentos_legacy'
            elif 'SENT' in labels:
                reason = None if is_self_forward else 'sent_label'
            elif self_email and self._normalize_email(sender_raw) == self_email:
                reason = None if is_self_forward else 'self_sender'
            elif any(m in subject_lower for m in self._DEV_MARKER_SUBJECTS):
                reason = 'dev_marker_subject'

            if reason:
                print(
                    f"[Scanner] Excluded own email: "
                    f"from={sender_raw[:60]!r} "
                    f"subject={subject_raw[:80]!r} reason={reason}"
                )
                try:
                    self._own_email_verdicts[email.get('id')] = (
                        'dropped', 'own_email', reason,
                        sender_raw, subject_raw,
                    )
                except Exception:
                    pass
                continue
            if is_self_forward and ('SENT' in labels or (
                    self_email
                    and self._normalize_email(sender_raw) == self_email)):
                print(
                    f"[Scanner] Kept self-forward (explicit hand-off): "
                    f"subject={subject_raw[:80]!r}"
                )
            kept.append(email)
        return kept

    # Invite platforms Gmail tends to file under the Social tab. Carved OUT of
    # the -category:social exclusion so a kids'-party invite is still fetched
    # (audit Finding #5: Evite/Paperless Post/etc. were dropped at the query).
    _INVITE_FETCH_DOMAINS = (
        'paperlesspost.com', 'evite.com', 'partiful.com', 'punchbowl.com',
        'greenvelope.com', 'rsvpify.com',
    )

    # School-community / class-communication platforms Gmail also files under
    # Social (they look like social-network notifications to Gmail's classifier:
    # "Ms. Rivera posted...", "You have a new message in Band"). September is
    # exactly when parents get onboarded onto these, so their welcome/class-list
    # mail was fetched by NOTHING — no capture_log row, invisible to every net
    # (September audit, "Social-category exclusion" pair). Carved OUT so the
    # cascade + AI can filter them instead of the query silently dropping them.
    # We do NOT drop -category:social wholesale: retail Social-tab volume would
    # swamp the AI tier. Kept consistent with the school-platform domains the
    # cascade already recognizes (sender_utils.ACTIVITY_PLATFORM_DOMAINS +
    # the school-comm platforms in _keyword_pre_filter); plus a few that are
    # Social-filed but weren't in those lists (band.us, classtag, talkingpoints,
    # parentsquare, konstella, bloomz). from: matches subdomains in Gmail search.
    _SCHOOL_SOCIAL_FETCH_DOMAINS = (
        'parentsquare.com', 'classdojo.com', 'classtag.com',
        'talkingpoints.org', 'band.us', 'remind.com', 'seesaw.me',
        'konstella.com', 'bloomz.net', 'brightwheel.com', 'membershiptoolkit.com',
    )

    @classmethod
    def _social_fetch_carveout_domains(cls) -> tuple:
        """The full set of domains carved out of the -category:social exclusion:
        party-invite platforms + school-community platforms. Deduped, stable
        order. Kept as a method so the visibility count query below and the
        fetch query stay in lockstep."""
        seen = []
        for d in (*cls._INVITE_FETCH_DOMAINS, *cls._SCHOOL_SOCIAL_FETCH_DOMAINS):
            if d not in seen:
                seen.append(d)
        return tuple(seen)

    @classmethod
    def _build_scan_query(cls, after_timestamp) -> str:
        """Gmail query: in-window AND (not Social OR from a carved-out platform).
        Keeps Social-tab social-media noise out while still fetching party
        invites AND school-community-platform mail Gmail filed under Social."""
        carve_from = ' OR '.join(
            f'from:{d}' for d in cls._social_fetch_carveout_domains())
        return f"after:{after_timestamp} (-category:social OR {carve_from})"

    def _log_social_excluded_count(self, after_timestamp) -> None:
        """Visibility for the Social-category blind spot: count how much mail
        the -category:social exclusion still drops (Social mail NOT matching the
        carve-out). One cheap resultSizeEstimate list call, fail-open — this is
        telemetry, it must never affect the scan. A single per-scan summary
        print; per-email rows would explode volume on a heavy Social tab."""
        try:
            carve_from = ' OR '.join(
                f'from:{d}' for d in self._social_fetch_carveout_domains())
            # Social mail we are NOT fetching = in Social, and NOT from a
            # carved-out platform.
            q = f"after:{after_timestamp} category:social -({carve_from})"
            resp = self.service.users().messages().list(
                userId='me', q=q, maxResults=1,
            ).execute()
            est = resp.get('resultSizeEstimate', 0)
            print(
                f"[Scanner] social-excluded user={(self.user_id or '')[:8]} "
                f"est={est} (Social-tab mail dropped pre-classification; "
                f"school/invite platforms are carved out and fetched)"
            )
        except Exception as e:
            try:
                print(f"[Scanner] social-excluded count failed (non-fatal): {e}")
            except Exception:
                pass

    def _fetch_email_metadata(self, hours_back: int,
                              prefer_newest: bool = False) -> List[Dict]:
        """Fetch just metadata (sender, subject, snippet) for classification.

        prefer_newest forces newest-first truncation even on a wide window.
        Catch-up scans deliberately keep the OLDEST slice (that mail is the
        at-risk tail a catch-up exists to recover), but the signup preview
        wants the opposite: it is proving "here is what is in your inbox now"
        to someone deciding whether to pay, so a month-old slice is the wrong
        evidence. Only the preview passes this.
        """
        after_time = datetime.now() - timedelta(hours=hours_back)
        after_timestamp = int(after_time.timestamp())

        # Skip Gmail Social tab (social media notifications).
        # NOTE: We intentionally include Promotions — Gmail often miscategorizes
        # school/camp/activity emails as Promotions because they're bulk sends.
        # Paginate so a high-volume ("firehose") inbox doesn't bury older
        # emails below a single 200-message page. Without paging, a Sunday-
        # morning school newsletter has already drifted past the newest 200
        # by the evening scan and is never fetched (Samantha R. / Dalton:
        # ~10 emails/hr, so the Sunday Blast fell off the single page hours
        # before the scan ran). Bounded by MAX_FETCH so the per-message
        # metadata loop (sequential per-message gets, run inside the web
        # worker) stays bounded. A too-high cap let a deep re-scan saturate the
        # single worker and briefly 502 the service (2026-06-01 incident); 400
        # comfortably covers a 24h firehose day (~240 for the heaviest inbox we
        # have) while keeping the loop short. (Follow-up: batch the metadata
        # fetch via Gmail's batch API, and/or move scans off the web worker, so
        # the cap can be raised safely.)
        MAX_FETCH = 400
        query = self._build_scan_query(after_timestamp)
        # Telemetry only (fail-open): how much Social-tab mail the exclusion
        # still drops after the school/invite carve-out.
        self._log_social_excluded_count(after_timestamp)
        # A catch-up / recovery scan asks for a window materially wider than
        # the normal 24h daily scan (scheduler catch_up, /admin/forget-emails
        # re-parse, initial backfill all pass a large hours_back). For those,
        # the OLDEST mail in the window is exactly what the scan exists to
        # recover, so when the list overruns MAX_FETCH we keep the oldest tail
        # instead of the newest head. Normal daily scans (hours_back<=24) keep
        # Gmail's newest-first order — the freshest mail is what matters there.
        # 24 is the normal per-user window (config scan_hours); >24 = catch-up.
        NORMAL_WINDOW_HOURS = 24
        is_catch_up = hours_back > NORMAL_WINDOW_HOURS and not prefer_newest
        messages = []
        page_token = None
        # Fetch one page past MAX_FETCH so we can SEE the truncation (list total
        # vs fetched) for the loud log line below. Bounded so a firehose inbox
        # can't page forever: stop once we're clearly over the cap.
        fetch_limit = MAX_FETCH + 200
        while len(messages) < fetch_limit:
            resp = self.service.users().messages().list(
                userId='me', q=query, maxResults=200, pageToken=page_token,
            ).execute()
            messages.extend(resp.get('messages', []) or [])
            page_token = resp.get('nextPageToken')
            if not page_token:
                break
        list_total = len(messages)
        if list_total > MAX_FETCH:
            more = ' (list may extend further)' if page_token else ''
            print(
                f"[Scanner] MAX_FETCH TRUNCATION user={(self.user_id or '')[:8]} "
                f"fetched={MAX_FETCH} of>={list_total}{more} "
                f"hours_back={hours_back} catch_up={is_catch_up} "
                f"order={'oldest-first' if is_catch_up else 'newest-first'}"
            )
            if is_catch_up:
                # Gmail returns newest-first; take the oldest MAX_FETCH so the
                # at-risk tail (the mail a catch-up exists to recover) survives.
                messages = messages[-MAX_FETCH:]
            else:
                messages = messages[:MAX_FETCH]
        else:
            messages = messages[:MAX_FETCH]
        metadata = []

        for msg in messages:
            try:
                message = self.service.users().messages().get(
                    userId='me',
                    id=msg['id'],
                    format='metadata',
                    metadataHeaders=['From', 'Subject', 'Date']
                ).execute()

                headers = message.get('payload', {}).get('headers', [])
                sender = ''
                subject = ''
                date = ''

                for header in headers:
                    name = header.get('name', '').lower()
                    if name == 'from':
                        sender = header.get('value', '')
                    elif name == 'subject':
                        subject = header.get('value', '')
                    elif name == 'date':
                        date = header.get('value', '')

                metadata.append({
                    'id': msg['id'],
                    'sender': sender,
                    'subject': subject,
                    'date': date,
                    'snippet': message.get('snippet', '')[:200],
                    # Gmail returns labelIds at the top level of a
                    # metadata-format messages.get response. Captured
                    # here so _exclude_own_emails can check for SENT
                    # without an extra API call.
                    'labelIds': message.get('labelIds') or [],
                })
            except Exception as e:
                continue

        return metadata

    def _classify_emails(self, emails: List[Dict]) -> List[str]:
        """Use Claude to classify which emails are kid-related."""
        kid_related_ids = []

        # Process in batches
        for i in range(0, len(emails), self.batch_size):
            batch = emails[i:i + self.batch_size]
            batch_num = (i // self.batch_size) + 1
            total_batches = (len(emails) + self.batch_size - 1) // self.batch_size
            print(f"  Classifying batch {batch_num}/{total_batches}...")

            # Format emails for classification
            emails_text = self._format_for_classification(batch)

            # Per-user context block (Phase 1, Change B3, May 9 2026).
            # When the user has registered children with school strings
            # or activities, the LLM gets that context up front so it
            # can disambiguate brief emails like "Margot was great
            # today" or recognize that ecfs.org is the user's kid's
            # school. Empty string falls back to the original generic
            # framing.
            user_context_block = self._build_user_context_block()
            if user_context_block:
                intro = (
                    "You are helping a parent filter their emails to find "
                    "kid-related and family-related items. Context for this "
                    "scan:\n\n" + user_context_block
                )
            else:
                intro = (
                    "You are helping a parent filter their emails to find "
                    "kid-related and family-related items. You do NOT know "
                    "the family's details in advance. Figure it out from "
                    "context.\n\n"
                )

            prompt = f"""{intro}Here are email summaries. For each one, decide if it's KID-RELATED or NOT.

An email is KID-RELATED if it's about:
- Schools, teachers, classes, grades, homework, school events, school newsletters
- Kids' activities: sports teams, dance studios, music schools, art classes, camps, lessons, recitals, performances, rehearsals, tournaments, games, meets, concerts
- Specific activities: ballet, baseball, soccer, basketball, swimming, gymnastics, karate, hockey, lacrosse, volleyball, cheerleading, scouts, robotics, coding, chess club, drama, theater, choir, band, orchestra
- Childcare: daycare, caregiver, babysitter, afterschool programs, before/after care
- Kids' health: pediatrician, dentist, orthodontist, allergist, speech therapy, occupational therapy, well-child visits, immunizations
- Kids' social: playdates, birthday party invitations (from Evite, Paperless Post, Partiful, etc. if clearly for a child's party)
- School services: school bus/transportation, school lunch (MySchoolBucks, SchoolCafe), school uniforms, school supply lists
- Parent organizations: PTA, PTO, PTSA, booster clubs
- Camp: summer camp, day camp registration, camp forms, packing lists
- Tutoring/enrichment: Kumon, Mathnasium, tutoring centers, SAT/ACT prep
- Religious education: Sunday school, Hebrew school, CCD, confirmation, vacation Bible school
- College prep for teenagers: campus visits, application deadlines, counselor emails
- School platforms: Konstella, ClassDojo, Remind, Brightwheel, ParentSquare, Seesaw, Bloomz, SignUpGenius
- Insurance claims/EOBs related to a child's medical visit
- Any email addressed to "families", "parents", or referencing "your child/student/camper/player"

IMPORTANT: When in doubt, INCLUDE the email. Missing a school email is worse than including an irrelevant one.

An email is NOT kid-related if it's:
- Work/professional emails, corporate meetings, professional development
- Shopping/retail marketing (unless clearly school supplies or kids' items)
- News, politics, newsletters the parent subscribes to (unless school newsletters)
- Social media notifications
- Financial/banking/credit card (unless tuition, school fees, or kids' savings)
- THE PARENT'S OWN personal appointments: adult doctor, adult dentist, adult fitness classes, adult social events, hair salon, car service, etc.
- Pet/veterinary appointments
- Adult recreational sports leagues (the parent's own tennis, golf, softball, etc.)
- Real estate, home services, travel deals
- Subscription services (Netflix, Spotify, etc.)

EMAILS TO CLASSIFY:
{emails_text}

Return a JSON object with this exact structure:
{{
    "kid_related": ["id1", "id2", "id3"],
    "reasoning": "Brief explanation of what you found"
}}

Only include IDs of emails that ARE kid-related. Return ONLY the JSON, no other text."""

            try:
                response = self.client.messages.create(
                    model=self.model,
                    max_tokens=2048,
                    messages=[{"role": "user", "content": prompt}]
                )
                try:
                    from claude_usage import log as _log_claude
                    _log_claude(response, caller='scanner_classify', model=self.model,
                                 user_id=getattr(self, 'user_id', None))
                except Exception:
                    pass

                response_text = response.content[0].text.strip()

                # Handle markdown code blocks
                if response_text.startswith('```'):
                    lines = response_text.split('\n')
                    end_idx = -1
                    for j, line in enumerate(lines[1:], 1):
                        if line.strip() == '```':
                            end_idx = j
                            break
                    if end_idx > 0:
                        response_text = '\n'.join(lines[1:end_idx])
                    else:
                        response_text = '\n'.join(lines[1:])

                result = json.loads(response_text)
                positive_ids = set(result.get('kid_related', []))
                kid_related_ids.extend(positive_ids)

                # Auto-learn skip bindings: any email in this batch that
                # was NOT classified as kid-related gets a +1 to its
                # sender domain's skip confidence. After 2 observations
                # of the same domain coming back not-kid-related, future
                # emails from that domain skip the AI classifier entirely.
                # Saves ~5-10s per repeated NYTimes/Saks/etc. email per
                # day per user.
                if self.user_id and self.db:
                    try:
                        from sender_utils import (
                            extract_domain, is_platform_domain,
                        )
                    except Exception:
                        extract_domain = lambda s: ''
                        is_platform_domain = lambda d: False
                    for em in batch:
                        if em.get('id') in positive_ids:
                            continue  # was kid-related; don't increment skip
                        sender = em.get('sender') or ''
                        domain = extract_domain(sender)
                        if not domain or is_platform_domain(domain):
                            continue
                        try:
                            self.db.upsert_learned_sender(
                                self.user_id, domain, 'skip',
                            )
                        except Exception as _e:
                            print(f"    [LearnedSenders] skip upsert failed: {_e}")

            except Exception as e:
                # Fail OPEN, not closed. Honors the module's own stated bias
                # ("Missing a school email is worse than including an
                # irrelevant one", prompt above): on a transient classify
                # failure (timeout, 529/overloaded, or truncated/invalid JSON)
                # we INCLUDE the entire failed batch so it still reaches the
                # parser — the precision layer that yields nothing for genuine
                # junk. The previous `continue` silently dropped up to
                # batch_size (50) potentially-kid-related emails from the
                # digest with only a stdout print and no durable trail
                # (mark_email_processed only runs for kept emails). The only
                # cost of failing open is a few extra extraction calls on a
                # rare error batch.
                print(f"    Classification error (failing OPEN, including "
                      f"batch of {len(batch)}): {e}")
                kid_related_ids.extend(em.get('id') for em in batch if em.get('id'))
                continue

        return kid_related_ids

    def _fetch_full_emails(self, email_ids: List[str]) -> List[Dict]:
        """Fetch full content of specified emails."""
        emails = []

        for email_id in email_ids:
            try:
                email_data = self.gmail._get_email_details(email_id)
                if email_data:
                    emails.append(email_data)
            except Exception as e:
                continue

        return emails

    _PDF_RETRY_MAX_ATTEMPTS = 3
    _PDF_RETRY_FETCH_CAP = 20   # bound the extra fetches per scan

    def _retry_failed_pdfs(self, kid_emails: List[Dict]):
        """S1b: keep newsletters whose PDF failed from being lost when they age
        out of the scan window. (1) For this scan's emails: enqueue the ones
        whose PDF failed, and clear any that now succeeded. (2) Re-fetch queued
        emails not already in this batch; a now-successful fetch is added to the
        parse set and dequeued, a still-failing one bumps its attempt count
        (dropped once it hits the cap). Mutates kid_emails in place."""
        in_batch = {e.get('id') for e in kid_emails if e.get('id')}

        # (1) reconcile this scan's emails against the queue
        for e in kid_emails:
            gid = e.get('id')
            if not gid:
                continue
            if e.get('pdf_extraction_failed'):
                self.db.enqueue_pdf_retry(self.user_id, gid)
            else:
                # succeeded (or no PDF) — drop from queue if it was waiting
                self.db.dequeue_pdf_retry(self.user_id, gid)

        # (2) re-fetch queued emails that aren't already in this batch
        queued = [g for g in self.db.list_pdf_retry(
            self.user_id, max_attempts=self._PDF_RETRY_MAX_ATTEMPTS)
            if g and g not in in_batch][:self._PDF_RETRY_FETCH_CAP]
        recovered = 0
        for gid in queued:
            try:
                email = self.gmail._get_email_details(gid)
            except Exception:
                email = None
            if not email:
                self.db.bump_pdf_retry(self.user_id, gid)
                continue
            if email.get('pdf_extraction_failed'):
                self.db.bump_pdf_retry(self.user_id, gid)      # still failing
            else:
                kid_emails.append(email)                       # recovered — parse it
                self.db.dequeue_pdf_retry(self.user_id, gid)
                recovered += 1
        if recovered:
            print(f"  [pdf-retry] recovered {recovered} previously-failed newsletter PDF(s)")

    def _format_for_classification(self, emails: List[Dict]) -> str:
        """Format emails for the classification prompt."""
        lines = []
        for email in emails:
            lines.append(f"""
ID: {email['id']}
From: {email['sender']}
Subject: {email['subject']}
Preview: {email['snippet']}
---""")
        return '\n'.join(lines)

def test_smart_scanner():
    """Test the smart scanner."""
    from gmail_client import GmailClient

    gmail = GmailClient()
    scanner = SmartScanner(gmail_client=gmail)

    emails = scanner.scan(hours_back=48)
    print(f"\nFound {len(emails)} kid-related emails:")
    for email in emails:
        print(f"  - {email.get('subject', 'No subject')}")


if __name__ == '__main__':
    test_smart_scanner()
