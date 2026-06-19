# DailyNest Paid Social Workflow

> The full loop from "we should make an ad" to "this campaign is over." Use this every time. The platform (Meta, TikTok, eventually Pinterest) doesn't matter — the structure does.

**Companion docs:** `ads-strategy.md` (Google Ads), `social-strategy.md` (organic), `growth-strategy.md` (positioning), `launch-strategy.md` (90-day plan), this doc (paid social specifically).

---

## The 6-stage loop, at a glance

1. **Concept** — where the idea comes from
2. **Draft** — turn the idea into a mockup
3. **Review** — friend-gut-check before any dollar is spent
4. **Launch** — Ads Manager (never Boost), correct objective, real audience
5. **Optimize** — what to watch, what to ignore, when to act
6. **Archive** — save the winners, document the losers, feed back into Stage 1

Each stage has a clear exit condition. Don't skip to launch because the deadline is tight — that's how the $300 test becomes the $1,200 lesson.

---

## Stage 1: Concept

**Where ideas come from** (in rough order of reliability):

| Source | Why it's strong | Example |
|---|---|---|
| **Customer language from referrals + cancellation surveys** | Words customers already use beat any phrase you invent | "I haven't opened a school email in 2 months" |
| **Dismiss patterns from LUP** (`learned_patterns.py`) | Reveals what customers DON'T want — flip the negative into a positive hook | If 60% of friendlies dismiss MEDICAL pills, lead with a digest that's school-only |
| **Seasonal triggers** | Free urgency — color war in summer, picture day in fall, spirit week in winter | "Summer, by email" eyebrow for May–August |
| **Founder lived experience** | Specific scenes beat generic claims every time | "I missed the field trip permission slip — buried in the 47th email that week" |
| **Friends' real-life flubs** | Free creative briefs, just listen | "Maya was the only kid in red on white day" (real flub → ad) |
| **Organic high-performers** | If a post worked unpaid, it'll work better paid (Spark Ads pattern) | Boost the carousel that already hit 50+ saves |

**Concept brief format** (write this in 4 lines before drafting anything):

```
AUDIENCE:  Suburban and urban mom, 32-45, NY/LA/DC, 2+ kids in school + activities, Gmail user
SCENE:     [Specific moment of failure or relief — name the kid, name the place, name the time]
FORMAT:    [Single static / Carousel / Reel / UGC video / iMessage screenshot]
CALL:      14 days free at dailynest.io
```

If you can't fill all four lines, the concept isn't ready.

**Concept exit condition:** Pick 1–3 concepts to draft. Don't draft more than 3 — choice paralysis kills momentum and dilutes friend review.

---

## Stage 2: Draft

**First mockup** — produce a real visual, not a description. Anything less and you can't gut-check it.

