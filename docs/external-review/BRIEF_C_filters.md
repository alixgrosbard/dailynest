# External review — Brief C: filter / suppression stack

*Paste this whole file into the model. Source excerpts are curated from the real
`smart_scanner.py`, `attribution_rules.py`, `judge_consumer.py`,
`learned_patterns.py`, `membership_org_filter.py`, and `grade_utils.py` as of
commit `6718462` (2026-07-18). Line numbers cite that commit. Examples use
placeholder families — no real names.*

---

## 1. Product context (read first)

DailyNest is a daily email digest for parents of school-age kids (pre-K–grade 8).
Before an email is ever parsed, a first-pass classifier (`smart_scanner.py`) runs
a **cascade of ~15 tiers** that either force-INCLUDE an email (route it to
extraction), DROP it (never seen again), or send it to an AI relevance
classifier. After extraction, more suppression layers (a relevance **judge**,
**LUP** dismiss-learning, a **membership-org** filter, and the **grade guard**)
can hide items. Every tier exists to keep marketing / retail / noise out of the
digest.

~46 families use it. The cardinal sin of this whole subsystem is a **silent
drop**: a legitimate school email the parent never sees, with **no recovery
surface**. Two important asymmetries:

- **Post-extraction hides are recoverable.** Anything hidden after extraction
  (judge, LUP, membership-org, grade guard) is stored with a `hidden_reason` and
  shown in a "We hid the following items…" footer the parent can tap to un-hide.
- **Pre-extraction scanner drops are NOT.** A Tier-2/5/6 scanner drop happens
  *before* parsing, so nothing persists to the DB and no footer entry exists. The
  only trace is an admin-only `capture_log` row. This is the dangerous class.

**Why September:** the first two weeks of September bring the year's highest
volume — every school, PTA, league, and after-school program onboarding at once,
much of it from **first-contact senders** (schools/programs never seen before)
and delivered via **bulk-mail platforms** (Mailchimp, Constant Contact) that
carry Gmail's `CATEGORY_PROMOTIONS` label or promo-shaped subjects. This is
precisely the traffic the suppression stack is most likely to mistake for
marketing. What we wrongly drop, we drop for 46 families at once.

Your job: find which **legitimate September email classes** match a suppression
pattern, and which **tier pairs compose** into a silent drop.

---

## 2. Your mandate (adversarial)

You are a hostile reviewer. Assume every filter is over-eager until proven safe.

- Enumerate the legitimate September email classes that match a drop/hide pattern.
- Find tier **pairs** that compose into a silent drop that neither tier causes
  alone. §7 lists 20 pairs **already known** — your job is to find the ones we
  **missed**, and to note where a listed pair's stated fix may be incomplete.
- For **every** finding, give a **reproduction email shape** (sender, subject,
  body/label sketch) plus the family/flag state that triggers it.
- Rank by severity (§6), and mark whether the drop is **recoverable** (post-
  extraction, has a footer) or **SILENT** (pre-extraction, no surface).

Find defects and prove them. Do not propose rewrites.

---

## 3. The scanner cascade — every tier, in order

Source: `smart_scanner.py:_keyword_pre_filter` (~1305–2102). **First match wins.**
Positive tiers `continue` into the auto-include list; drop tiers `continue` past
extraction; anything not matched falls to the AI classifier. Every drop calls
`_record_verdict(...)` which writes a `capture_log` row (admin-only).

- **Tier 0 — user blocklist** (`:1528`). `blocked_senders` / `blocked_domains` →
  drop. User-driven, always wins.
- **Tier 1 — A1 dismiss-rule** (`:1542`). If the user has dismissed ≥ threshold
  emails from this domain in a window → drop. Skipped for `PERSONAL_DOMAINS`.
- **Tier 1.5 — camp-recall force-INCLUDE** (`:1573`). A camp's real logistics
  email (first day / schedule / forms) force-included so the drop tiers below
  can't lose it. Fires on camp domain / registered camp / camp-logistics signal.
  A **weak-trigger** camp include that is *also* known marketing YIELDS to the
  drop tiers (`_camp_marketing_guard_enabled`, default OFF).
- **Tier 1.5a — detected-camp domain force-INCLUDE** (`:1593`). Domains detected
  as this family's camp from their own inbox. Gated `CAMP_DETECTION_ENABLED`
  (default ON).
- **Tier 2 — vendor denylist** (`:1645`). `any(d in sender for d in
  EXCLUDE_SENDER_DOMAINS)` → drop. **Substring** match against the full sender.
