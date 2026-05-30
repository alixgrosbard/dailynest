# DailyNest — What to build next (2026-05-29)

*Grounded in: the full Production Log, the last 100 commits, 8 real customer digests sent today, and seven days of live engagement data from /admin. Read time ~10 min.*

---

## Section 1 — What I found

Two numbers reframe everything. **78% of digests get opened, but only 19 unique people clicked anything all week** — and the single most-used button is "See email" (74% of the people who click anything), which just sends them to the real Gmail message. Meanwhile **61% of your customers have never logged into the dashboard since the day they signed up** (only 4 in the last seven days). Put plainly: parents *open and read* the email religiously, then leave. They don't act inside it, and they never visit the website. The "+ Calendar" button — the one you'd assume is core to "don't let me miss it" — is the *least*-used thing in the product (2 people, all week). The revealed job-to-be-done isn't "be my calendar / coordination hub." It's **"tell me which of my kid emails I actually need to open."** It's an inbox-triage lens, consumed at a glance.

That's the thing nobody's solved, and it's hiding in plain sight: **almost everything the last month shipped — On Deck, co-parent assignment, calendar-add, the kid timeline — lives behind clicks the data says parents don't make.** The clearest example is the saddest: every digest already says *"Memory kept — we added 8 moments to Bodie's timeline today. View timeline →"* You are **automatically building a record of each kid's life** — the one thing parents would genuinely treasure — and then locking it behind a dashboard 61% of them never open. Two real digests today (Samantha's, Marisa's) were also polluted with the *parent's own* life (a 10pm DJ set, concerts, a psychopharm class, riding lessons), Meg's digest was so long (33 items) it **got clipped by Gmail** and the bottom items never rendered, and a week-old RSVP for two of Alix's kids silently stopped showing up even though it was still open. So: the read is loved but imperfect, and the roadmap has been building for a customer who doesn't exist. The bets below all push the same direction — **make the read better, and give parents an emotional reason to keep paying — without adding one more thing to click.**

---

## Section 2 — Features, ranked by my gut, justified by the data

### 1. "Needs you": open decisions that never vanish
**The job:** *"Don't let me miss a deadline."*

**Why now.** This is the weakest of the jobs the digest actually touches, and it just bit a real customer: on 5/29 you found RSVPs for Mia's and Sheera's birthday parties that were **created May 8, still open in the database, and had silently stopped appearing in the digest** because the email only shows items parsed on *that* run. Today's digests prove the pain is everywhere — RSVP deadlines, permission slips, camp-registration windows, and "$150 deposit due Monday" are scattered through a long date-sorted list with no way to tell what still needs a decision. And it explains why "+ Calendar" is dead: parents don't want to add 18 things to a calendar — they want to know the *2–3 things that need them this week.*

**What changes for the customer.** At the very top of her 7 AM brief, above the firehose, Sarah sees a short **"Needs you"** block: *"Camp Walden phone-slot RSVP — closes Friday," "Field-day permission slip — due tomorrow," "Term 2 deposit — $150, due Monday."* Yesterday's unanswered ones are still there. Nothing she hasn't dealt with silently disappears. She clears two of them before the kids are up.

**Why you might not.** It's tempting to call this an "action" feature — and action features have gone unused. The honest risk is that even a perfect open-decisions list still depends on the parent doing something, and this base has shown it's read-only. The defense: this isn't a new place to click — it's a *reading* section whose only implied action is "See email," which is already your #1 button. Build it as a smarter way to *show* what's open, not a new to-do app.

**Cost:** Medium. The data already exists (open items are tracked with timestamps); the work is carrying them forward, de-duplicating, and a pre-deadline nudge.

---

### 2. Your kid's year, delivered as a keepsake
**The job:** *"Build me a record of my kid's life I can look back on"* + *"Help me NOT feel like a bad parent."*

**Why now.** This is the only bet aimed at the two jobs you've flagged as weakest — and it's the most time-sensitive thing in this doc. **The school year ends in the next two to three weeks.** That is the single biggest emotional trigger of the year for this audience, and it won't come again until next June. You are *already* generating the raw material every day (the per-kid timeline), you *already* have a "milestone" tag in the parser built for exactly this ("first day, last day, recital… the parent will want to remember years later"), recap-style copy already exists in the code, and **you already ran an in-digest survey asking customers how often they'd want a school recap.** Most of this is built. It's sitting unfinished behind a dashboard door.

**What changes for the customer.** The morning after the last day of school, Neha opens an email titled **"Lyla's First Grade, in 12 moments"** — a clean, Fraunces-headlined recap of the real milestones from her own year: the first day, the class trip, the spring publishing party. For the first time, the product doesn't hand her a to-do list — it makes her *feel* something. And it's the one email she forwards to her husband and her mom.

