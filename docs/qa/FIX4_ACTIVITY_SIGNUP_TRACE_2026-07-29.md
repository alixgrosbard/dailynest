# FIX #4 — activity_signup 0%: the two traces, and what is still unproven

September class audit follow-up, 2026-07-29. Two measured failures from the
founder's real Sept-2025 corpus run, traced to their mechanism before any code
was written (ledger M2: no fix built from a plausible story).

Both fixes ship **dark**. Neither has been proven against the corpus yet —
that requires an ADMIN_KEY session and a quiet-window re-run. Read the "still
unproven" section before treating either as done.

---

## Receipt 1 — "extracted.start = False": a season start we never emitted

### What was measured

One corpus email demanded a season start date; the audit scored
`detail.extracted.start == False` and `activity_signup` full_rate 0.0.

### The trace

1. The harness parses with `september_class_audit.run_class_audit` ->
   `parse_fn = parser._parse_batch` (september_class_audit.py:616).
2. `ClaudeParser._parse_batch` (claude_parser.py:5517) delegates to
   `_parse_batch_single`, which ends `return json.loads(response_text)`.
   **No post-extraction validator runs on that path** — no grade filter, no
   marketing hide, no out-of-season guard, no date sanity.
3. Therefore the missing start event was never dropped by a filter. It is what
   the model returned.
4. Dumping the fully-assembled 63.5 KB prompt and grepping it: outside
   camp-specific text and two ACTION-EVENT LINKING *examples* ("Submit camp
   registration deposit" before "Summer camp begins"), **no rule anywhere says
   a program's start date is an event.** The only recurrence rule was rule 4,
   purely narrowing: "For 'weekly' or 'recurring' mentions from official
   providers: only create ONE event for the next upcoming occurrence."

### The class

A stated program / season / class-series START date is not modelled as an
event. Not one sender, not one email shape — every activity sign-up email in
September carries this.

### The change

`SEASON_START_EXTRACTION` (default OFF, `claude_parser.py`
`_season_start_extraction_enabled`). Rule 4 is **rewritten, not added to**: the
old one-liner survives verbatim as the "no stated start date" sub-bullet, so
the model reads one coherent rule about program cadence instead of a narrowing
rule beside a widening one (the B2 contradiction lesson). The rewrite says:

- a stated start date is an EVENT even when the email is a sign-up, payment,
  or confirmation;
- the registration deadline stays a separate action item, linked via
  `related_event_title`;
- a stated recurring slot ("Mondays at 3:30pm") is copied verbatim into the
  start event's `description` (interim only — see the recurrence brief);
- it never overrides rule 1 (no start date stated => no start event, never
  guessed from the deadline or the send date);
- a retailer's "sale starts Friday" / "enrollment opens Monday" is explicitly
  NOT a program start.

Moratorium: no scanner tier, filter, or guard added. One prompt rule replaced
by one prompt rule.

---

## Receipt 2 — programs@tennisinnovators.com "You're all set": FAILED_CAPTURE

### The trace

1. The audit replays against a shadow DB seeded by
   `sim_september._seed_shadow_db` (sim_september.py:208-273), which copies
   **children, priorities, and watched senders only**. It does not copy
   `learned_senders` and does not copy blocked senders.
2. So on that run Tier 0 (user blocklist), Tier 1 (A1 dismiss rule) and Tier 5
   (learned skip) were **structurally inert** — the September audit's known
   Tier-5-through-September finding cannot be the explanation here.
3. Replaying the real sender/subject through the real
   `SmartScanner._keyword_pre_filter` with an empty learned table puts the
   email in `needs_classification`: not `EXCLUDE_SENDER_DOMAINS`, not
   `attribution_rules.is_marketing_sender` (returns False), not
   `ACTIVITY_PLATFORM_DOMAINS`, no `STRONG_NEGATIVE` hit.
4. Therefore the drop happened in `_classify_emails` — the AI classifier.
5. The classifier prompt names **tennis exactly once**, on the NOT-kid-related
   side: *"Adult recreational sports leagues (the parent's own tennis, golf,
   softball, etc.)"* — and omits tennis from the youth-activity enumeration
   (ballet, baseball, soccer, basketball, swimming, gymnastics, karate, hockey,
   lacrosse, volleyball, cheerleading, scouts, robotics, coding, chess club,
   drama, theater, choir, band, orchestra). A bare confirmation subject with no
   kid word in it therefore has exactly one prompt signal available, and it
   points at "the parent's own tennis".

### The class

**Prompt asymmetry**, not a missing sender. Sports that adults also play
(tennis, golf, track, squash, rowing, skiing, riding) carry a negative signal
and no positive one, so their youth programs read as the parent's own
recreation whenever the email doesn't say otherwise.

### The change

`YOUTH_SPORT_CLASSIFIER_FIX` (default OFF, `smart_scanner.py`
`_youth_sport_classifier_fix_enabled`). Two lines:

