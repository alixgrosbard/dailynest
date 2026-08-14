# Digest 2.0 — Let Claude make the digest

**Date:** 2026-08-14
**Status:** Proposal for Alix. Nothing here has been flipped, deployed, or changed in production.
**What this answers:** "Review tonight's changes, then give me a holistic proposal for a codebase that produces digests like a smart AI should — the digest Claude would write if I just connected my Gmail and asked."

---

## 1. Plain English, first

The digest got worse this week for an immediate reason and a deep reason.

**The immediate reason:** on August 12 at 5 PM Eastern, the Anthropic API spend cap was hit. Every AI call in the product failed for hours. The pipeline is built to "fail open" — when the AI can't answer, it lets things through instead of stopping. So real customers got digests containing a U-Haul quote, a newspaper salary article, a tech newsletter, and literally another product's digest email. New customers got that as their first impression.

**The deep reason:** the codebase stopped trusting the AI a long time ago, and started trying to out-think it with rules. Every time a digest had a wrong kid name or a junk row, someone added a Python rule to catch that one case. Four months of that produced roughly **109,000 lines of code** in the digest path, **209 feature flags**, and — this is the number that matters — **31 separate places in the code that can change a kid's name on a row, hide a row, or change its date** after the AI has spoken. The rendering file alone is 23,791 lines with 487 functions, many of which *rewrite the content* on the way out the door.

When you open Claude yourself and say "look at my inbox, what do I need to know about my kids," you get a great answer because Claude sees **everything at once** — all the emails, all the kids, the whole week — and applies judgment **once, holistically**. The pipeline does the opposite: it shreds each email into database rows early, throws away the surrounding context, and then 31 rule-writers fight over the corpses. The rules can never win that fight, because judgment isn't a rule.

**The proposal:** stop fighting the model and let it do the job. One Claude call reads the email window and *writes the whole briefing*. Code keeps the jobs code is good at — remembering what you dismissed, sending the email, the Hidden footer, billing — and gets out of the judgment business. The prototype of exactly this **was already built last night** (`oneshot_digest.py`, a 60-line prompt instead of 9,500). It has never run, because the spend cap is still on. The plan below proves it on real accounts in one week, cuts over in four, and then deletes most of the rule tower.

---

## 2. Review of tonight's changes (what Cursor shipped overnight)

All of tonight's work is merged to `main` (not yet deployed — deploys are manual). Seven distinct features, built by parallel agent "teams," all default-OFF behind new flags except the retro cleanup boot task:

| Feature | What it does | Verdict |
|---|---|---|
| **Retro cleanup** (`retro_cleanup.py`, `RETRO_CLEANUP_ON_BOOT`) | Recoverably hides the junk that shipped during the Aug 12 outage (curated title patterns + outage-window rows), for recent signups and all users' outage-window items. Dry-run by default, one-tap restore, never deletes. | **Good and necessary.** This is incident response. Run it. |
| **Brownout guard** (`FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED` + `call_failed` marker) | When the AI review call itself fails, stop counting that as "0 problems found = PASS." Falls back to a deterministic floor instead of shipping unreviewed. | **Good.** This closes the exact fail-open hole the outage exposed. |
| **AI outage guard** (`AI_OUTAGE_GUARD_ENABLED`) | Detects when AI calls are systematically failing and stops digests from shipping junk during a brownout. | **Good instinct** — "when blind, say so; never pass." |
| **Provenance floor** (`provenance_floor.py`, `PROVENANCE_FLOOR_ENABLED`) | A no-AI check: every row must "prove it belongs" (matches family vocabulary — kids, schools, programs) or be recoverably hidden. | **Defensible as an emergency floor**, but note what it is: another deterministic filter added to the tower, with the same false-positive risks as every previous one. |
| **Truth-list text** (`TRUTH_LIST_TEXT_ENABLED`) | The plain-text version and subject line of the digest now read from the *final rendered* item list instead of an earlier snapshot — so text and HTML stop disagreeing. | **Good bug fix.** Symptom of the deeper disease: content is mutated so many times on the way out that even the same email's two halves diverged. |
| **Duplicate collapse** (`DUPLICATE_COLLAPSE_ENABLED`) | Render-time collapse of same-task duplicate rows ("GET RID OF DUPLICATES"). | Treats the symptom at render time; the duplicates exist because extraction has no cross-email view. Yet another render-time content mutation. |
| **Program-setup fold** (`PROGRAM_SETUP_FOLD_ENABLED`) | Packages related setup steps into one card. | Fine cosmetically; same pattern. |
| **One-shot digest prototype** (`oneshot_digest.py` + `/admin/oneshot-preview`) | **The important one.** One Claude call over the raw 7-day window, ~60-line prompt, output rendered through the real production template, with a side-by-side comparator against what the pipeline stored. Admin-only, no customer surface. | **This is the experiment that decides the company's digest architecture. It is blocked on the spend cap and has never produced a single result.** |

