# DailyNest — Consulting Recommendation (2026-07-06)

> The deliverable from the 2026-07-05/06 senior engineering + product review.
> Written for Alix in plain language; engineering depth stays in the linked
> designs and the Production Log. Companion to `docs/SESSION_HANDOFF_2026-07-05.md`.
> PII-free (public repo).

---

## 1) What this review found, in one paragraph

The product's intelligence is right and its bookkeeping was wrong. The AI layers
(the Judge, the marketing filters, the critic) make correct calls on real customer
mail almost every time we checked. The failures customers saw came from the
plumbing around those calls: a safety net that resurrected hidden junk on its
event date, a subject line that could promise items the body didn't contain, a
"repair" pass that amputated deadline dates from complete sentences, verdicts
that were forgotten between sends, and hides that bound to database rows instead
of content so a re-sent newsletter minted fresh junk. Every one of those is a
bookkeeping defect, and bookkeeping defects are fixable — most were fixed and
verified in production during this review.

## 2) If we built DailyNest from scratch today

The test for every decision: **did the parent get the right reminder at the
right moment, even when the source email is two weeks buried?** "Dress him in
green tomorrow" the night before, from a camp newsletter sent June 22.

### What we would keep (these are right, and hard-won)

- **One calm daily email as the product.** Read, not clicked. No app-first
  temptation. The 78% open rate is the moat.
- **The live pipeline as the engine.** The Radar lesson stands: the ~20k-line
  pipeline encodes years of edge cases; intelligence gets applied TO it, not
  rebuilt beside it.
- **The Judge as the single semantic authority.** One model-backed judgment
  ("is this for THIS family's kids, and whose is it?") instead of N regexes.
  Every review this session confirmed its verdicts; the work is making them
  durable, not smarter.
- **Recoverable hides, never deletes.** The hidden-items footer as audit trail.
- **The safety-floor architecture.** Named-kid floor, fulfill floor, dollar
  guard: cheap deterministic backstops under the AI.
- **Ship dark, validate on real inboxes, one-switch rollback.** The only way to
  operate with no staging and a production that is someone's family calendar.

### What we would do differently (the from-scratch deltas)

**D1. One item, one identity, one memory.** Today an email becomes rows, and
every judgment (hide, kid, dedup, dismissal) binds to a row. Re-sends mint new
rows and the system forgets everything it knew. From scratch: every extracted
item gets a durable identity (its topic-core), and judgments attach to the
identity. Dismissed once = dismissed for every re-send. Judged junk once = junk
for every re-send. This is the durable-judgment build (§4) — retrofittable, in
progress tonight.

