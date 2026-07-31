# Session handoff — conversion, pricing, and onboarding rebuild

**Written:** 2026-07-30, end of session. **Status of everything below:** shipped and deployed
unless marked otherwise. **Deploy note:** Render was slow to pick up several pushes tonight and
needed the manual "Deploy" button more than once — if a described change isn't visible on
dailynest.io, check `/health` for the commit SHA before assuming it's broken, and hit manual
deploy if it's stale.

Local branch: `overnight/judge-shipready`. This is a **shared checkout** — other sessions pushed
~90 commits to `main` during this same window on unrelated work (attribution rules, the judge
system, SMS relevance). This handoff covers only the commits this session authored, listed below
with hashes so they're easy to find in `git log`.

---

## 1. The goal, as the founder set it

The session opened by closing out yesterday's audit debt, then pivoted to a single standing
question: **the Instagram ads are getting clicks and almost no signups — why, and what do we do
about it.** Everything after that was in service of the funnel: measuring where it breaks,
fixing the homepage, fixing pricing, and finally rebuilding onboarding from scratch, because the
founder's working theory (confirmed by data) was that onboarding itself is the blocker.

The mission-level context inherited from the previous handoff still applies and was restated
early in this session: DailyNest's whole value is **accuracy** — the weekly extraction number
was ~30% recall going into this session — and the actual school year starts in Atlanta on
August 3. Nothing in this session moved that number directly; it was entirely funnel and
onboarding work. That tradeoff was made consciously and should be revisited soon.

---

## 2. Sequence of work, with what was found and what was done

### 2.1 Session open: cleared owed bookkeeping, found a live regression

Read `docs/CONVERGENCE_PLAN.md` and the prior handoff, confirmed deployed commit vs `origin/main`,
ran the full suite (6,955 passed at the time), queried the Notion Production Log for open items.

Wrote three owed Production Log entries from the prior session's unlogged work (the cadence fix,
the false-capability-claim removal, the homepage texting mock).

**Found and fixed: the same-event duplication class** ("Caroline's swim class shown 6–7 times
with different dates" — the founder's top complaint four nights running). Root cause, verified
by local repro: `event_consolidation.py`'s camp branch required same-date to merge (to protect
distinct theme days), so cross-date identical-title camp rows never folded, while non-camp rows
already did.

- **Fix:** `CAMP_SERIES_FOLD` (default OFF), commit **`f5cddf6`**. Same-camp rows with
  byte-identical kid-stripped titles, dated within a 10-day gap, fold to one survivor: soonest
  session as the display date, every other date visible in a "Runs daily through X / Also A, B"
  sub-line. Dismissing the card propagates to every folded session via the existing signed
  `&also=` cluster-dismiss mechanism.
- **This went through a full adversarial review cycle** (architect → red-team → principal) before
  shipping. Two real blockers were found and fixed in the same commit: (a) a past-dated group
  member could become the survivor's display date and get silently dropped by the renderer's
  fully-past skip — fixed by flooring series dates at a caller-supplied `today_iso`; (b)
  consecutive-day chains reached series semantics through the any-kid 1-day drift branch, so three
  "Family"-labeled "Early Dismissal" days would have wrongly folded — fixed by moving the
  same-kid gate to the **group** level via `_single_registered_kid`.