Also merged just before tonight: the "clue attribution door" (kid pill only when a unique clue in the item supports it, otherwise blank) and its charter, `docs/HOLISTIC_DIGEST_QUALITY_PLAN_2026-08-13.md`.

**The tape, measured:** tonight touched 46 files, **+7,547 lines added / −122 removed** — and the "removed" lines are almost entirely re-indentation and a revert of another session's accidentally-committed work. **8 new flags added, 0 retired. 6 new Python modules, 5 new pipeline/render passes, 0 files deleted, 0 rules removed.** Roughly 62 lines added for every line removed. Two of the commits exist purely to repair damage from parallel Cursor sessions colliding in the same checkout.

**Specific defects the review found in tonight's work (worth fixing regardless of this proposal's fate):**

1. **One change ships LIVE, not behind a flag.** Commit `844e879` widens the family-noise filter and removes the "has a kid's name → immune" fence — and `FAMILY_NOISE_FILTER` defaults ON. Its hardcoded patterns include one that treats *any 20th–99th birthday* as adult content: a grandparent's 70th that the kids are invited to gets hidden (recoverably, but hidden) starting at next deploy. It also hardcodes specific bars, banks, and board games as "adult life." This is the least principled code of the night and the only live behavior change.
2. **Duplicate collapse's failure mode is invisible.** Unlike every other hide tonight, collapsed "twin" rows land nowhere — not rendered, not in the Hidden footer, not dismissable. A wrong merge leaves the parent no evidence and no recovery, and it will re-merge identically tomorrow.
3. **Two of tonight's render-time features can silently overrule the attribution door** they merged alongside (`_v2_fold_kid_union` doesn't know about door-blanks). Depending on which duplicate survives a collapse, either a deliberately-blanked row gets a guessed name back, or a correctly-named kid vanishes. No test covers the combination. Writer #32 and #33, delivered the same night as the charter that mapped writers 1–31.
4. **The truth-list follow-up (`d6645d5`) can reintroduce text-vs-HTML divergence** — the exact bug the feature exists to kill — because the text path doesn't consult the door-blank check the HTML pill does; and truth mode silently drops the "Still pending" reminders section from the plain-text part.
5. Smaller: the provenance floor silently no-ops for families whose school names are made of generic words; the retro-cleanup window boundary is a timezone-naive timestamp; one flag's registry doc names a hide-reason string the code doesn't write.

**The honest character of tonight's work:** discipline is genuinely high — default-OFF, recoverable hides, sunset notes, 2,600+ new test lines — and the incident-response pieces are good. But it is accretion, close to purely. The charter merged this same week says the disease out loud — *"a plan that adds two flags and retires none is how the count reached 209"* — and then tonight added eight more and retired zero. Every individual patch is defensible; the sum is a system nobody can reason about, in which tonight's own features already conflict with each other. Notably, four of tonight's features name the same sunset trigger in their own commit messages: *"retire once the one-shot digest architecture ships."* The codebase is telling us where this goes.