1. youth versions of adult-played sports join the kid-related enumeration;
2. the adult exclusion is narrowed to require an actual adult signal (adult /
   men's / women's league, the parent is the player) and defers explicitly to
   the standing "when in doubt, INCLUDE the email" instruction.

**Deliberately NOT**: a new tier, a keyword auto-include, a domain allowlist.
A bare "tennis" subject with no kid signal still reaches the AI and can still
be rejected on its merits — that is the B-13 / 945 constraint, kept.

**Known cost, stated plainly**: an email about the parent's own adult tennis,
golf, or softball that gives no adult signal moves from "AI rejects" to "AI may
include" — more noise, recoverable in the digest. That is why it ships dark and
why the hub should look at it before the flip.

---

## Verified in this session

- Flag-OFF prompts are **byte-identical to HEAD**, proven by SHA-256 of both
  assembled prompts built from the pre-change files and the post-change files:
  classifier `22be886b…` (3060 chars) and parser `fa6948eb…` (63502 chars),
  identical on both sides.
- `tests/test_season_start_and_youth_sport.py` — 22 tests: flag semantics,
  prompt assembly on/off, off-path byte identity, the acceptance criterion
  scored through the CANONICAL `september_class_audit.score_email_class`, the
  tennis shape surviving the whole keyword waterfall, "this is not an
  allowlist", and over-capture guards.
- Full suite green before commit.

## Still unproven — what the next corpus run must answer

1. With `SEASON_START_EXTRACTION=1`, does `activity_signup` full_rate move off
   0.0 on the founder's Sept-2025 corpus, and specifically does
   `detail.extracted.start` flip True on the failing email?
2. With `YOUTH_SPORT_CLASSIFIER_FIX=1`, is the Tennis Innovators confirmation
   CAPTURED?
3. Precision counter-check: does the capture audit (the dropped-pile sample)
   show any new adult-recreation noise from the narrowed exclusion?

No model call was possible in this session (no `ANTHROPIC_API_KEY`, no corpus
access), so nothing here claims model behaviour changed — only that the input
the model reads did, in the specific place the trace localized the failure to.

## Rollback

Unset (or set to `0`) `SEASON_START_EXTRACTION` and `YOUTH_SPORT_CLASSIFIER_FIX`
in the Render web-service env. Both are read at call time, so the next parse /
next scan reverts with no redeploy. Flags are independent; either can be pulled
alone.

---

## RESOLVED 2026-07-30 — question 2's answer: the audit was wrong, not the capture

The 2026-07-30 post-fix corpus run (YOUTH_SPORT_CLASSIFIER_FIX live, verified
in /admin/flags) STILL recorded the Tennis Innovators email as FAILED_CAPTURE.
Fetching the actual email (admin/email-body, gmail id `19983543c7c012ed`)
closed the case:

- The body is a **Klaviyo marketing blast for the provider's ADULT drop-in
  program** ("Tennis Innovators HITT — COMMITTED TO YOUR FLEXIBILITY. Book
  your spot up to 5 minutes before class", Calendly booking links, unsubscribe
  footer). No kid, no registration fact, no date, no season. The other
  September tennisinnovators.com email is the same shape.
- The household has **no tennis enrollment registered anywhere**
  (`children.activities` and `kid_profiles.current_activities` both checked
  in prod — chess/baseball/basketball/gymnastics/dance, no tennis).
- So the AI classifier rejected it **correctly**, in both flag states. The
  symmetric prompt could not and should not flip it.

The failing layer was the AUDIT: pass 1 tags from a 300-char snippet ("You're
all set" + a tennis sender reads like a signup confirmation), its own prompt
promises "a later full-body pass verifies", but the demand pass never ran on
dropped emails — `score_email_class` condemned every tagged-but-dropped email
as FAILED_CAPTURE with detail `{}`. A correctly-dropped marketing blast was a
permanent, unfixable capture failure on the scorecard.

Fix: `CLASS_AUDIT_EXONERATE_DROPPED` (default OFF, september_class_audit.py).
When on, tagged-but-dropped emails get the same full-body demand pass; a body
that demands nothing for the tagged class scores `DROPPED_NO_DEMANDS`
(excluded from measurable, receipts kept); a body with real demands stays
FAILED_CAPTURE and the detail now names the lost facts. Fail-conservative on
any fetch/demand failure. The audit result's `flags` block now also echoes
`youth_sport_classifier_fix` / `season_start_extraction` /
`class_audit_exonerate_dropped` so a scorecard is never attributed to a flag
state by hand again. Tests: `tests/test_class_audit_exonerate_dropped.py`.

The youth-sport prompt change itself remains live and unrefuted — this corpus
simply never contained a real dropped youth-tennis confirmation to prove it
on. Watch for one; do not count the HITT blasts against it.