- **Static / carousel:** HTML mockup rendered to PNG (this conversation's method works) or Figma if polish is needed
- **Reel / UGC video:** phone shot, ~20–30 seconds, no editing on the first pass — just see if the concept holds
- **iMessage / Notes / native formats:** retired for DailyNest unless we deliberately revisit (see `feedback_paid_social_creative.md` in `memory/`)

**Copy lock** — write the caption + headline + sub before you spend time on visual polish. If the copy doesn't survive a re-read in the morning, the visual won't save it.

**Cringe checklist** (run it before showing anyone):

- [ ] Does it sound like a marketer wrote it? (If yes → rewrite in first-person mom voice)
- [ ] Does it imply something untrue? (e.g., "download" — DailyNest is web/email, not an app)
- [ ] Does it explain product features inside copy where features don't belong? (e.g., features in iMessage bubbles)
- [ ] Does it use the locked sign-off "Set it once."? (Yes = good. "You've got enough to do" stays in body copy only.)
- [ ] Does it follow brand voice from `static/brand/BRAND.md`?
- [ ] Does it use the right colors / typography? (Cream `#FDF8F3`, Fraunces headlines, Nunito body, two-tone wordmark)

**Draft exit condition:** All cringe checklist boxes checked. Mockup + caption locked.

---

## Stage 3: Review

**This stage saves more money than any other.** A bad ad that gets to launch costs $200 to discover. A bad ad caught in review costs zero.

**Three review layers, in order:**

1. **Founder sleep test.** Write the ad. Walk away for 12 hours. Look at it again with fresh eyes. If your first reaction is "ugh," that's the answer — the audience will react the same way.

2. **Friend review** — 3–5 target-audience moms (the same friends who flagged "cringe" on the iMessage versions). Send the mockup with no context. Ask one question:
   > "Would you actually screenshot this and send it to your group chat?"
   That's the share-worthy bar. "I like it" doesn't qualify — share-worthy does.

3. **Numbers sanity check.** Before launching, predict the CTR + CPA. If your gut says "this will hit $30 CPA," and the campaign hits $80, you've calibrated wrong — but you've also learned. Tracking predictions vs. reality is how you get sharper over time.

**Review exit conditions:**
- 3+ friends say "yes, share-worthy"
- Founder sleep test passed
- Prediction written down

If friends are mixed, kill it and re-draft. Don't launch a 50/50 ad — you're betting against your highest-signal audience.

---

## Stage 4: Launch

### The hard rules

**Never use the "Boost" button.** It defaults to the Engagement objective. Meta optimizes for likes and shares, not trial signups. CPA will be 2–3x what it should be. Use Ads Manager every time.

**Objective:** Conversions, optimized for the deepest event you can reliably track:
- Best: `oauth_complete` (real intent signal)
- Acceptable: `trial_signup` (page hit after OAuth + schedule)
- Avoid: `landing_page_view` (gets you cheap clickers who never finish onboarding)

**Audience tiers — start warm, work outward:**

| Tier | Audience | When to use |
|---|---|---|
| **Tier 1 — Lookalike of customers** | 1% lookalike from your existing customer email list (need 50+ emails minimum) | Always start here. Highest match quality. |
| **Tier 2 — Lookalike of trial signups** | 1–2% lookalike from people who started but didn't pay | Use once Tier 1 saturates (CPA creeps up after 3+ weeks) |
| **Tier 3 — Interest-based suburban moms** | Women 32–45, specific zip codes (Bethesda, Westchester, Pasadena, etc.), interests: PTA, school volunteer, parenting | Use to expand reach once Tier 1+2 have working creative |
| **Tier 4 — Retargeting** | Visited dailynest.io in last 30 days but didn't sign up | Different creative — "still thinking?" / proof-led, not awareness-led |

**Budget tiers — match spend to learning stage:**

| Stage | Daily | Duration | Total | What you're learning |
|---|---|---|---|---|
| **Validation** | $20 | 7 days | $140 | Does this creative convert *at all* in this audience? |
| **Optimization** | $40 | 14 days | $560 | Which of 2–3 variants wins, and at what CPA? |
| **Scale** | $100+ | Ongoing | — | Can we maintain CPA as budget grows? |

Don't jump tiers. $20/day for 7 days is enough data to kill a concept; jumping straight to $100/day on an unproven concept is how you burn $700 in a week.

**Tracking — confirm before launch:**

- [ ] Meta Pixel installed on dailynest.io (check Events Manager)
- [ ] Custom conversion: `trial_signup` firing on `/onboard/schedule` form submission
- [ ] (Bonus) Custom conversion: `oauth_complete` firing after Google OAuth callback
- [ ] UTM parameters on the destination URL: `utm_source=meta&utm_medium=paid&utm_campaign=[campaign-name]&utm_content=[creative-name]`

**Launch exit condition:** Campaign live, all tracking confirmed firing, prediction written down.

---

## Stage 5: Optimize

### The first 72 hours: don't touch anything

Meta's algorithm needs ~50 conversion events to leave the learning phase. If you pause / edit / boost / restart in the first 3 days, you reset the learning phase and waste the spend.

Watch metrics, don't act on them. Take notes.

### Days 4–7: First decision point

| Metric | Healthy | Concerning | Kill |
|---|---|---|---|
| CTR | > 1.5% | 0.8–1.5% | < 0.8% (creative is being scrolled past) |
| CPA | < $25 | $25–$50 | > $50 (after $200 spent, see kill triggers) |
| Frequency | < 2.0 | 2.0–3.5 | > 3.5 (audience is exhausted) |
| Landing page conv. | > 8% | 4–8% | < 4% (landing page is broken, not the ad) |

### Days 8–14: Second decision point

If you launched with 2–3 creative variants, compare them now. Shift 70% of budget to the winner. Pause the rest.

If a single variant is winning, expand the audience tier (Tier 1 → also Tier 2).

### Decision rules

**SCALE** (need 2 of 3, sustained for 3+ consecutive days):
- CPA < $20
- Trial-to-paid > 25% from this campaign's cohort
- Audience is still expanding (frequency < 2.5, reach growing)

When you scale, double the budget. Don't 10x — Meta's algorithm gets confused by sudden budget changes and resets learning.

**HOLD** (CPA $20–$40):
- Keep running, optimize creative refresh cycle (new variant every 14 days)
- Test landing page variations in parallel

**KILL** (any one of these):
- CPA > $50 after $200 spent
- < 5 trial signups after $300 spent
- Trial-to-paid < 15% after 20+ trials from the campaign
- Frequency > 4.0 (audience burned out, creative needs refresh OR audience needs expansion)
- Friend gut-check changes ("ugh, this ad keeps showing up everywhere and I hate it now")

### Creative refresh cadence

Even winning ads die. Meta burns creative fast — performance typically drops 30–50% by day 21 as the audience sees it repeatedly.

- **Day 14:** start drafting the next variant
- **Day 21:** introduce the new variant alongside the original at 30/70 split
- **Day 28:** evaluate which is stronger, retire the loser

---

## Stage 6: Archive

The most-skipped stage. Don't.

**For every campaign, at end of life, document:**

1. **Final numbers** — total spend, signups, CPA, trial-to-paid, blended CAC
2. **What worked** — specific copy lines, scene, format, audience tier
3. **What didn't** — what you'd cut, what you'd test next time
4. **Save the assets** — winning creative PNG + caption + UTM tag → "Winners" folder
5. **Decommission the campaign in Ads Manager** — archive it, don't just pause (paused campaigns clutter the dashboard and eventually get re-launched accidentally)

**Suggested archive location:** Notion page or `/Users/alixanfang/Documents/GitHub/dailynest/paid-social-archive/` folder, organized by quarter.

The archive becomes the input for Stage 1 of the next concept. "We tested this exact angle in Q3, it hit $32 CPA — let's not do that again" is the most valuable thing in your file system after 6 months.

---

## The numbers that matter, at a glance

| Metric | Validation | Optimization | Scale | Red flag |
|---|---|---|---|---|
| Daily budget | $20 | $40 | $100+ | — |
| Total spend before decision | $140 | $560 | ongoing | — |
| Target CPA | < $25 | < $20 | < $15 | > $50 |
| Target CTR | > 1.5% | > 2% | > 2.5% | < 0.8% |
| Landing page conv. | > 8% | > 12% | > 15% | < 4% |
| Trial-to-paid | > 25% | > 25% | > 25% | < 15% |
| Frequency | < 2 | < 3 | < 3 | > 4 |
| Blended CAC ceiling | $50 across all tiers (above this = unit econ broken at $240/yr LTV) |

---

## The most important rule

When friends' feedback, your strategic instinct, and the numbers agree — you're right. When they disagree — trust the friends, then the numbers, then your instinct.

The iMessage iterations (May 2026) are a working example: friends flagged "cringe," instinct said "iterate once more," numbers weren't in yet. Friends were right. The pivot to the straight design ad happened because friends got veto power before any dollar shipped.

That's the workflow's only real job — make sure the people you trust have a chance to kill bad work before Meta does it for you at $50 a click.

---

## Companion checklist (print or pin)

**Before launch:**
- [ ] Concept brief filled out (audience / scene / format / call)
- [ ] Mockup rendered, copy locked
- [ ] Cringe checklist all green
- [ ] 3+ friends said "share-worthy"
- [ ] Founder sleep test passed
- [ ] Meta Pixel confirmed firing
- [ ] UTM parameters on destination URL
- [ ] CPA prediction written down

**Weekly during run:**
- [ ] Check Ads Manager Mondays (no other day)
- [ ] Note CPA, CTR, frequency
- [ ] Apply decision rules (scale / hold / kill)
- [ ] Draft next creative variant on day 14

**End of campaign:**
- [ ] Final numbers logged
- [ ] Assets saved to Winners folder
- [ ] Post-mortem note written
- [ ] Campaign archived in Ads Manager
