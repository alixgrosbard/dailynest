# DailyNest Paid Plan — Strategist Review & Upgrade (2026-07-21)

Reviewer note: paid-social operator lens. This replaces the current plan's section 0 gate per the founder's explicit "do not gate on quality, start small now" directive, keeps the mechanics that are genuinely good, and builds the three-landing-page test the current plan doesn't have.

## 1. Verdict

The current plan's diagnosis is right and its account forensics are excellent: conversion objective only, manual placements, Audience Network off, one page per click, three concepts not six ads. Keep all of that. Change two things: the binary accuracy gate becomes a start-small-scale-on-signal ladder that begins now, and the single-page "all traffic to /back-to-school" instruction becomes a real three-page test, because you have three live positioning surfaces and no data on which converts.

## 2. The revised buy (now through Sep 8)

CAPI matters here. The repo shipped server-side StartTrial/Subscribe events in July, so the "3 registrations tracked" blindness from Mother's Day is fixed for measurement. But server-side truth for reading results is not the same as conversion-optimization delivery. At $25/day you will never feed Meta the ~50 weekly conversions it needs to optimize on trials. So: optimize delivery to Landing Page View, and read trials from the deduped CAPI StartTrial event server-side. Measure on the real event, deliver on the event you can generate volume on.

| Phase | Trigger to enter | Daily | Weekly cap | Objective / optimize | Audience | Concept + LP |
|---|---|---|---|---|---|---|
| 0 — start small (now, late Jul) | none, runs now | $25/day | $175 | Conversions / optimize to LPV; CAPI StartTrial = measurement | Cold interest, women 30-48, one metro cluster (Westchester + lower Fairfield), tight radius, broad interest stack | Do-nothing wedge to `/` |
| 1 — read + widen | Phase 0 LPV->trial rate is readable (>=100 LPV on the page) AND CPLPV under ~$1.50 AND no wrong-date/wrong-kid incident AND weekly recall moving up vs prior week | $50/day | $420 | same | add Pasadena/west-LA cluster; build retargeting + lookalike (park it) | add mental-load concept to `/remember` as a congruent second pair |
| 2 — peak | Phase 1 shows any pair under ~$40/trial with trend holding AND recall still trending up | $75/day | $525 | switch optimize to StartTrial once ~15-20 trials have accrued in-account | winner cluster + retargeting ad set | winner pair + `/back-to-school` seasonal pair once it flips live (~Aug 15) |

Why $25 to start: below $20 Meta can't deliver enough to read anything; above $30 you are scaling cold traffic into a product with no cold-cohort data yet. $25/day at a real $30-40 CPM buys enough daily impressions to accumulate a directional page read inside about two weeks. Entry to every later tier is a signal, not a date. If a signal doesn't appear, you sit at the current tier and spend the cap, which is the whole point of a floor.

Total if all three phases fire cleanly into the peak: roughly $1,100-1,400, walk-away at any weekly checkpoint.

## 3. The landing-page test

Do not full-factorial. Three concepts by three pages is nine cells; at this budget that is nine piles of noise. The unit that actually converts is concept-page congruence, and you cannot separate concept from page at this spend anyway, so test them as matched pairs:

- Do-nothing wedge -> `/` (evergreen "kid inbox, handled, you do nothing").
- Mental-load / asymmetry -> `/remember` ("you don't have to be the family's memory").
- Seasonal avalanche -> `/back-to-school`, entering only when it flips live around Aug 15, timed into the Aug 25-Sep 8 peak.

Sequential, not simultaneous split. `/` runs alone in Phase 0 to set a baseline. `/remember` joins in Phase 1. `/back-to-school` joins for the peak. The deciding metric is LPV-to-trial rate per page, read server-side from `landing_path` plus the CAPI StartTrial event, not CPA per cell (CPA per cell will be too thin to trust). Honest sample-size truth: you need roughly 100+ landing-page views on a page before a rate difference means anything, and even then treat a sub-2x gap as a tie. Page wins are read over weeks, not days. If two pages tie, keep the one whose concept you want to scale into September.

## 4. What to cut

- **The whole section 0 gate.** "No paid dollar spends until DailyNest's weekly measured accuracy crosses the bar" and the 70% recall / 85% precision two-week condition. Founder overrides it; the start-small ladder plus the incident freeze replaces its protective function.
- **The Aug 18 start framing.** Every date in the current buy is keyed to the gate clearing. Untie it; Phase 0 runs now.
- **The invented target-CPA decision lines.** "The target is $25 per trial start, and the hard ceiling is $40," derived from an assumed 30% cold-convert rate on a channel with zero data. Keep $40 as a kill tripwire only. There is no honest target-CPA until the account produces one; optimizing toward a made-up number at $25/day is theater.
- **"All paid traffic lands on /back-to-school."** Directly blocks the three-page test. Traffic lands on the page that matches its concept.
- **The 37-seed lookalike as anything load-bearing.** The plan already hedges it; formalize it as build-and-park, no budget until the list clears ~100.

## 5. Guardrails (replacing the gate)

1. **Weekly spend caps by tier**, hard: $175 / $420 / $525. No tier scales past its cap without hitting the next entry signal.
2. **Wrong-date / wrong-kid freeze, kept verbatim:** "Freeze everything immediately if a wrong-date or wrong-kid digest reaches a paid signup." A recruitment push onto a broken digest is worse than no push. This is the real quality gate now, applied at the point of harm instead of as a pre-spend ceremony.
3. **Paid-cohort churn/refund tripwire.** Paid signups are identifiable by UTM. Watch two things on that cohort: 14-day trial-to-paid and any refund or cancel inside the first billing period. If the paid cohort's trial-to-paid runs materially below the house 79%, or refunds cluster, pause and diagnose before scaling. This catches a quality problem through behavior, which is what the recall number was a proxy for.
4. **UTM discipline, per the existing convention doc.** Never send a paid click to an untagged URL; `utm_content` for creative variants only; page identity rides `landing_path`, so tag `utm_campaign` by concept and let the page read itself. Untagged means invisible, which reads as a false loss.
5. **Recall-trending, not recall-threshold.** Quality doesn't gate the start, but a flat or falling weekly recall number blocks entry to the next scale tier. Trending up is the condition; a fixed ceiling is not.

## 6. One disagreement, then execution

The gate wasn't wrong to exist. A ~37% recall product pointed at cold traffic can quietly poison the referral network that is your actual growth engine, and that damage is invisible until it isn't. I'll execute the start-small directive anyway, because a $25/day floor with an incident freeze and a churn tripwire is itself a gate, just one that learns from real behavior instead of waiting on a metric.