---

## 3. The diagnosis, precisely

Why can't this codebase produce the digest a smart AI would produce directly? Four structural reasons:

**a) Judgment is applied per-email, then destroyed.** The scanner classifies one email at a time; the parser extracts one email at a time against a ~9,500-line prompt that is mostly instructions about what to *skip*. Once an email becomes rows in `pending_events` / `action_items`, the context that would let anything reason about it is gone. Dedup, attribution, and "does this belong" all get re-litigated later by string-matching against titles — which is why "Charles — Swim Group" vs "Charles — Art Show" ever looked like the same item, and why comma-joined names, echoed titles, and stale dates each needed their own flag.

**b) 31 writers, no owner.** `docs/PIPELINE_PRECEDENCE.md` (written this week, as a *map of the problem*) lists 31 functions across a dozen files that can stick a kid's name on a row, blank it, hide the row, or change its date — at parse time, persist time, judge time, and render time. Six different "promoters" can overrule the model's attribution. The renderer itself rewrites content (dedup, folds, pill resolution, truncation "repair" that amputated real titles). When output is wrong, finding *which* writer did it is archaeology; fixing it safely means adding writer #32.

**c) The model is called 28,000+ times a month to answer tiny questions it was never allowed to answer well.** July's judgment layer alone: 28,474 calls, 199M input tokens — two-thirds of the AI bill — asking "should this one row be hidden?" one row at a time, with none of the surrounding inbox. We pay for intelligence and then feed it through a straw.

**d) Fail-open everywhere, so outages ship garbage.** Aug 12 proved it end to end: cap hit → classifier fails open → junk enters → AI review fails → counted as PASS → junk ships to brand-new customers. A system with 209 flags had no flag for "the AI is down, stop."

None of this is because anyone wrote bad code. Each layer was a reasonable response to a real bug. It's the *architecture* — deterministic code trying to own judgment — that manufactures the bugs faster than rules can catch them.

---

## 4. The solution: Digest 2.0

**Principle: the model makes the digest; code does memory, delivery, and safety.** Code never edits content it disagrees with — if the briefing is wrong, we fix the *briefing call*, not bolt a rewriter onto the output.

The daily run, per household:

```
1. GATHER      New emails since the last digest (both parents' inboxes),
               lightly cleaned (quoted tails, base64 noise stripped).
               Attachments (PDF/ics) extracted as today.

2. REMEMBER    A compact context block, assembled from the DB:
               - Kid roster: names, nicknames, grades, schools, parent-typed
                 camps/programs (the parent's own words, highest trust)
               - Yesterday's briefing (the items, as sent)
               - Standing memory: items the parent dismissed (never resurface),
                 corrections she made, senders she's told us about
               - Today's date, family timezone

3. BRIEF       ONE Claude call: "You are this family's chief of staff.
               Here is the family, here is what you told her yesterday,
               here is what she's dismissed, here are the new emails.
               Write today's briefing." Short rules (~60 lines, the
               prototype's prompt): never invent dates, never guess a kid
               (blank beats wrong), skip marketing/adult content, one entry
               per real-world event, carry forward what's still upcoming.

4. CHECK       One cheap second call, different framing: "Here is the
               briefing about to be sent and the source emails. Flag any
               line a parent would object to: wrong kid, invented date,
               junk, duplicate." Flags → drop to Hidden footer (recoverable),
               never silently. This ONE reviewer replaces the 137-guard
               tower, because it sees everything the guards can't.

5. PERSIST     Thin layer: each item gets a stable key. Dismissals, the
               Hidden footer, calendar-add, SMS moments, and the grader all
               read/write these rows — unchanged product surface.

6. RENDER      The template renders EXACTLY what the model wrote.
               No render-time content mutation. The renderer's job is fonts
               and buttons, not truth.

7. FAIL SAFE   AI unavailable → no digest goes out; a short honest note
               ("this morning's briefing is delayed") + founder alert.
               Junk never ships because nothing ships. (Tonight's brownout
               work already points here.)
```

