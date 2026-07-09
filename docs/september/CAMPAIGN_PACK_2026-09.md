# DailyNest — September Recruitment & Ad Pack (v1)

**Status: DRAFTS FOR ALIX'S EDIT. Nothing here is scheduled or sent. Every piece below is a starting point, not a final.**

Context: ~50 customers (37 paying), 79% trial-to-paid, 96% weekly openers, no referral engine yet, zero July signups. This pack covers the September push: a back-to-school landing page, a referral loop to existing customers, ten customer calls, and a small paid test. It is built around the one week of the year our audience feels the pain hardest — the first two weeks of school.

---

## TIMELINE — dated backward from Sept 3 (first day of school)

Owner is either **Alix** (founder judgment, sends, spend approval, the calls) or **Agents** (drafting, building, data pulls, QA). The quality gate below is a hard dependency: no paid spend and no lapsed-user re-engagement goes out until it passes.

**QUALITY GATE (blocks all outbound):** camp-confidence audit green + editor shadow week clean = quality gate passed. Until both are true, we do not spend a dollar on ads or email a single lapsed user. A recruitment push that lands people on a digest that misattributes their kid or drops a form is worse than no push. This gate is the founder's call to flip.

| Date | Item | Owner | Depends on |
|---|---|---|---|
| **Aug 11** | Kick off camp-confidence audit + start editor shadow week | Agents | — |
| **Aug 13** | Draft `/back-to-school` landing variant, in review | Agents | — |
| **Aug 15** | Back-to-school landing page live | Alix approves, Agents build | Landing draft done |
| **Aug 15** | Referral flow spec'd + built behind a flag (link + code + redeem) | Agents | — |
| **Aug 18** | Quality gate checkpoint — is audit trending green? | Alix | Aug 11 work |
| **Aug 20** | Referral email drafted + QA'd, held for gate | Agents | Referral flow built |
| **Aug 22** | Text the 10 customers to book calls | Alix | — |
| **Aug 25** | **QUALITY GATE must be green.** If not, slip the paid + lapsed items, keep the calls | Alix | Audit + shadow week |
| **Aug 25** | Referral email sends to the 37 paying customers | Alix | Gate green |
| **Aug 25** | Meta test goes live ($/day per the ad brief) | Alix approves spend | Gate green + landing live |
| **Aug 25–Sep 2** | Run the 10 customer calls (2–3 per day) | Alix | Calls booked |
| **Aug 26–28** | Re-engage the 10 lapsed users (personal note, not a blast) | Alix | Gate green |
| **Sep 1** | Price test goes live on NEW signups only ($288–360); existing grandfathered | Alix approves, Agents build | Gate green |
| **Sep 3** | **First day of school.** Everything is already running | — | — |
| **Sep 10** | Read the Meta test, cut losers, decide on scaling | Alix + Agents | 2 weeks of data |
| **Sep 12** | Synthesize the 10 calls into the real promise + next-quarter positioning | Agents draft, Alix decides | Calls done |

---

# 1. THE REFERRAL EMAIL

**DRAFT FOR ALIX'S EDIT.** Sends to the 37 paying customers on Aug 25 (gate permitting). This should feel like a note you'd actually type to a friend, not a campaign. Sent from Alix's real address, plain-text feel, no big header art if possible.

**Subject:** A month on me, for you and a friend

**Body:**

Hi [First name],

Quick one. DailyNest works best when it spreads the way it started — one mom telling another.

So here's the offer, just for you: invite a mom friend who's drowning in school email, and you both get a free month. She gets a real trial with a month already covered. You get a month off your next bill. No cap on how many friends, no code to remember — your link does it.

[Give a friend a free month]

Most of you found this because someone you trust said "this actually helps." That's the whole thing. If there's a parent at your kid's school who'd get it, send it their way.

Thank you for being here since the early days.

Alix

*You're getting this because you're a DailyNest subscriber. It's not automated — reply and it comes straight to me.*

---

### Word count check
Body (greeting through signoff, excluding subject and footer): ~115 words. Under the 120 cap.