**D2. The reminder engine is the product, not the digest.** Today the digest
shows what's coming; from scratch, the core object is a REMINDER with a
fire-at-the-right-moment rule. A theme day fires the evening before ("lay out
the green shirt tonight"). A permission slip fires when due-minus-lead-time
hits, and REPEATS until done or dismissed — a buried email two weeks old should
generate tomorrow morning's line item, not just have appeared once two weeks
ago. Concretely retrofittable as a **lead-time model per item type**: theme
day → night before; forms/payments → N days before + day-of; trips → 2 days
before (pack) + day-of. The digest becomes the delivery vehicle for the
reminder engine, and "Today" stops meaning "dated today" and starts meaning
"act today."

**D3. Attribution as claims, not guesses.** A pill is a claim we can prove
(named in text, on the roster, or their enrolled program). Family is earned,
never a fallback. Unknown renders as no pill. This is agreed policy now;
from-scratch it would be the schema from day one.

**D4. Onboarding collects the data the guards need.** Kid + school + GRADE +
camps + co-parent, required. Half the attribution machinery exists to
compensate for missing roster data. Cheapest recall/precision win per hour of
work in the whole system.

**D5. Coverage is a measured number, not a hope.** A weekly recall metric on
real inboxes (the recall audit exists; make its number a KPI): of everything
kid-related that arrived, what % produced a digest item or a deliberate,
logged skip? From scratch this dashboard exists before the parser does.

**D6. Fifty flags fewer.** Flags are for rollout, then they retire. A standing
rule: every flag gets a retire-by decision when it ramps; the tower gets a
quarterly demolition pass (§6).

**D7. The email renders like a product, not a report.** Fewer links per row,
one "later" section instead of two, time chips standardized, plaintext that
reads like prose (§5). None of it structural; all of it felt.

### The ambitious arc: from digest to family autopilot

The founder's brief: be ambitious; the value prop is THE reminder at the right
moment from an email buried two weeks ago. The assets that make ambition
cheap: Gmail access, a working extraction pipeline, per-kid history, the
parent's trust, and five minutes of their attention every morning. Three
horizons, each shippable on the last:

**Horizon 1 — the digest becomes a reminder engine (weeks):**
- **"Tonight" block.** Tomorrow-morning logistics fire the evening before:
  "Lay out: green shirt (Spirit Day). Pack: towel + sunscreen (Water Day)."
  The dress-your-kid-in-green case, productized. (Lead-time model, D2.)
- **Repeat-until-done.** A due item repeats daily as the deadline nears until
  the parent taps "did it" or dismisses. A permission slip buried two weeks
  ago cannot fall through a single morning's glance.
- **Friday "next week needs."** Forward-looking: everything next week needs
  bought, signed, or packed — in time for the weekend errand run.
- **Registration radar (opt-in).** We already SEE "registration opens
  Tuesday 9am" emails — today we correctly drop them as solicitations. Flip
  them into a user-controlled superpower: "Want a reminder before Blue Starz
  fall registration opens?" Camps sell out in minutes; this is one of the
  highest-anxiety parent moments, and we're the only ones positioned to
  catch it.
- **Trust receipts.** One quiet footer line: "We read 47 school emails this
  week. 9 needed you." The value made visible without a single click.
- **Instant first digest.** New signup → scan 30 days back → the first digest
  arrives in minutes: "here's what's buried in your inbox right now." The
  wow moment happens during onboarding, not the next morning.

**Horizon 2 — the digest acts, not just informs (a quarter):**
- **Calendar autopilot.** A "DailyNest — Kids" Google Calendar we maintain:
  every verified event appears automatically, updates when the school moves
  it, vanishes on cancellation. Nobody clicks "+ Calendar" per item —
  read-only audiences never will; do it for them. (Provenance-tagged,
  one-tap undo, builds on the existing confirm pipeline + calendar scopes.)
- **Reply-to-anything.** Reply to the digest in plain words — "wrong kid,"
  "not ours," "what time is pickup Friday?" — and DailyNest answers or fixes,
  from the family's own mail corpus. Email-native assistant; no app, no
  dashboard, no new habit to learn.
- **Read the attachments.** Schedules that live in PDFs and linked docs
  (the verified Horace Mann gap) become extracted events like any email.
  Marketable in one sentence: "We read the attachments too."
- **Share the load.** The existing "Who's got it?" becomes a weekly split:
  each parent's items in their own digest, a nanny view with logistics only.
  The co-parent recipient system already exists; this gives it a job.

**Horizon 3 — the family memory (the moat):**
- **Year-over-year anticipation.** "Field Day is coming — last year Jack
  needed sunscreen, a water bottle, and a white shirt." child_history already
  stores the past; this replays it at the right moment. No competitor
  starting today has last year.
- **Day-of nudge tier.** The 7:45 AM text: "Green shirt today." The digest
  plans the week; the phone catches the morning. (Premium tier candidate.)

Sequencing rule: every Horizon-1 item rides the reminder engine (D2) — build
the lead-time model once, and Tonight/repeat/Friday/registration are
configurations of it, not separate systems.

## 3) The verified state after this review (what shipped)

Eleven commits shipped and verified on real production accounts 2026-07-06:

1. **Hide-authority** — the database's hide state is final at render. The
   "today safety net" that resurrected hidden marketing on its event date now
   respects hides; the subject line and preview text can only name items the
   body actually shows. Verified: five accounts, every queued retail promo
   suppressed, the founder's Thikra-class subject bug dead.
2. **Fact-preserving truncation** — the pre-send "repair" pass no longer
   amputates trailing dates from complete titles; deadline dates survive.
3. **Narrative grounding** — the AI opening line is vetoed if it names things
   the digest below doesn't contain (the "Mermaid Inna" class).
4. **Multi-kid safety layer** — dismissals hold against multi-kid follow-ups;
   per-kid timelines see multi-kid items; the explicit-name attribution pass
   is live for generically-tagged items.
5. **Cosmetic truths** — "Tomorrow's clear" said once; names capitalized;
   calendar links comma-safe; retail domain blocklist active at the scanner.

## 4) Durable judgment (the biggest lever) — SHIPPED founder-first Jul 6

Designed, red-teamed, adjudicated, built, principal-approved, and deployed
in one night (commits 6cc3f49/8e4a112/ad9e354). Live for the founder's
account; fleet ramp after her watch. Validated read-only post-deploy: zero
false would-hides across the four test accounts. Known limitation, accepted
deliberately: rows MIS-attributed to a registered kid (the Becky alumni
cluster) are shielded from automated hiding by the same guard that protects
real kid items — they wait for the judge attribution-correction phase
(shadow-first, next session). One new column, one small module
copying the existing critic-sweep pattern, one flag:

- **The Judge remembers.** Every stored item gets judged once and stamped;
  an after-send sweep drains the backlog a batch per day. No more 20-item cap
  leaving the tail unjudged forever.
- **Hides follow content.** A re-sent newsletter whose topic matches something
  the Judge already hid is born hidden (recoverably), with the named-kid and
  fulfill floors applying first and a veto for anything the parent ever
  un-hid. Becky's alumni cluster is the acceptance gate.

This closes the last structural noise mechanism. After it: marketing/adult
noise requires a genuinely NEW sender+format+topic to appear once, gets judged
within a day, and never returns.

## 5) Design & content direction (from the design review, founder decisions)

Cheap fixes shipping in the overnight polish batch: fold cards no longer
repeat their own title or carry per-line link clusters; kid pills get spacing
and a separator; empty spacing divs removed; plaintext rewritten as prose;
the truncation detector hardened.

Founder decisions queued (each with a mockup in the morning packet):
- **Row links:** cut "Edit" and "Who's got it?" from rows; keep
  `+ Calendar · Dismiss · See email`. (The designer proposed cutting to two;
  measured clicks say "See email" is the #1 used affordance — it stays.)
- **Sections:** merge "This Week" + "Coming Up" into one "Later" section.
- **"Memory kept":** keep as a one-line no-link confirmation, or cut.
- **Hero/subject coherence** and the blue-italic brand moment in the hero.

## 6) The patch tower, quantified (audited 2026-07-06) — the demolition plan

The soup-to-nuts audit, in numbers (all greppable):

- **The repo is not uniformly big — 58% of app code sits in 4 files**:
  web_server 26.3k LOC, digest_sender 16.8k, database 12.1k, claude_parser
  7.3k (out of ~108k app LOC total). Everything else is healthy.
- **125 env vars, ~95 of them feature toggles** — the patch-tower signature.
  30 files each hand-parse truthiness; 110 separate `*_enabled` gate
  functions. Highest-leverage single cleanup: one shared `env_flag()` helper.
- **~15,700 lines of dead Radar code** (incl. tests, 8.4% of the tree) are
  now safely deletable — the abandoned rebuild's modules are reachable only
  from diagnostics, never the live send path. (Two live exceptions: the
  critic modules stay; one constant must move out of radar_preview first.)
- **11 dead-but-parked allowlist constants** whose gates are hardcoded on —
  delete constant + gate together. One stays (the LUP allowlist, a
  documented one-flip rollback for a known silent-drop class).
- **~120 hand-maintained regex/keyword entries across ~7 POST-AI filter
  lists** duplicate judgments the Judge now makes — retire them into the
  judge prompt once durable judgment ramps fleet-wide. The PRE-AI lists
  (marketing domains etc.) stay: they earn their keep in saved AI tokens.
- **The render pipeline is ~15 sequential transforms with no ordering
  contract** — including one dedup pass that runs TWICE because folds
  reintroduce duplicates. This is the measured case for the assembly
  contract (§6.5).

Demolition order: (1) shared env_flag helper, (2) delete the Radar cluster,
(3) delete the 11 dead allowlists, (4) consolidate the 4 duplicate
title-normalizers into title_utils, (5) retire POST-AI pattern lists as
durable judgment ramps. Each step is mechanical, test-guarded, and
independently shippable in quiet hours.

## 6.5) Core architecture: what changes, what deliberately doesn't, and the triggers

Two core changes ARE recommended (and one is in flight): **judgment attaches
to durable item identities, not rows** (D1 / durable judgment), and **items
carry a fire-at-the-right-moment rule** (D2 / the reminder engine — a new
spine, not a feature). Everything else is deliberately incremental, for a
proven reason: the Radar rebuild lost to the live pipeline on real data.
Intelligence applied to working plumbing beats replacement plumbing.

Three pieces of core debt, with honest triggers rather than a rewrite:

- **The render assembly (digest_sender, ~16k lines of accreted passes).** The
  real debt. Tonight's resurrection bug was structural: a late "safety net"
  un-did an earlier layer's hide because nothing enforces stage ordering or a
  single item-state. Recommendation: an **assembly contract** — one ordered
  pipeline with named stages, one item-state object, and contract tests
  ("nothing after stage N may re-introduce an item stage M removed").
  Introduce it incrementally: write the contract tests against today's
  behavior first, then fold passes into stages one at a time. No big bang.
- **SQLite + one worker + in-process scheduler.** Right for ~50 families;
  breaks somewhere in the hundreds (send-wave concurrency, one disk, one
  process doing scan+AI+send+web). Triggers to act, not before: digest jobs
  regularly queuing past their window, or ~300+ active households. The move
  when triggered: Postgres + a separate worker/queue for digest runs. Doing
  it now would be premature; not naming it would be dishonest.
- **web_server.py (~22k lines, ~200 routes).** Ugly but flat, grep-able, and
  not customer-felt. Leave it; route-group extraction is refactor churn with
  no user value at this scale.

## 7) Coverage & September readiness (audited on prod, 2026-07-06)

**Ingestion recall is healthy — stop worrying about it.** The audit read the
actual flagged "misses" on three heavy accounts: effectively all false alarms
(retail, adult mail, newsletters correctly dropped). The "328 likely-missed"
metric is a loose regex, not a real signal; recalibrate it. School-year sender
coverage (PTA, ClassDojo/ParentSquare, sports leagues, tutoring, religious
school, pediatric portals) is already strong in the keyword/platform tiers.

**The real recall losses are downstream, and #1 is urgent:**

1. **The Judge may be over-hiding real activities.** ~245 hidden events
   fleet-wide are dated, carry a registered kid's name, and come from
   recognized camp/activity senders ("Camp Walden Phone Call #1",
   a named kid's soccer class). Hidden = lost for a read-only audience.
   An adjudication of a stratified sample ran tonight (result in the
   Production Log); if confirmed, a **recall guard** ships with — and gates —
   the durable-judgment ramp: never hide a dated, registered-kid event from a
   recognized activity sender.
2. **Extraction, not recognition, is the Horace Mann gap.** The camp's mail
   arrives and is captured every time; the dates live in the body/PDF and no
   event gets extracted. Fix = the already-scoped extraction fallback
   (recover_camp_dates / follow-the-link / body-date fallback). The "camp
   with no mail" coverage check conflates "no extracted event" with "no
   email" — fix the check too.
3. **September items, both currently absent, both small:** grade auto-advance
   (with parent confirm, not silent — kids repeat/skip) and a roster
   re-confirm banner when confirmation is >~6 months old (school changes).
   Ship in August. Also: don't let broad learned-skip bindings on shared
   platforms (Google Calendar) hide real recurring kid invites.

## 8) Priority order (the answer to "what next")

1. **Durable judgment** — ship dark, validate on Becky, ramp. (In flight.)
2. **Subject voice test** — 4 accounts, watch a week, then fleet. (Live for
   the cohort as of Jul 6.)
3. **The reminder engine** (D2) — build the lead-time model, then ship
   Horizon 1 on top of it: Tonight block, repeat-until-done, Friday preview,
   registration radar, trust receipts, instant first digest. This is the
   value-prop move and the ambition flagship.
4. **Onboarding required fields** (D4) + September items (grade advance,
   roster re-confirm) + the attachment/extraction fallback (Horace Mann fix).
5. **Calendar autopilot + reply-to-anything** (Horizon 2) — the "acts, not
   informs" leap; design after the reminder engine proves out.
6. **Design decisions batch** (§5) — one founder session, then a builder day.
7. **Coverage KPI** (D5) standing weekly; flag demolition (§6) quarterly.

## 9) Bookkeeping corrections for the next session

- **Full-suite test baseline is 111 pre-existing failures** (verified
  identical at base and HEAD on 2026-07-06 by diffing failing-test-name
  sets). Earlier notes claiming "43" or "8-10 known" undercount; don't chase
  phantoms — diff the failing-name set against the base commit instead.
- The "328 likely-missed emails" recall metric is a loose regex
  (recall_review._KID_CONTEXT_RE) — nearly all false positives on audit.
  Recalibrate before trusting it again.
- The "camp with no mail" coverage check conflates "no extracted event" with
  "no email" (the Horace Mann case) — fix check_camp_coverage to
  distinguish captured-but-unextracted.

---

*Maintained by the reviewer session. Update when the in-flight builds land.*