**Why this produces the digest you're imagining:** because it *is* the thing you're imagining. Step 3 is literally "Claude reads the inbox and writes the briefing," with the two ingredients your Claude session doesn't have — the family roster and the memory of every previous day. Attribution gets better not because of 31 writers but because the model sees "Dear Pre-K Families" in today's email *and* knows Lucie is the Pre-K kid, in the same breath. Dedup gets better because the model sees all the emails about the picnic *at once*, plus yesterday's briefing, so "one entry per real-world event" is a sentence, not a module. Junk never enters because "ignore marketing" is a judgment the model makes with full context, not a regex race.

**What the rules experience taught us still lives on — as prompt lines and evals, not Python.** "Never guess a kid" (the clue door's soul), "never invent dates," "payments for enrolled programs are keeps" — every hard-won lesson from four months of incidents becomes a line in a 60-line prompt and a case in the golden test set. That knowledge isn't discarded; it's finally in a form the system can actually apply.

### Cost (this is affordable)

The prototype's full-week call is ~75–100k input tokens ≈ $0.30–0.50 on Sonnet. But the daily run is **incremental** — only *new* emails since yesterday (typically 20–60), plus the compact context block:

- Briefing call: ~15–30k in / ~3k out ≈ **$0.06–0.12/day**
- Check call: smaller ≈ **$0.02–0.04/day**
- ≈ **$3–5 per household per month**, against a $20–24/month price — and it *replaces* the judgment layer's 199M tokens/month, so total AI spend likely goes **down**, not up.
- The 30-day signup scan needs chunk-and-merge (4 window calls + 1 merge ≈ $1.50 once per signup). Known, bounded.

### What gets deleted (the point of the exercise)

Once cutover is proven per-account: `smart_scanner` tiers, the 9,500-line parser prompt and its six promoters, the judgment layer and its cache, `event_consolidation`, the grade/civic/membership/family-noise/LUP filter stack as *digest-path* logic, and the ~400 render-time mutation functions in `digest_sender`. Target: **the digest path fits in ~5,000 lines a new engineer can read in an afternoon.** Of 209 flags, the vast majority exist to modulate code that no longer runs — they retire with it.

### What stays (this is most of the company, and it's good)

Gmail client + attachment extraction, token manager, scheduler, household model, billing/Stripe, CRM/lifecycle emails, Resend sending, the dashboard, dismissal + Hidden-footer UX, SMS channel, and — critically — the **resend grader + weekly number**: the delivered-mail scoreboard is exactly the instrument that referees this migration. The GO_FORWARD plan's other two jobs (Postgres, CRM money-protection) are untouched and still right.

---

## 5. The migration plan — measured, reversible, four weeks

No leap of faith. The old pipeline keeps sending until the new one beats it on the scoreboard, account by account.

**Week 0 (immediately — this week):**
1. **Raise the API spend cap.** Everything is behind this: the product's own calls, the retro cleanup rescan, and the one-shot experiment. *(Your action — nothing else on this page can start without it.)*
2. Before deploying tonight's work, **gate the one live change** (`844e879`'s family-noise widening) behind a default-off flag and narrow its birthday regex — as merged it will start hiding legitimate family events at next deploy.
3. Deploy; run **retro cleanup** (dry-run, review, execute) so current customers stop seeing outage junk.
4. Flip the outage-honesty floors (brownout + outage guard) so a future cap/outage can never ship junk again. Leave `DUPLICATE_COLLAPSE_ENABLED` off until collapsed twins land in the Hidden footer like everything else.
5. **Hard freeze on new rules in the old pipeline.** Incident response only. The moratorium has been violated ~30 times; this time it's structural — all quality energy goes to Digest 2.0, so there's nothing else to spend it on.