**Why you might not.** A keepsake is the one place a data error is unforgivable — and the timeline is built on your shakiest layer. Today, mis-attribution and adult-life leakage live *in* that timeline (the 5/29 cleanup moved 91 events to "Family" across 94% of users; there's a "Bodie 's" spacing bug in every "Memory kept" line). A recap full of mis-tagged or non-kid moments is a churn trigger, not a delight. The mitigation is to be ruthlessly conservative: only include items tagged to a real kid *and* flagged "milestone," skip anything Family/uncertain, and fix the possessive bug first. A short, all-true recap beats a long, slightly-wrong one.

**Cost:** Medium. The tags, the survey, and most of the rendering exist; the work is the curation gate that makes it keepsake-grade and the send cadence.

---

### 3. Answer the question inside the row
**The job:** *"Tell me what I need to do today"* — finished, not just pointed at.

**Why now.** "See email" being your #1 action isn't success — it's a symptom. It means the summary line **doesn't tell parents enough to act**, so 74% of your clickers leave the calm brief and go dig through the raw Gmail message to find the one detail they need: the dollar amount, the thing to bring, the actual RSVP link. The frustrating part is **you already extract those details** (items-to-bring, deadlines, amounts) — the layout just buries them. You're doing the hard work and then hiding the payoff.

**What changes for the customer.** Instead of *"Snack week"* → click → open Gmail → scan, the row itself reads *"Snack week — bring nut-free crackers for 18, drop at front desk by Mon."* Instead of *"Camp deposit"* → click out → hunt, it reads *"Camp deposit — $150, pay by Mon, link."* The digest becomes a true read. "See email" stops being necessary, and the daily brief finally finishes the job instead of pointing at it.

**Why you might not.** Pulling one decisive detail forward leans harder on extraction accuracy — a wrong amount or date shown inline is more damaging than today's vague summary that safely defers to the real email. You'd want to show the detail only when confidence is high, and keep "See email" as the fallback. It's also the kind of polish that's easy to underestimate and never quite finish.

**Cost:** Small. It's a layout change that surfaces fields you already pull from every email.

---

### 4. Lead with what matters; never clip it
**The job:** *"Help me see the week ahead without effort"* — and stop silently losing things.

**Why now.** Today **Meg's digest was 118KB with 33 items — over Gmail's clip threshold — so its bottom items never rendered.** That's a silent failure for exactly your highest-value families (3+ kids). And every digest, big or small, lists items in flat date order with the same five links repeated on every row, so the parent still does the triage the product promises to do for them. If you rank the few rows that actually need a parent's eyes to the top and *then* truncate, you make the most-used loop in the product work **and** you guarantee an important item is never the one Gmail cuts off.

**What changes for the customer.** Meg opens her brief and the two things that need her today are at the top, not buried on page two she'll never reach. The "nice to know" school-wide and Family-tagged noise sinks below them. She trusts that what's at the top is what matters.

**Why you might not.** This is the riskiest of the four: if the ranking is wrong at a shared school — the same "no single fix" attribution problem that rerouted 91 events to "Family" — you could bury a real deadline below the fold and *cause* the silent failure you're trying to prevent. Order conservatively (anything with a near deadline floats up; never demote a dated, kid-tagged item), and treat "never clip something dated" as the hard rule.

**Cost:** Small. Reordering plus a smarter truncation rule.

---

## Section 3 — Considered and rejected

**SMS / text-in capture (the parked, half-built one).** Genuinely interesting: the digest is blind to paper flyers and class-WhatsApp threads, and a one-thumb screenshot from the pickup line is arguably *lower* friction than the in-email taps parents already avoid. But it's hard-blocked on Twilio's A2P registration (your Individual business profile can't switch to Business without a support ticket), runs ~$9k/month at scale, carries real two-party-consent legal exposure on the group-chat path, and asks a population that won't tap a button to start actively sending things in. The case *against* isn't fatal, but it's "not now." Finish the read-bets first; revisit once the A2P path clears and you've seen whether the recap creates the engagement that would justify a capture channel.

**An in-email correction UI ("tap to fix the kid/date").** I killed this one. The Edit button *already* sits in every row and is near-dead (7 users, with 62.5% of the people who do click it abandoning the picker). The problem isn't that correcting is hard to reach — it's that **parents don't want to do attribution labor at all** (they Dismiss 3× more than they Edit; they'd rather remove noise than fix tags). Relocating the button won't change the motivation. Keep only the passive sliver — quietly *showing* what was tagged to whom and flagging a clipped digest — and fold that into features 1 and 4.

**An "adult-life suppression" pass (kill the concerts/HIIT/psychopharm leaks).** Real trust leak, but you already attack it with four overlapping layers, and your own code calls the long tail "unbounded." Worse, adding a "suppress this" verdict inverts the deliberate choice to err toward *including* borderline items — which would manufacture your single most-named fear, a real kid item silently dropped. Treat as ongoing quality tuning, not a feature. (If you ever do build it, the safe wedge is "this came from a sender the *parent* subscribes to personally," not a general kid/not-kid guess.)

**More kid-attribution precision.** We already do this well enough. The 5/29 push hit a respectable bar across 94% of users, and most items now land on "Family" anyway — the marginal return on chasing the next mis-tag is low, and you've spent three weeks here. Diminishing returns.

**Anything that drives people to the dashboard.** Reject on sight. 61% never go there. Stop investing in it; bring what's valuable *out* of it and into the email.

---

## Section 4 — My contrarian bet

**Stop building places to click. DailyNest is a read, and the next month should make the read better and give parents a reason to feel something — not add one more surface.** The whole industry instinct (and your last month) says "increase engagement, add coordination, add capture." The data says the opposite: your customers have already told you, with their thumbs, that they want a *calm thing they open and trust*, not an app they operate. "See email" being your #1 action is them politely telling you the brief doesn't yet finish the job. So the bet is to lean all the way into the read — the keepsake (an emotional reason to keep paying after the novelty fades) and the inline answers (so the brief actually suffices) — and let the dashboard die.

**The 30-day signal that tells you it's working:** ship the keepsake recap and the inline-answer change, then watch two numbers. **(1) The recap email's forward/reply rate** — parents forwarding "Lyla's First Grade" to a grandparent or co-parent is the only organic growth loop you have, and a sharing spike is the clearest "this matters" signal there is. **(2) Whether the "See email" click-share *drops*** as inline answers roll out — if it falls, it's proof the row now tells parents enough, and you can stop building dashboards for good. If parents share the recap and stop clicking out to Gmail, the read-thesis is right and your roadmap just got a lot simpler.