- **STILL DARK. Founder has not flipped it.** To turn on: set `CAMP_SERIES_FOLD=1` in Render
  (no redeploy needed, read at call time). **Known risk to watch for after flipping:** the flag
  also activates the old 1-day drift collapse (previously `CAMP_THEME_DAY_COLLAPSE`), which could
  fold two *distinct* whole-camp notices on adjacent days if they share a title. Validate on a
  real camp-heavy inbox (Anne Bruder's account was the anchor case) before trusting it fleet-wide.
- **Roadmap row exists** for this (P0, "Testing in Cowork").

**Also found and fixed, smaller:**
- Sign-in page falsely claimed we ask for **Google Calendar access** — we never have (SCOPES is
  `gmail.readonly` + profile only). Fixed in commit **`d4450b7`**, with a new test
  (`test_login_scope_honesty.py`) binding the copy to the actual `auth.SCOPES` list so it can't
  drift back.

### 2.2 The customer-journey audit and email-drip work

Reviewed a two-source audit (2 ChatGPT passes + a hub-session review) covering 27 claims across
the site. Founder triaged items 7–14 explicitly:

| # | Item | Founder call | Status |
|---|---|---|---|
| 7 | "Nothing slips/missed" completeness claims on marketing pages | Approved — remove | Done |
| 8 | "sorted by kid" / "organized by child" mechanic-language | Approved — remove ALL references | Done |
| 9 | Paused drip email still says "gets smarter every time you tap it" | Approved | Done |
| 10 | "We read N emails" receipt only shows on quiet days | Deferred | Not done |
| 11 | "Report a mistake" unreachable from the digest | No strong opinion | Confirmed already fixed (digest footer already says "reply and tell us") |
| 12 | Trial countdown display vs actual Stripe grant timing | Founder's call | Deferred to my judgment: fix is small but touches billing, held for a quieter week |
| 13 | Pricing card leads with $20/month vs $240/year | "I like this" — keep $20/month lead, drop repeated $240 | Done |
| 14 | "You do nothing" overstates the product | Leave, or find better differentiation | Recommended alternative given, not shipped |

**Commit `5262545`** did the bulk of items 7–9 and 13, plus imported two design-system phone
mockups (hero digest mock, texting mocks) from the founder's Figma-adjacent design project via
the `DesignSync` MCP tool. Also discovered and scrubbed the same completeness-claim language
(*"Nothing missed", "All caught up", "Nothing falling through the cracks"*, ~25 lines total) out
of `digest_sender.py`'s `CLOSERS_MORNING`/`CLOSERS_EVENING` — the v1 fallback closer lists that
ship to a real customer whenever `_generate_html_v2` raises. This was **not** on any marketing
page; it was found by extension while doing the marketing sweep.

**A self-inflicted bug and its fix, worth remembering:** the script that spliced in the new hero
mockup deleted the hero section's closing `</section>` tag through an off-by-one. Every section
below the hero rendered *inside* the hero's two-column grid, breaking desktop layout completely
(mobile was unaffected because the hero collapses to one column under 900px — which is also why
a same-day mobile walkthrough gave the page a clean bill of health). Founder caught it via
screenshot ("looks terrible on computer, great on mobile"). Fixed in commit **`e2099dc`**, and a
new structural guard (`tests/test_landing_structure.py`) now checks that paired HTML tags balance
across six customer templates — something the 7,000+ passing tests had never once checked.

**Lesson explicitly recorded in a commit message and worth repeating here:** three separate times
this session, a new guard test initially passed or failed by matching the **comment explaining a
change** rather than the actual code/copy. Every test file written after the first occurrence
strips Jinja/HTML/Python comments before asserting. *"A test that can be satisfied by its own
changelog is not a test."*

### 2.3 Homepage conversion review (the ads funnel)

Founder: "ads are getting clicks, not converting, solve for that ASAP." Ran two research agents:

- **Funnel data agent** pulled real numbers from the Meta Ads API. Key findings:
  - 108 real link clicks (Ads Manager's headline "197 clicks" includes 45% non-link engagement).
  - **92% arrival rate** (link click → landing page view) — this **rules out page speed** as the
    problem; a load issue would show 40–60% loss, which is exactly what a paused June campaign
    did show (45%).
  - **StartTrial fired twice in 28 days, both in the same hour** (9pm, 2026-07-27), alongside a
    cluster of other funnel events — a manual QA test, not real customers. The ad set optimizes
    toward this event via Meta's `OFFSITE_CONVERSIONS`, which cannot learn from a signal that has
    never genuinely fired.
  - Root cause found in our own code: **every Meta conversion event fired on `/billing/success`**
    — i.e., after Gmail, onboarding, AND payment. Zero events existed anywhere in between, so we
    had no way to see where visitors actually dropped.
  - Historical anchor: Mother's Day converted 3/145 (~2%). Applying that rate to the 99 landing
    page views in this campaign predicts ~2 signups; we got 0 — consistent with an already-low
    rate, not a new collapse.

- **Mobile walkthrough agent** rendered the homepage at real iPhone dimensions (worked around a
  browser-resize tool failure by re-rendering the fetched HTML in a sized `srcdoc` frame — this
  workaround is worth knowing about if the same tool limitation recurs) and found:
  - Page is 8,425px / ~10 phone screens. First CTA is above the fold (good). **Price is 7.4
    screens down.** "Credit card required" appears only at screen 8.0 and on the sign-in page,
    **never near the CTA she actually taps**.
  - The Google Calendar over-claim (same one fixed in `d4450b7`).
  - The real `/sample-digest` proof page is linked exactly once, from the footer, past every
    decision point.
  - Reassurance box on the sign-in page was styled pink/red (reads as a warning, not reassurance).

**Fix, commit `8b5a1a2`:** new hero headline ("Never miss another school deadline." — replacing
the coined-phrase "The kid inbox, handled. You do nothing."), a new low-risk secondary CTA ("See
a real DailyNest briefing" → `/sample-digest`), removed the "However it arrives" section, cut
texting from two mockups to one and moved it below pricing, cut Security from 6 trust points to 3
(moved Google-sign-in and delete-anytime into the FAQ), cut pricing from 7 bullets to 4.

**Follow-up per further founder feedback, commit `64f4d8c`:** removed the cadence (Annual/Monthly)
toggle from the homepage entirely ("I don't like the toggle" — now one stated price, monthly
choice deferred to the schedule step where it belongs), removed the FAQ section from the homepage
(full FAQ still linked from footer), and **rebuilt the `/sample-digest` page**, which turned out to
be a March-era mockup with the old layout (prose summary, "Upcoming Events" heading, only a
"+ Calendar" button) — rebuilt in the current Today/Tomorrow/Next-week format with kid pills and
all three real controls, sourced from the same design-system file used for the hero.

**Instrumented the funnel** (the actual fix for the "we can't see where people drop" finding):
new `Lead` event fires on Google OAuth callback completion, new `InitiateCheckout` fires at the
onboarding schedule step (last screen before Stripe), `StartTrial` unchanged. Both queue through
the existing `session['fb_events']` mechanism with de-dupe guards. **Founder action still
needed:** repoint the Meta ad set's optimization target from `StartTrial` to the new mid-funnel
event in Ads Manager — this is live ad spend and was explicitly left untouched.

### 2.4 Pricing: household tier retired

Founder agreed with the recommendation to stop upcharging for a second parent. Reasoning:
$5/month was small money, it taxed the exact thing (two people depending on one briefing) that
makes the product hardest to cancel, and competitor research the same night found second-parent
non-adoption is the recurring failure mode across the whole category — something we win
automatically by design.

- **Commit `5900228`:** `upgrade_to_household` no longer touches Stripe or changes the tier;
  `_resolve_price_id` folds `plan=household` onto the single price (with the cadence bug I caught
  in my own first draft — clearing `plan` alone would have silently billed a monthly chooser
  annually, same class as a prior incident); tier toggle removed from all templates including the
  rollback page; dead JS lookups removed (a test had been passing by matching leftover
  `getElementById` code after the buttons were already gone — same "matching the comment" failure
  mode as above, different flavor).
- **Commit `b3c85f8`:** removed the dry-run admin downgrade tool built to migrate existing
  household customers, after the founder clarified they're all on a free promo code and don't
  need moving. **Latent, low-priority, unresolved:** if any of those promo coupons have a
  duration other than "forever," that customer's subscription still points at the old $25/$28
  price underneath the coupon and would be billed the retired rate when it lapses. On the
  Roadmap as P2.

### 2.5 Trial length: 14 → 30 days, "$0 for the next month" leads every price

- **Commit `f97865b`:** `billing.trial_days_for_cohort` now returns a single `TRIAL_DAYS = 30`
  for every cohort (the two extended-cohort names are kept for analytics only, no longer changing
  the number). Swept and fixed 14-day references across landing, FAQ, for_parents, login,
  sample_digest, terms, blog_post, billing/setup_required, plus (found on a second pass) a blog
  post still selling the just-retired household plan, two email_service.py strings, and 13
  occurrences in web_server.py's waitlist/promo emails. Added a `"$0 for the next month"` banner
  at the **top** (not beside) of every pricing surface: homepage card, onboarding "Your plan"
  card, and the payment-setup page — placement matters because the price was otherwise the first
  number she saw.
- **Commit `7732d77`:** founder caught a real gap — the sweep only searched for "14 days," not
  "two weeks." Search found nothing customer-facing stated the trial in weeks, but the guard
  regex was widened anyway (with meta-tests proving it does NOT false-positive on "Pause for 2
  weeks" or "a thread from two weeks ago," which are unrelated features). Also corrected the
  premise of `docs/CRM_REDESIGN_2026-07.md`, which opened by rebuilding the paused drip sequence
  "around the only two weeks that decide anything" — now wrong, annotated in place.
- **STILL OWED, not done:** the paused drip sequence's day-offsets were all computed against a
  14-day trial. Drip 4 ("Your first two weeks," day 14) was written as the payoff moment on
  charge day and now lands halfway through a 30-day trial. The CRM redesign's trial-ending notice
  (T5) was specced for "2 days before the charge" = day 12; it's now day 28. **Founder decision
  needed** on new offsets before the paused sequence (`CRM_EMAILS_PAUSED`) is ever turned back on.
  Roadmap row exists (P1).

### 2.6 Four founder-flagged fixes from the prior day's audit

Founder asked overnight for four specific things, all shipped in **commit `c944b6e`**:

1. **Dashboard texting was ungated** — every customer read "we text you the night before" while
   sending was pilot-gated. Fixed by gating on `show_sms_section` (same condition the account
   page already used).
2. **"Send a test digest" promised a page update it couldn't deliver** — the polling UI lived only
   in the retired `dashboard_v3.html`. Flash message changed to promise inbox arrival instead.
3. **A customer trying to cancel met "Delete my account" first** — added a "Cancel my
   subscription" card above the danger zone, hidden for partners.
4. **VERIFIED (not just fixed) the household settings bug** flagged as unproven the prior day:
   `run_digest_for_household`'s own docstring confirms it uses `primary_user_id` for
   preferences/learned-patterns, while three settings routes (`settings_priorities`,
   `settings_senders`, `settings_learning`) read/wrote `session['user_id']` — so a **partner's
   settings edits were silently discarded** in exactly the paired households we sell. Fixed by
   routing all three through the existing `_resolve_state_owner_uid` helper.

**Then, in `54f7759`,** two more founder requests: renamed "Delete my account" → "Cancel account"
and confirmed it's the last block on the page; and **fully reversed** the texting gate — founder
pointed out onboarding offers texting to every new signup with **no condition at all**, so the
asymmetry ran the other way. Both dashboard and onboarding now share one new helper,
`_sms_channel_live()`, gated only on whether `SMS_ENABLED` is actually on — not on a pilot cohort
(which had returned `True` for everyone since the July 18 open beta anyway).

### 2.7 Onboarding redesign

Founder shared Ollie AI screenshots (4-screen flow, one real question, hands off to iMessage) and
asked for a friction-reduced redesign, page by page. A full recommendation artifact was written
(https://claude.ai/code/artifact/b93a0532-32b6-4889-a420-9d80b279d490), counting the current flow
honestly: 6 screens, 9 form fields, 3 required kid fields, 1 credit card, before any value is
shown.

**Founder overruled and redirected two of the three core recommendations, correctly:**

1. **Agreed:** remove the `/scan-preview` step (a demo scan that could poll up to 225 seconds
   before setup even began) — called it "critical." **Shipped in `8dfa632`**: new signups now go
   straight from Google auth to the kids step. Verified before cutting that the real 30-day
   backfill never depended on this preview page running.
2. **Overruled my "guess the school, don't ask" idea, with evidence.** Founder: "We tried
   guessing before on names when we didn't require anything and it was a disaster." My own
   stress-test agreed independently: it's summer, the initial scan only reaches back 30 days, and
   a July inbox is mostly camp mail — the school-inference machinery (`discovered_kids.
   inferred_school`) is fed by digest runs that happen *after* onboarding, so at signup time there
   is nothing to guess from yet. **Name, nicknames, school, and grade remain required fields.**
   The kids form now opens with the founder's own framing (nearly verbatim): *"This is all the
   setup we ever need from you. After this, you never type an event, a deadline, or a permission
   slip again."*
3. **Founder pushed back on cutting the co-parent step outright — kept it, moved it.** Instead of
   a mid-onboarding screen (previously the moment of *least* commitment, and already skippable so
   already optional), it's now a one-time card on the dashboard's first visit **after Stripe
   payment** — the moment of *maximum* commitment. Gated on the `first_digest=1` arrival param
   plus a solo household; no stored state, so it can never reappear.

Resulting flow: **Google → kids (required fields, with the framing line) → schedule → Stripe →
dashboard (co-parent card) → first digest.** Two screens shorter than the session's starting
point.

### 2.8 Card-free trial (biggest lever, built dark)

Founder: "Ok we can try not requiring a credit card." **Commit `e2c3411`.** Built entirely behind
`CARD_FREE_TRIAL_ENABLED` (default OFF) because it changes revenue mechanics and deserves a
deliberate flip, not a silent deploy.

- **Flag ON:** onboarding ends at the schedule step — no Stripe screen at all. First digest fires
  immediately via the same path `/billing/success` uses. The 30-day trial runs on the existing
  `users.trial_ends_at` stamp. Dashboard shows a calm days-left banner
  (`_trial_no_card_state` helper — returns `None` for card-on-file, grandfathered, no-trial-stamp,
  or already-expired accounts) linking the existing `/billing/setup-required` checkout.
- **Critical dependency, explicitly checked:** what actually *stops* a no-card trial from running
  forever is a separate **entitlement gate** another session shipped dark the prior day
  (`ENTITLEMENT_ENFORCEMENT_ENABLED`). Verified its SQL predicate correctly treats an in-trial
  no-subscription user as entitled (`trial_ends_at IS NOT NULL AND trial_ends_at > now`), so it
  won't cut anyone off early — but it stops sends once the trial genuinely lapses with no card.
  **The onboarding route checks for the unsafe combination** (door open, stick off) and logs a
  loud per-signup warning rather than either blocking the signup or leaking silently.
- **TO FLIP, IN THIS ORDER:** (1) `ENTITLEMENT_ENFORCEMENT_ENABLED=1`, (2)
  `CARD_FREE_TRIAL_ENABLED=1`. Flipping only #2 means every no-card signup gets free digests
  forever.
- **Still owed before/shortly after flipping:** a day-25 "your trial is ending" email does not
  exist. The paused CRM redesign's T5 spec is the closest starting point, but see 2.5 above — its
  own day-offset needs correcting for the 30-day trial first. On the Roadmap, P0.

### 2.9 Copy micro-round: the security heading

Founder caught the Security section's heading — *"You're letting DailyNest into your family's
inbox. Here's how we protect it."* — as too close to Ollie AI's own security copy.

- First reword (**`9c74a6a`**): *"Your inbox stays yours. We can only read it."* Founder said it
  didn't land, asked for simpler.
- Final (**`980cca5`**): **"Security to protect your inbox."** — a flat single statement, no
  split coral/blue clause, whose only job is to introduce the three trust points below it.

---

## 3. Everything currently dark, waiting on a Render flip

| Flag | Default | What it does | Founder action needed |
|---|---|---|---|
| `CAMP_SERIES_FOLD` | OFF | Folds the recurring-camp-activity duplication (§2.1) | Set `=1`, then validate on Anne Bruder's real inbox for the Family/Unknown chain risk |
| `REAUTH_RESCUE_ENABLED` | OFF | Sends the already-built reconnect email when Google access dies (from a prior session, restated as still open) | Set `=1` |
| `ENTITLEMENT_ENFORCEMENT_ENABLED` | OFF | The stick for the card-free trial | Set `=1` **first** |
| `CARD_FREE_TRIAL_ENABLED` | OFF | The door: onboarding skips Stripe entirely | Set `=1` **second**, only after the above |

Also: **repoint the Meta ad set's optimization event** from `StartTrial` to the new
`InitiateCheckout` (or `Lead`) event in Ads Manager — a manual Meta dashboard action, not a
Render flag, left untouched as live ad spend.

---

## 4. Open questions / decisions only the founder can make

1. **New drip-email day-offsets** for the 30-day trial (drip 4's "two weeks" framing, T5's
   trial-ending timing) — needed before `CRM_EMAILS_PAUSED` is ever turned back on. Note the
   existing resume caveat: a paused drip is skipped *without* being marked sent, so flipping the
   pause flag back on fires the entire overdue backlog at once — clear or reschedule it first.
2. **Item 14 from the audit** — is "You do nothing" the right differentiator, or should the
   homepage pivot toward "nothing to open" (the argument being: competitors increasingly also read
   school email, but none of them sell the digest itself as the product — Cozi's daily email is
   an undifferentiated calendar dump, everyone else routes into a calendar you still have to
   open). Recommended, not shipped.
3. **Trial-display-vs-Stripe-grant drift (item 12)** — small, real, touches billing. Deferred.
4. **The promo-coupon duration check** (§2.4) — low priority, needs a look in Stripe directly.
5. **Ad-specific landing pages** — founder explicitly said "leave for later." Not started.

---

## 5. Verified state as of this writing

- `git rev-parse origin/main` = `36d9eac` (one commit ahead of this session's last push,
  authored by a concurrent session on unrelated work).
- This session's last commit, `980cca5`, is an ancestor of `origin/main` — successfully pushed.
- `curl https://dailynest.io/health` returned commit `9c74a6a` at last check (one commit behind
  `980cca5` — the simplified heading may need a manual Render deploy click to go live; verify
  `/health` again before reporting the heading as live).
- Full test suite: **8,084 passed**, 0 failed, at the last full run this session.
- No destructive git operations were used this session (per house rule: no `stash`/`reset`/
  tree-wide `checkout --` in this shared checkout).

---

## 6. Recurring lessons this session actually learned the hard way

- **A test that matches its own explanatory comment is not a test.** Happened three times before
  the pattern was named and defended against with a comment-stripping helper.
- **The default in code is not the value in Render.** Restated explicitly again this session
  after a repeat violation from the prior day (`ONBOARD_REQUIRED_FIELDS`); this session avoided
  it by explicitly declining to state `SMS_ENABLED`'s or the pilot allowlist's live value.
- **Verify the deployed commit, not the pushed commit.** Render lagged behind pushed commits
  multiple times tonight; the discipline of polling `/health` before claiming something is "live"
  caught this every time.
- **When a subagent finds something "unverified," verify it yourself before either fixing or
  dismissing it.** The household-settings-partial-write bug was flagged as unproven by one agent
  one day and independently confirmed real (via the digest-run docstring + grep) the next.