**Week 1 — prove it in shadow:**
6. Run the one-shot daily on the consented accounts (you, Meg, Frances) alongside the real pipeline. Nobody's real digest changes.
7. Grade both with the resend grader; you blind-read both renders. The prototype doc already defines the win: **capture parity** (nothing real missed), **zero junk**, and **you prefer it blind**. If the one-shot loses, we learn it for ~$10 of API calls in week one, keep the incident fixes, and this proposal dies cheaply — that's the honest deal.

**Week 2 — wire memory:**
8. Add the persistence layer (stable keys, dismissal memory + yesterday's briefing into the prompt). Fix graded misses by editing the *prompt and goldens* — never by adding a Python guard. Shadow continues.

**Week 3 — first real sends:**
9. Cut over your account, then the friendlies, to Digest 2.0 for the real morning send. Old pipeline still runs in shadow as the comparator. Per-account flag; per-account instant rollback.

**Week 4+ — fleet, then demolition:**
10. Cut over the fleet in cohorts as the weekly number holds. Then delete the tower (the list above), each deletion PR gated on the number staying flat.

---

## 6. Why this warrants people paying for DailyNest

"Anyone can ask Claude to read their inbox" is exactly why the *rules tower* was never the moat — Claude already out-judges it, which is the painful thing this week proved. What a raw Claude session does **not** have, and what DailyNest keeps as its actual product:

- **Memory.** It knows Lucie moved up a grade, that you dismissed the chess club spam three weeks ago, that the Kaplans' nanny gets the digest too. Day 40 is better than day 1.
- **Continuity.** Yesterday's briefing feeds today's. Nothing real falls through between sessions, and nothing dismissed comes back.
- **Zero effort.** It arrives at 7 AM without being asked, to both parents, every day.
- **Trust surfaces.** Nothing is silently deleted — Hidden footer, one tap back. Wrong beats never being able to check.
- **A daily quality gate.** A second AI reviews every briefing before it ships, and a weekly delivered-mail grade watches the fleet. A chat session has no QA.

That's a subscription. The extraction rules never were.

---

## 7. Decisions I need from you

1. **Raise the Anthropic spend cap** (blocking everything, including current customers' digests-quality recovery).
2. **Approve Week 0** — deploy + retro-cleanup execute + the two honesty floors.
3. **Bless the shadow week** on the three consented accounts (~$10–15 of API for the week; uses the consent boundary that already exists).
4. **Accept the hard freeze** on new old-pipeline rules — this proposal only works if the tower stops growing while we replace it.
5. **The cutover to your own inbox in Week 3 is your call** after you've blind-read a week of side-by-sides.

## 8. Risks, stated honestly

- **The one-shot has never produced a result.** Its promise is an argument until Week 1 grades it. The gate is real: if capture parity fails, we stop.
- **Long-window edge cases** (120+ email weeks, 30-day scans) need chunk-and-merge; that's engineering, not research, but it's untested.
- **Model dependence deepens.** An API outage becomes "no digest today" instead of "wrong digest today." That trade is correct (Aug 12 proved the alternative), and the fail-safe makes it honest.
- **Cost estimates are pre-measurement.** Week 1 produces real numbers; the ceiling ($0.50/day worst case, full-window) is still inside the margin.
- **The organizational risk is the real one:** the last four plans were also confident. What's different here is the shape — this plan *deletes* on a schedule, is refereed by delivered-mail grades, and swaps judgment from the part of the system that has failed for four months (rules) to the part that demonstrably works (the model you keep comparing us to).

---

*Repo references: `oneshot_digest.py` (prototype), `docs/ONESHOT_DIGEST_EXPERIMENT.md` (win conditions), `docs/PIPELINE_PRECEDENCE.md` (the 31 writers), `docs/GO_FORWARD_2026-08.md` (company queue — unchanged by this proposal except its quality track), `docs/HOLISTIC_DIGEST_QUALITY_PLAN_2026-08-13.md` (the charter this supersedes for digest quality direction, pending your acceptance).*
