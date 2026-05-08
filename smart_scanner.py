"""
Smart email scanner that uses AI to automatically detect kid-related emails.
No whitelist needed - Claude figures out what's relevant.
"""

import json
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

        # Merge both sets, deduplicate
        all_ids = list(set(auto_ids + kid_related_ids))

        # Fetch full content of kid-related emails
        kid_emails = self._fetch_full_emails(all_ids)
        print(f"  Total: {len(kid_emails)} kid-related emails")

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
            for em in kid_emails:
                try:
                    self.db.mark_email_processed(
                        email_id=em.get('id') or '',
                        subject=em.get('subject') or '',
                        sender=em.get('sender') or '',
                        user_id=self.user_id,
                    )
                except Exception as e:
                    print(f"[SmartScanner] mark_email_processed failed for {em.get('id')}: {e}")

        return kid_emails

    def scan_preview(self, hours_back: int = 168) -> Dict[str, Any]:
        """
        Lightweight scan that fetches metadata only, classifies emails,
        and returns a category summary (no full email fetch).
        Returns: {total: int, categories: [{name, count, senders}], emails_per_day: float}
        """
        print(f"Running scan preview for the past {hours_back} hours...")

        emails_metadata = self._fetch_email_metadata(hours_back)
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

            prompt = f"""You are helping a parent filter their emails to find kid-related and family-related items. Classify each email and assign a category.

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

    # High-confidence kid keywords: auto-include (bypass AI)
    # These are specific enough to never match adult-only emails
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
        # Parent-addressed phrases (unambiguous)
        'your child', 'your son', 'your daughter', 'your student',
        'your camper', 'your player', 'your athlete', 'your dancer',
        'your swimmer', 'your scout', 'your teen',
        'dear families', 'dear parents', 'dear caregivers',
        # Organizations (kid-specific)
        'pta ', 'pto ', 'ptsa', 'booster club',
        'cub scouts', 'girl scouts', 'boy scouts', 'brownie troop',
        'little league', '4-H',
        # Platforms (always kid-related sender domains)
        'parentsquare', 'classdojo', 'konstella', 'brightwheel',
        'seesaw', 'bloomz', 'myschoolbucks', 'schoolcafe',
        'signupgenius', 'schoolmessenger', 'powerschool',
        'classroom.google.com', 'classroom-noreply',
        'teacherlists', 'scoutbook', 'teamsnap', 'sportsengine',
        'gamechanger', 'leagueapps', 'jackrabbitclass', 'iclasspro',
        'campminder', 'campbrain', 'campdoc',
        'lifetouch', 'mylifetouch',
        # NOTE: 'scholastic' was previously auto-include but Scholastic also
        # sends pure marketing promos ("25% off summer reading"). Moved to
        # BOOST_KEYWORDS below so the AI classifier judges each one. Real
        # school book-fair / book-order emails still get caught there.
        'tadpoles', 'himama', 'lillio', 'childpilot',
        'flocknote',
        # Kid medical (specific)
        'pediatric', 'well child', 'well visit', 'immunization',
        'orthodontist', 'braces', 'speech therapy', 'occupational therapy',
        'booster shot',
        # School-adjacent
        'yearbook', 'snack duty', 'carpool',
        'volunteer sign up', 'class parent',
        # K12 domains
        '.k12.',
    ]

    # Medium-confidence keywords: always send to AI for classification
    BOOST_KEYWORDS = [
        # Activities (could be adult classes too)
        'recital', 'rehearsal', 'ballet', 'dance class', 'dance recital',
        'baseball', 'soccer', 'basketball', 'swimming', 'gymnastics',
        'karate', 'taekwondo', 'martial arts', 'hockey', 'lacrosse',
        'volleyball', 'cheerleading', 'figure skating', 'ice skating',
        'tennis lesson', 'swim lesson', 'swim meet', 'track meet',
        't-ball', 'flag football', 'wrestling', 'cross country',
        'fencing', 'rowing', 'rock climbing',
        # Arts
        'drama class', 'theater', 'theatre', 'choir', 'band',
        'orchestra', 'art class', 'pottery class', 'robotics', 'coding class',
        'chess club', 'stem class', 'lego',
        # Events
        'spring show', 'winter concert', 'fall festival', 'end of year',
        'costume', 'performance', 'tournament', 'game day',
        'practice schedule', 'team photo', 'graduation',
        'belt test', 'level up', 'court of honor', 'merit badge',
        # Camps
        'summer camp', 'day camp', 'sleepaway camp', 'camp registration',
        'camp packing', 'cabin assignment',
        # Tutoring/enrichment
        'kumon', 'mathnasium', 'sylvan', 'huntington learning',
        'code ninjas', 'outschool', 'varsity tutors',
        'tutoring', 'sat prep', 'act prep', 'psat',
        'reading level', 'math level',
        # Religious ed
        'sunday school', 'hebrew school', 'ccd', 'confirmation class',
        'vacation bible', 'bar mitzvah', 'bat mitzvah',
        'first communion', 'faith formation', 'youth group',
        # College prep
        'college prep', 'campus visit', 'common app', 'fafsa',
        'college board', 'financial aid',
        # Invites (could be adult or kid)
        'birthday party', 'playdate', 'evite.com', 'paperlesspost.com',
        'partiful.com', 'punchbowl.com',
        # Childcare/logistics
        'aftercare', 'before care', 'extended day', 'latchkey',
        'daily report', 'incident report',
        'miss rachel', 'dancewithmissrachel',
        # Misc
        'parent-teacher conference', 'parent conference',
        'enrollment', 'registration open', 'tuition',
        'fun run', 'spirit wear', 'fundraiser',
        # Scholastic (book fair / book order are real, but their marketing
        # promos look identical at the keyword level — let the AI judge each)
        'scholastic',
    ]

    # Negative keywords: demote from auto-include back to AI review
    NEGATIVE_KEYWORDS = [
        'unsubscribe from', 'your order has shipped', 'your payment',
        'your subscription', 'manage preferences', 'view in browser',
        'auto-reply', 'automatic reply', 'out of office',
        'your invoice', 'your receipt', 'your order',
    ]

    # Sender domains that are NEVER kid-related (skip entirely)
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
    ]

    def _keyword_pre_filter(self, emails: List[Dict]) -> tuple:
        """
        Tier dispatch. First match wins, ordered from strongest user
        signal to weakest:

          Tier 0 — User-driven blocklist (blocked_senders / blocked_domains).
                   Explicit user opt-out — beats everything below.

          Tier 1 — A1 DISMISS-RULE (gated by C5 lite cohort split).
                   If the user has dismissed >=DISMISS_RULE_THRESHOLD items
                   from this sender_domain in the last
                   DISMISS_RULE_WINDOW_DAYS AND the domain is not personal
                   (gmail/yahoo/hotmail/icloud), suppress without LLM.
                   Intentionally placed BEFORE Tier 2's learned_senders
                   cache so user behavior overrides AI prior — a sender
                   the LLM previously classified as school but the user
                   is silently rejecting gets suppressed.

          Tier 2 — learned_senders cache (per-user, populated by prior LLM
                   classifications): zero AI cost.
                     * skip:  drop the email
                     * school: auto-include

          Tier 3 — Hardcoded EXCLUDE_SENDER_DOMAINS denylist.

          Tier 4 — AUTO_INCLUDE keywords: bypass AI on high-confidence
                   kid keywords (when no negative keywords present).

          Else  — needs_classification: send to AI classifier.
        """
        auto_include_ids = []
        needs_classification = []

        # Build a per-user lookup of learned sender bindings (one DB call)
        learned = {}
        if self.user_id and self.db:
            try:
                for row in self.db.list_learned_senders(self.user_id):
                    d = (row.get('domain') or '').lower()
                    if d:
                        learned[d] = (row.get('classification') or '',
                                      row.get('confidence') or 0)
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

        # Per-user blocklist: explicit user-driven prune list. Hard
        # drop in tier 0 — beats every other classification path,
        # including learned 'school:' bindings. If the user said
        # "I never want this sender", we honor that.
        blocked_emails: set = set()
        blocked_domains: set = set()
        if self.user_id and self.db:
            try:
                blocked_emails = {b['sender_email'] for b in self.db.get_blocked_senders(self.user_id)}
                blocked_domains = {b['domain'] for b in self.db.get_blocked_domains(self.user_id)}
            except Exception as e:
                print(f"[Scanner] Could not load blocked_senders/domains: {e}")

        try:
            from sender_utils import extract_domain
        except Exception:
            extract_domain = lambda s: ''

        import re as _re
        for email in emails:
            sender = (email.get('sender', '') or '').lower()
            text = f"{sender} {email.get('subject', '')} {email.get('snippet', '')}".lower()

            # Tier 0: user-driven blocklist (sender or whole domain).
            # Match against the bare email address embedded in the
            # sender string, plus the extracted domain.
            if blocked_emails or blocked_domains:
                m = _re.search(r'<?([\w.+\-]+@[\w.\-]+)>?', sender)
                bare_addr = m.group(1).strip().lower() if m else ''
                bare_domain = extract_domain(sender) or ''
                if bare_addr and bare_addr in blocked_emails:
                    continue
                if bare_domain and bare_domain in blocked_domains:
                    continue

            domain = extract_domain(sender)

            # A1 dismiss-rule: runs BEFORE learned_senders cache lookup.
            # User behavior overrides AI prior. Approved gate 2, May 6 2026.
            #
            # (Labeled Tier 1 here because the pre-existing user-driven
            # blocklist already occupies Tier 0. Explicit opt-out > implicit
            # dismiss behavior > AI prior. The invariant the gate-2 review
            # cared about — A1 fires before learned_senders — holds.)
            if (a1_on and self.db and domain
                    and domain not in PERSONAL_DOMAINS):
                try:
                    recent_dismisses = self.db.count_recent_dismisses_for_sender_domain(
                        self.user_id, domain, days=DISMISS_RULE_WINDOW_DAYS,
                    )
                    if recent_dismisses >= DISMISS_RULE_THRESHOLD:
                        # Audit log so we can see the rule firing in
                        # production logs without grepping the DB.
                        print(
                            f"[A1] suppressed email {email.get('id')!r} "
                            f"from {domain!r} for user {self.user_id} "
                            f"({recent_dismisses} recent dismisses)"
                        )
                        # Write the audit row to classification_outcomes
                        # so the kill-criteria measurement can find it.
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
                        continue
                except Exception as e:
                    print(f"[A1] dismiss-rule lookup failed (non-fatal): {e}")

            # Tier 2: per-user learned binding from prior LLM classifications.
            if domain and domain in learned:
                cls, conf = learned[domain]
                if cls == 'skip' and conf >= 2:
                    # Confident skip — don't even consider this email
                    continue
                if (cls.startswith('school:') or cls == 'kid_relevant') and conf >= 1:
                    # Trusted school OR sender bound to a kid via prior
                    # user correction (Ship 1 May 7 2026 — closes the
                    # loop that A3's learned_senders write opens).
                    # Auto-include without AI judgment.
                    auto_include_ids.append(email['id'])
                    continue

            # Tier 3: hardcoded non-kid sender domains denylist.
            if any(d in sender for d in self.EXCLUDE_SENDER_DOMAINS):
                continue

            # Tier 4: keyword pre-filter.
            has_negative = any(kw in text for kw in self.NEGATIVE_KEYWORDS)
            has_auto = any(kw in text for kw in self.AUTO_INCLUDE_KEYWORDS)

            if has_auto and not has_negative:
                auto_include_ids.append(email['id'])
            else:
                needs_classification.append(email)

        return auto_include_ids, needs_classification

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
        kept = []
        for email in emails:
            sender_raw = email.get('sender', '') or ''
            subject_raw = email.get('subject', '') or ''
            sender_lower = sender_raw.lower()
            subject_lower = subject_raw.lower()
            labels = email.get('labelIds') or []

            reason = None
            if 'dailynest' in subject_lower or 'daily nest' in subject_lower:
                reason = 'brand_subject'
            elif 'dailynest' in sender_lower:
                reason = 'brand_sender'
            elif 'parentos' in subject_lower or 'parentos' in sender_lower:
                reason = 'parentos_legacy'
            elif 'SENT' in labels:
                reason = 'sent_label'
            elif self_email and self._normalize_email(sender_raw) == self_email:
                reason = 'self_sender'
            elif any(m in subject_lower for m in self._DEV_MARKER_SUBJECTS):
                reason = 'dev_marker_subject'

            if reason:
                print(
                    f"[Scanner] Excluded own email: "
                    f"from={sender_raw[:60]!r} "
                    f"subject={subject_raw[:80]!r} reason={reason}"
                )
                continue
            kept.append(email)
        return kept

    def _fetch_email_metadata(self, hours_back: int) -> List[Dict]:
        """Fetch just metadata (sender, subject, snippet) for classification."""
        after_time = datetime.now() - timedelta(hours=hours_back)
        after_timestamp = int(after_time.timestamp())

        # Skip Gmail Social tab (social media notifications).
        # NOTE: We intentionally include Promotions — Gmail often miscategorizes
        # school/camp/activity emails as Promotions because they're bulk sends.
        results = self.service.users().messages().list(
            userId='me',
            q=f"after:{after_timestamp} -category:social",
            maxResults=200
        ).execute()

        messages = results.get('messages', [])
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

            prompt = f"""You are helping a parent filter their emails to find kid-related and family-related items. You do NOT know the family's details in advance. Figure it out from context.

Here are email summaries. For each one, decide if it's KID-RELATED or NOT.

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
                print(f"    Classification error: {e}")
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