- **Tier 2.05 — transactional-subject drop** (`:1653`). Regex on order/shipping/
  receipt phrasing. **September exemption added (task #215):** before dropping,
  exempt when (a) sender domain matches a registered school / trust-floor token,
  (b) a registered kid's name is present, or (c) an AUTO_INCLUDE keyword is in the
  subject/snippet. Regex:

  ```python
  _TRANSACTIONAL_SUBJECT_RE = re.compile(r'(?i)\b('
    r'estimated\s+arrival|out\s+for\s+delivery|has\s+shipped|...|'
    r'order\s+(?:confirmation|confirmed|shipped|received|estimated)|'
    r'order\s+#\s*\d+|tracking\s+(?:number|no\.?|#)|'
    r'your\s+(?:order|receipt|invoice|refund)\b|'
    r'(?:payment|shipment)\s+(?:confirmation|received))\b')
  ```

- **Tier 2.06 — Google Calendar cancellation** (`:1712`). Drops "Canceled event:
  … @ …". Gated `CALENDAR_CANCEL_SKIP` (default ON).
- **Tier 2.1 — marketing-strict drop** (`:1725`). `marketing_drop_decision(sender,
  text, household_tokens)` — see §4. Known-marketing domains drop; a **conditional**
  domain (venue / learned-marketing) drops only if it's NOT about the kid.
- **Tier 2.15 — camp flag** (`:1761`). Marks camp-shaped mail `_appears_camp` so a
  later skip can't lock it out. Include-only; drops nothing.
- **Tier 2.25 — CATEGORY_PROMOTIONS telemetry** (`:1775`). Logs only; no effect.
- **Tier 2.5 — activity-platform allowlist** (`:1819`). Domain in
  `ACTIVITY_PLATFORM_DOMAINS` → force-INCLUDE.
- **Tier 3 — school-token match** (`:1845`). Registered school's compressed form
  matches the sender domain at a label boundary → force-INCLUDE. Boundary match
  lets the gate go to 3 chars so "PS 9" → `ps9.org` matches without matching
  `shops9inc.com`.
- **Tier 3.5 — kid first-name match** (`:1859`). Kid's first name in **sender +
  subject + snippet** (body NOT scanned) → include. Common-word names (Jay, Mason)
  additionally require an AUTO_INCLUDE keyword.
- **Tier 4 — AUTO_INCLUDE keyword** (`:1893`). Any AUTO_INCLUDE keyword present
  AND no STRONG_NEGATIVE keyword → include. (Keyword list in §4.)
- **Tier 5 — learned-sender cache** (`:1906`). A `skip` binding (conf ≥ 2, within
  `SKIP_TTL_DAYS = 90`) → drop. **Two September bypasses added (task #210):** a
  **trust floor** (never enforce a skip whose domain matches a registered
  school/program token → route to AI, sets `_skip_bypass`) and a **back-to-school
  amnesty** (`_skip_amnesty_enabled`, default OFF: Aug 15–Sep 30, all skips
  unenforced → AI re-read). A camp-flagged email (Tier 2.15) also bypasses a fresh
  skip. A `school:` / `kid_relevant` positive binding (conf ≥ 1) force-INCLUDES.
- **Tier 6 — CATEGORY_PROMOTIONS hard-suppress** (`:1960`). If
  `PROMOTIONS_HARD_SUPPRESS_ENABLED` AND user in the 14-email allowlist AND not
  `_skip_bypass`: an email carrying `CATEGORY_PROMOTIONS` → drop. **First-contact +
  personal-domain guard added (task #218):** `_promo_drop_exempt(domain)` returns
  True (→ keep, route to AI) for a personal domain (gmail/yahoo) OR a domain with
  **zero prior capture_log history** for this user.
- **Tier 6.5 — promo-subject regex** (`:2024`). Same gate as Tier 6. Drops when
  `_subject_looks_promo(subject)`. **Two-track (task #219):** a PURE-RETAIL tell
  (`_SUBJECT_PROMO_REGEX`: `20% off`, BOGO, sitewide, `$X off`, clearance…)
  matches alone; an URGENCY tell (`last/final day`, `free trial`, `hurry`) only
  counts when a **retail co-signal** (`% off`, `$X off`, `sale`, `coupon`, `deal`…)
  appears in the same subject — otherwise it routes to the AI.
- **Tier 6.7 — retail-brand leak drop** (`:2058`). Gated `MARKETING_LEAK_FIX_ENABLED`
  (default OFF, **fleet-wide** when on, NOT allowlist-scoped).
  `marketing_leak_drop(sender, subject)` — see §4. **One signal only:** sender's
  registrable root is a known national retail brand. The promo-SUBJECT path was
  **removed** here after a 2026-06-28 review found it dropped genuine kid mail
  (troop popcorn "last day to order", studio "early-bird ends Friday", first-
  contact camp "$50 off ends tonight").
- **Own-email exclusion** (`_exclude_own_emails`, `:2353`, runs *before* the
  cascade). Drops mail the parent sent (SENT label / self-sender). **Self-forward
  whitelist added (task #223):** a subject starting `Fwd:`/`FW:` is kept as an
  explicit hand-off, and own-email exclusions are now recorded to `capture_log`.

### The AUTO_INCLUDE keyword list (Tier 4 / Tier 2.05 exemption / Tier 3.5)

`smart_scanner.py:703–745`. Abridged — note what is and isn't here:

```
permission slip, field trip, picture day, school closed, no school, snow day,
half day, early dismissal, report card, spirit day/week, pajama day, book fair,
science fair, field day, school supply list, back to school night, kindergarten,
preschool, elementary, middle school, school bus, iep meeting, 504 meeting,
your child/son/daughter/student/camper/dancer/scout, dear families/parents,
pta /pto /ptsa, cub/girl/boy scouts, parent portal, family portal,
parentsquare, classdojo, konstella, brightwheel, seesaw, bloomz, signupgenius,
schoolmessenger, powerschool, lifetouch, campminder, campbrain, campdoc, ...
```

Note the September gaps you should probe: `phase-in`, `class placement`,
`class list`, `health forms`, `orientation`, `meet the teacher`, `emergency
contact`, `tuition` (present), `aftercare` — which of these are NOT in the list,
so a first-contact bulk sender with one of them gets no Tier 4 rescue?

---

## 4. The shared drop predicates (attribution_rules.py)

**`marketing_drop_decision`** (Tier 2.1), `:359–393`:

```python
def marketing_drop_decision(sender, email_text='', household_tokens=()):
    domain = _domain_of(sender)
    if domain not in _MARKETING_DOMAINS and domain not in _LEARNED_MARKETING_DOMAINS:
        return False
    conditional = domain in _VENUE_DOMAINS or domain in _LEARNED_MARKETING_DOMAINS
    if conditional:
        # 'unless it's about my kid' guard.
        if not household_tokens:
            return False            # task #214: empty tokens -> DON'T drop, route to AI
        if any(tok and tok in email_text for tok in household_tokens):
            return False            # names an enrolled program -> keep
    return True                     # unconditional retail domain, or conditional w/ no kid match
```

`household_tokens` are the family's school/activity/camp strings compressed to
≥ 5 chars (`smart_scanner.py:1418–1435`). Probe: a family whose only school is
"PS 87" compresses to 4 chars → empty tokens → after task #214 the conditional
domain now falls through to the AI (no longer an unconditional drop). Verify that
holds for *learned-marketing* domains too, not just venues.

**`marketing_leak_drop`** (Tier 6.7), `:544–583`: returns True only when the
sender root is in `_RETAIL_BRAND_ROOTS` (subdomain-tolerant). `.edu`/`.org` and
camp-platform roots are exempt. Reads no env var; the caller owns the flag. The
subject path was deliberately removed (945-incident class).

**`is_all_school_title`** (`:125`): 13+ regex patterns (all-school, school-wide,
P+T, PTA, town hall, field day, closing assembly, last day of school…). Used by
routing (stays Family), the grade guard (`_ALL_SCHOOL_KEEP`, never hide on grade
mismatch), and membership-org (a keep hook).

---

## 5. The post-extraction hide layers (recoverable — but still probe them)

**Grade guard** (`grade_utils.py:apply_grade_mismatch_guard`): hides an item whose
title names a grade matching no registered kid; sibling-rescue reattributes when
the grade matches a registered sibling. All-school titles are never hidden.
Recoverable (`hidden_reason='grade_mismatch'`). *(Full detail is in Brief B — for
this brief, probe the September case where a legit item names a grade the family
doesn't have registered because the advance hasn't fired.)*

**Relevance judge** (`judge_consumer.py`): the one place that turns a judge
verdict into a render action. Contract:

```
relevance == "drop"     -> mark_event_hidden / mark_action_hidden ('judge_relevance')
                           -> recoverable Hidden footer. NEVER delete.
relevance == "compress" -> kept + logged.
relevance == "show"     -> render normally.
FAIL-OPEN: any judge error/timeout/unparseable/missing verdict -> SHOW.
OVER-BLANK guard: the judge may never ERASE a confident prior kid.
```

Gated `JUDGE_RENDER_ENABLED` (default OFF) + `JUDGE_RENDER_SHADOW` (default ON =
compute + log, change nothing). Two default-OFF **floors** that downgrade a judge
drop to a keep: `JUDGE_FULFILL_FLOOR` (an unambiguous fulfill signal — form due,
closure, spirit day, bus logistics, RSVP) and `JUDGE_ACTIONABLE_FLOOR` (a
`parent_actionable == 1` action). Probe: with the judge in APPLY mode, which
September classes (a fundraiser that IS actionable, a "decide whether to join"
after-school signup that the family genuinely wants) does it mislabel as drop, and
does a floor rescue them?

**LUP dismiss-learning** (`learned_patterns.py:should_hide_item` +
`digest_sender.py:_lup_filter_for_render`): learns per-user patterns from
dismisses and hides matching items (`hidden_reason` LUP). `should_hide_item`
returns `(score < HIDE_THRESHOLD, ...)` over features (kid_match, grade,
activity_type, item_type). Global kill switch `LUP_FILTERING_ENABLED`; applies to
all users. Probe: can a dismiss pattern learned in spring/summer (e.g. the parent
kept dismissing a specific activity's weekly emails) hide the *September relaunch*
of that same activity, which the parent now wants?

**Membership-org filter** (`membership_org_filter.py:evaluate`): for
membership-org senders (JCC, synagogue, education foundation, scouting council),
hides GENERAL org content (galas, council news, fundraisers) unless the item has a
**child-specific hook**: names a registered kid *in the content*, an age/grade
band, a kid activity_type, an all-school title, or enrolled-program logistics
vocabulary. Attribution is deliberately **not** trusted as a hook (a school-binding
stamps a whole synagogue feed onto one kid). `MEMBERSHIP_ORG_FILTER_ENABLED`
(default OFF = shadow; ramped to all users when on). Recoverable. Probe: a
September membership-org email that IS actionable for the family (JCC after-school
registration opens, scouting troop fall sign-up) but names no kid and uses no
enrolled-logistics vocabulary — does it get hidden?

---

## 6. Severity rubric (rank every finding by this)

- **CRITICAL** — a legitimate September school-email **class** (not one message) is
  **SILENTLY** dropped pre-extraction (no footer, no recovery), OR a tier pair
  composes into such a drop.
- **MAJOR** — a legitimate class is dropped/hidden but the drop is *recoverable*
  (post-extraction footer), or the silent drop is bounded to a narrow shape/flag
  state.
- **MINOR** — over-suppression that degrades quality but the parent recovers.
- **NIT** — cosmetic / telemetry.

Mark every finding **SILENT** or **recoverable**.

---

## 7. The 20 known composition pairs — find what we MISSED

These 20 pairs were found by the Track-1 audit and **most have shipped fixes**
(referenced in the tier notes above). Treat them as *already known*. Your value is
in (a) pairs NOT on this list, and (b) any listed pair whose fix is incomplete.

1. Tier 5 skip TTL re-arm × Tier 3/3.5 rescue gaps (short school name / snippet-
   only kid-name / non-AUTO_INCLUDE keyword). *Fix shipped: trust floor + amnesty.*
2. Tier 2.05 transactional regex × tier ordering (ran before positive tiers).
   *Fix shipped: school/kid/keyword exemption.*
3. Tier 4 STRONG_NEGATIVE snippet veto × Tier 5 fresh skip OR Tier 6 PROMOTIONS.
4. Tier 6 PROMOTIONS × first-contact sender (all rescue predicates false). *Fix
   shipped: first-contact guard.*
5. Tier 6 PROMOTIONS × gmail platform denylist (personal domains can't learn a
   positive binding). *Fix shipped: personal-domain exempt.*
6. Tier 6.5 promo regex × AUTO_INCLUDE gaps for never-seen activity senders. *Fix
   shipped: urgency requires retail co-signal.*
7. Tier 2.1 conditional-domain guard × empty-token households (empty roster / short
   school name). *Fix shipped: empty tokens fall through to AI.*
8. Any deterministic scanner tier × the `/admin/recall` recover path (clears
   `processed_emails` dedup only, then re-runs the same deterministic tier and
   re-drops). *The multiplier that turns any single miss permanent.*
9. MAX_FETCH=400 newest-first truncation × catch-up scans > 24h. *Fix shipped:
   truncation visibility + oldest-first.*
10. Gmail `-category:social` exclusion × recall rescan using the same query. *Fix
    shipped: school-community-platform carve-out.*
11. `_exclude_own_emails` SENT drop × no capture_log recording. *Fix shipped:
    self-forward whitelist + capture_log record.*
12. Parser batch `max_tokens` → whole-batch `{}` × scan-time `mark_email_processed`
    × unread `_dropped_email_ids`. *Fix shipped: split-retry + dropped-id delete.*
13. Numeric-date master schedule missing `_looks_like_newsletter` × 12k middle-cut.
    *Fix shipped: numeric M/D detector.*
14. PDF-attachment text × 30k high-cap keyed only on the camp marker. *Fix shipped:
    attachment high-cap.*
15. Image-based PDF (pypdf empty) × OCR path walking only image MIME parts. *Fix
    shipped: scanned-PDF pointer fallback.*
16. Inline-image flyer skipped × tesseract possibly absent on Render. *Fix
    shipped: inline-image OCR after verifying the path is live.*
17. Portal-post emails (ParentSquare/ClassDojo) × rule 2i STEP 2 scoped to
    invitation services × link-fetcher portal skip. *Fix shipped: portal-post
    pointer action item.*
18. Rule 2m default-OFF × comma-separated date anchor bug. *Fix: 2m validated +
    flipped ON.*
19. HTML-table linearization × whitespace collapse × weekday-sanity gap. *Fix
    shipped: body_width=0, pad_tables=True.*
20. Tier 2 EXCLUDE_SENDER_DOMAINS substring-over-full-sender × mobilize.us dual-use
    (PTA also uses it) × precedence over positive tiers. *Open — verify whether Tier
    2's substring match still catches a PTA's own mobilize.us mail before Tier 3.*

**Where to hunt for the ones we missed:** the force-INCLUDE tiers (1.5 / 2.5 / 3)
composing with the yield-back paths; the `_skip_bypass` flag interacting with Tier
6/6.7 (does a trust-floor bypass survive all the way to the AI, or can Tier 6.7 —
which does NOT check `_skip_bypass` — still drop it?); the judge/LUP/membership-org
hides stacking on the *same* item; and any drop tier that fires on the residue
that a force-INCLUDE tier's YIELD path handed back.

---

## 8. The specific questions

1. **Which legitimate September classes match a suppression pattern?** Walk each
   of: room-parent Mailchimp blast from a gmail list; new-school Constant-Contact
   orientation newsletter; PTA fundraiser that IS actionable; school-photo vendor
   (Lifetouch) picture-day/retake mail; a portal-notification email; a
   membership-org fall-registration email. For each, name the tier that could
   suppress it and whether a rescue fires.
2. **Which tier PAIRS did we miss?** (§7 has the 20 known.) Focus on force-INCLUDE
   × yield-back, `_skip_bypass` × Tier 6.7, and stacked post-extraction hides.
3. **First-contact.** September is peak first-contact senders. Trace a never-seen
   new-school domain through the whole cascade under the *current* code (with the
   task-#218 first-contact guard). Where can it still be silently dropped?
4. **Flag state.** For each of `PROMOTIONS_HARD_SUPPRESS_ENABLED` (14-user
   allowlist), `MARKETING_LEAK_FIX_ENABLED` (fleet), `JUDGE_RENDER_SHADOW`,
   `LUP_FILTERING_ENABLED`, `MEMBERSHIP_ORG_FILTER_ENABLED`,
   `_skip_amnesty_enabled`: state what over-suppresses if the flag is in its
   *riskier* position during September.
5. **Recovery integrity.** For each SILENT finding, confirm whether
   `/admin/recall` can actually recover it, or whether the re-scan re-runs the same
   deterministic tier and re-drops (pair #8).

---

## 9. Required output format

Return **one ranked table**, most severe first:

| # | Severity | SILENT / recoverable | Tier(s) / location | September email class (reproduction) | Composition (which tiers) | Fix direction |
|---|----------|----------------------|--------------------|--------------------------------------|---------------------------|---------------|

Then below the table:

- **New-pairs appendix** — the composition pairs you found that are NOT in §7,
  each with the two (or three) tiers named and a reproduction email shape (From,
  Subject, labels, and the family/flag state).
- **One-paragraph "the single class most likely to be silently dropped in the
  first week of September, and why."**

Use placeholder families only (Family A, Kid 1, school "PS 9" / "The Anderson
School"). Keep it reproducible. No architecture essays.