### Mechanics note for engineering (the minimal flow)

The `referrals` table already exists (`referrals(id, referrer_user_id, referred_user_id, created_at, status)`) with `create_referral()` and `get_user_referral_count()` in `database.py`. What's missing is everything between the link and that row. Minimal flow to build behind a flag:

1. **Referral code per user.** Add a stable per-user code. Cheapest option: derive it deterministically (e.g. a short hash of `user_id`) so no schema change and no backfill — a `referral_code_for(user_id)` helper plus a reverse lookup. If you'd rather store it, add a nullable `users.referral_code` column, generate lazily on first use. Deterministic is the smaller change; recommend that.

2. **The link.** `https://dailynest.io/r/<code>`. Route resolves code → referrer `user_id`, drops a `dn_ref` cookie (30-day expiry, `domain=.dailynest.io` so it survives the `join.` subdomain hop — see the OAuth re-consent cookie note in `memory/oauth_reconsent_findings.md` for the same host-only gotcha), then redirects to the back-to-school landing (or `/` if that page isn't live yet). Landing can optionally read the cookie to show "[First name] sent you" once we have the referrer's first name.

3. **Attribution on signup.** In the OAuth callback / new-user creation path, if a `dn_ref` cookie is present and resolves to a valid referrer who isn't the new user, call `create_referral(referrer_id, new_user_id)` with `status='pending'`. Guard against self-referral and against a user already having a referrer row.

4. **Reward on conversion.** When the referred user's trial converts to paid (the Stripe webhook path in `billing.py` that flips a subscription active), flip the referral row to `status='converted'` and grant both sides one free month. "One free month" = apply a Stripe coupon / credit to each customer, or push their next billing date out 30 days via the subscription. Recommend a one-month 100%-off Stripe coupon applied to each side's subscription — it's the least custom billing logic. Both grants must be idempotent (webhook retries) — key off the referral row's status transition so a retried webhook can't double-credit.

5. **The email link itself.** Each recipient's `[Give a friend a free month]` button is their own `https://dailynest.io/r/<their-code>`. Generated per-recipient at send time from their `user_id`.

**Out of scope for v1 (don't build yet):** the 5-referral cap, the "you've helped N parents" dashboard, the iMessage pre-fill from the growth doc, and the pretty referral landing. Ship the link → cookie → attribution → reward spine first; decorate later once we see a single conversion actually flow through.

---

# 2. THE CUSTOMER-CALL SCRIPT

**DRAFT FOR ALIX'S EDIT.** Ten calls, ~20 minutes each, Aug 25–Sep 2. Goal: hear the real promise in their words (what they'd miss if it vanished), learn their tolerance for our misses vs. their appetite for more features, get warm referrals, and understand what September actually does to their week. Talk less than them. The best answers come after a silence you resist filling.

### The ask-for-the-call text (send Aug 22)

> Hi [name] — it's Alix from DailyNest. I'm doing a few 20-min calls with the parents who've stuck with us, to make it better for the fall. Any chance you've got 20 minutes next week? I'd really value your take.

### The 8 questions, in order

1. **Warm-up / grounding.** Walk me through this morning. When did you read your digest, and what did you do right after? *(Gets them concrete and honest before the leading questions start.)*

2. **The real promise (subtraction test).** If DailyNest disappeared tomorrow, what's the first thing you'd be afraid of missing? *(This is the headline. Whatever they say first is the promise — write it down verbatim.)*

3. **The real promise, made specific.** Can you tell me about an actual thing it caught that you would have missed? What would've happened? *(Turns the abstract fear into a story we can quote.)*

4. **Quality tolerance.** When it's gotten something wrong — tagged the wrong kid, wrong date, missed something — how much did that bother you? Did it make you trust it less, or just fix it and move on? *(Tells us how much the misattribution problem actually costs us in retention terms.)*

5. **Features vs. quality.** If I could only do one this fall — make it more accurate at what it already does, or add something new — which do you want? What's the new thing, if you have one? *(Directly resolves the roadmap tension. Listen for whether "new" is real demand or politeness.)*

6. **September specifically.** What do the first two weeks of school do to your inbox and your week? What's the moment you dread? *(Feeds the landing page and ad copy. This is our whole seasonal thesis — pressure-test it against real mouths.)*

7. **Who else (the referral ask).** Who's the most overwhelmed parent you know — someone at your kid's school who'd get this immediately? *(Name, not category.)* Would you be comfortable if I set you up to send them a free month? *(The direct ask. If yes, follow up same day with their referral link.)*

8. **Open floor.** What's the one thing you'd change about DailyNest, if you could snap your fingers? *(Always ends on their agenda, not ours. Catches what the script missed.)*

---

# 3. THE SEPTEMBER LANDING VARIANT (`/back-to-school`)

**DRAFT FOR ALIX'S EDIT.** A hero variant for a `/back-to-school` route, in the same shell as `templates/landing.html`. Anchored on the first-two-weeks-of-school email avalanche: forms, supply lists, pickup changes, all at once, all from senders you've never had to track before.

### Headline (signature pattern: coral upright `<h1>` + blue italic `<em>`)

> The first week of school. <em>Already handled.</em>

Alternate for A/B if wanted:
> Forty school emails in September. <em>One calm briefing.</em>

### Subhead (`p.lede`, Nunito)

> Supply lists, forms, pickup changes, first-day logistics — every school and activity email hits at once in September. DailyNest reads all of it and sends you one briefing a day, sorted by kid, with the deadlines pulled out.

### Three proof points

Render as the existing three-up (either the `lp-how-grid` step pattern or a simple three-column proof row). Each is a specific September moment, not a generic benefit.

1. **The form pile.** Emergency cards, media releases, volunteer signups. We pull every due date out of the pile and put it on a list, sorted by which kid and what's due first.

2. **The pickup change no one warned you about.** Early dismissal, back-to-school-night, the Tuesday the bus route changes. Surfaced the morning it matters, not buried in a Thursday newsletter you skimmed.

3. **New year, new senders.** New teacher, new room parent, new activity lists. DailyNest learns who's worth watching from day one, so you're not hunting for the email you half-remember.

### CTA

Primary button (blue pill, Nunito 700, existing `.lp-cta-btn`):
> Start before the first bell

Microcopy under it (existing `.lp-trust` treatment):
> Read-only Gmail access. 14-day free trial. Set up in five minutes.

### Builder notes (so this ships without guessing)

- **Route + variant.** Add `hero_variant == 'back-to-school'` to `templates/landing.html`, matching how `mothers-day` and `picture-day` variants already branch. Wire a `/back-to-school` route in `web_server.py` that renders `landing.html` with that variant, mirroring the existing variant routes. Set `canonical_url`, `og_*`, and `twitter_*` blocks for the new path.
- **Typography.** Headline uses **Fraunces** 400 (the `.lp-hero h1` rule — coral `#E8726A` upright, `<em>` renders blue italic `#4A7AE5` via the existing `.lp-hero h1 em` rule). Subhead and proof body use **Nunito** 500. Do not introduce new font weights.
- **Tokens.** Reference CSS variables only — `--coral`, `--blue`, `--cream`, `--ink`, `--text-dim`, `--line`. No hardcoded hex. Page background stays `--cream` (`#FDF8F3`). Proof cards, if carded, use `--paper` bg + `--line` border + 12–16px radius per BRAND.md.
- **Reuse.** The phone mock, testimonials band, pricing card, and FAQ can all carry over unchanged. Only the hero copy and the three proof points are September-specific. If price testing (section 4 of the roadmap / part 4 below) is live, the pricing card on THIS page reflects the new-signup price — coordinate with whoever ships the price test so the number matches.
- **Voice pass.** No em-dashes in final copy (the drafts above use them as placeholders — swap for commas/periods before ship). No exclamation stacks. Contractions on. Calm-capable-friend tone.

---

# 4. THE AD TEST BRIEF (Meta, Aug 25 – Sep 10)

**DRAFT FOR ALIX'S EDIT.** A small, honest test — the point is to learn cost-per-trial and which message resonates, not to blitz. Three concepts, one metric each, minimal budget. All traffic lands on `/back-to-school`.

### Targeting

- **Geo:** the three suburban clusters we already serve — Westchester / lower Fairfield (NYC), Pasadena / west LA, Bethesda / NW DC. Tight radius, not whole metros.
- **Demo:** women 30–48, parents of school-age kids (5–12 where the platform allows).
- **Interests:** PTA, school volunteering, kids' activities (soccer, dance, scouts), parenting sites. Keep interest stacks broad enough that Meta's optimizer has room — this is a test, over-narrow targeting starves it.
- **Placement:** Feed + Stories, Instagram + Facebook. No Audience Network.
- **Timing:** the pre-first-day window is the whole point. The pain is live Aug 25 – Sep 3; keep spending through Sep 10 to catch the settling-in second wave.

### Concept A — The Avalanche (problem-first)

- **Hook:** "It's not one school email. It's forty, in the first week."
- **Primary text:** Supply lists, forms, pickup changes, the room parent you've never met — September dumps it all in your inbox at once. DailyNest reads every school and activity email and sends you one briefing a day, sorted by kid, with the deadlines pulled out. Start your free trial before the first bell.
- **Visual direction:** The before/after split from the growth doc. Left: a real-looking cluttered inbox, 40+ unread, school names visible. Right: a clean DailyNest digest, four items, kid names and due dates. Cream background, brand colors, phone frame optional.
- **The one metric:** cost per trial start.

### Concept B — The Thing You Almost Missed (fear-of-forgetting)

- **Hook:** "I almost missed picture day. Again."
- **Primary text:** The permission slip due tomorrow. The early dismissal no one flagged. The nut-free snack rule for the new class. In September it's a hundred small things, and they're all in your inbox somewhere. DailyNest surfaces each one the morning it matters. Read one email with your coffee and you're on top of it.
- **Visual direction:** Single phone, digest open, one item highlighted ("Sign field trip slip — due tomorrow — Ethan"). Warm, calm, a coffee mug half in frame. Lifestyle, not a UI screenshot ad.
- **The one metric:** click-through rate on the hook (are we naming a real fear? cheap signal on message resonance before we judge cost).

### Concept C — The Two-Parent Handoff (share-the-load)

- **Hook:** "'I thought you had it.' Not this school year."
- **Primary text:** Two parents, one briefing. DailyNest sends the same daily rundown to both of you, and you tap once to say who's covering pickup, the form, the party. No more crossed wires in September. Co-parents, sitters, and grandparents can get it too, in their own inbox.
- **Visual direction:** The "Who's got it?" assignment UI from the landing page, or a warm two-parent lifestyle shot with the digest overlaid. Blue/coral name dots as the visual hook.
- **The one metric:** cost per trial start (compare head-to-head with Concept A to see whether share-the-load or overwhelm-relief is the stronger acquisition angle).

### Budget recommendation

**$20/day per concept for the first 7 days = ~$420 total across the three, then reallocate.** Reasoning:

- This is a read, not a scaling play. We have zero paid history, so the first job is a clean cost-per-trial number per concept, not volume. $20/day/concept is enough to exit Meta's learning noise on a signup objective in tight geos over a week without spending into a message we haven't validated.
- Three concepts at $20 keeps total first-week spend under ~$420, which is a test any founder can walk away from without a sunk-cost argument.
- **On ~Sep 1, cut the weakest concept, move its budget to the leader,** and run the two survivors through Sep 10. If nothing clears roughly $8–10 per trial start (the growth doc's under-$8 target is the aspiration; treat $10 as the "keep testing" line), the answer is that paid isn't the September channel and referral + calls + PTA carry it — which is itself a valuable, cheap thing to have learned.
- Hold total September ad spend under ~$800 unless a concept clearly beats the cost target with room to scale. Small on purpose.

---

*End of pack. All four pieces are drafts. Nothing sends until the quality gate is green and Alix has edited the copy.*
