# Quality OS — the company control loop

**Status:** design for founder review. Not accepted. Do not build until she says go.
**Date:** 2026-08-19
**Why now:** she just said, of Digest 2.0, “I don’t want it to wait, I want it fixed and sent.” That is not a hold-policy tweak. It is the operating rule for the whole company.

This does **not** replace `docs/DIGEST_THAT_WORKS_2026-08-14.md` (how the briefing is written) or `docs/GO_FORWARD_2026-08.md` (Postgres, CRM, deploys) or `docs/CONVERGENCE_PLAN.md` (the weekly number + rule moratorium). Those still govern. This is the missing layer: **how the company notices, acts, checks itself, and gets smarter — without putting Alix in the loop.**

June 18 already named the digest half of this (Roadmap: “Pre-send digest quality system,” shipped 2026-07-14 as lint + health counts, not as a closed loop). This design finishes that intent, kills the wait, and stretches it across every moment a parent touches.

---

## 0. One sentence

DailyNest runs itself the way a good operator would: **see the miss, fix the class, send the letter, prove it worked, remember it.** Alix gets a scoreboard. She does not get a queue.

---

## 1. What is broken (even though the tower is tall)

We already have sensors. We do not have a nervous system.

| What exists today | What it actually does |
|---|---|
| Deterministic autofix (`digest_autofix.py`) | Safe HTML hygiene (dashes, entities, truncation, exact dupes) |
| Safety gate | 1.0 still *parks* a broken letter for a tap |
| 2.0 check rubric | Named classes + actions (relabel / fold / hide / undate). `systemic` still says `hold` |
| Look-and-fix AI review | Can hide #7, strip a calm lede. Flag soup. |
| Nightly spot-check + morning report | Lists findings. Repeat Offenders is a markdown file a robot is supposed to empty. |
| `oneshot_qa` scoreboard | 2.0 sent / missing. The one email that is already the right shape. |
| THE WEEKLY NUMBER | The only honest accuracy instrument. Consent-scoped. Default off. |
| LUP | Dismiss-learning, digest only |
| Production Log recurrence SQL | After-the-fact health checks |
| Judge | ~two-thirds of the AI bill, hiding one row at a time |
| ~218 flags | Most never flipped. Each one is a memory of a night we patched. |

The failure mode is always the same: **a reporter emails the founder, and the product waits.** Betty’s fat letter was that failure in one screenshot. The first 2.0 “quality check” rebuild still asked her to tap. She rejected the wait. Correctly.

A power-user founder does not want more alerts. She wants a **closed loop with a policy table, an error budget, and a Monday number.** Like Stripe Radar plus an eval harness, not like a Slack channel.

---

## 2. The contract (what “good” means)

Three parent truths, already locked in the August 13 holistic plan. They stay:

1. **This is her kids’ life.** Not the school’s adult catalog.
2. **A kid name on a row came from a unique clue in that item.** Two kids fit → no name. A guessed sibling is the defect.
3. **A date on a row came from that item’s own sentence.** A leftover June week cannot sit under Today in August.

Plus three company truths this OS adds:

4. **A real kid row is never silently lost.** Hide is recoverable. Fold keeps a survivor. Relabel blanks, never deletes.
5. **2.0 never waits.** Fix what the policy knows how to fix, then send. The old engine may still park a letter that would arrive cut off.
6. **Alix is the exception path, not the runtime.** The only “needs you” is a send that never went out, a money email that would lie, or a class the policy does not have yet.

The email body is the product (~78% open, almost nobody clicks). Auto-fix has to land **in the letter**, not in a dashboard she will not open.

---

## 3. The object: one Finding, whole product

Every miss, on every surface, is the same record. Not a new table per reporter. Not a markdown file.

```
Finding
  surface     digest | sms | crm | onboard | billing | pairing | calendar | site | ops
  class       closed vocabulary (wrong_kid, duplicate, marketing, quiet_start_lie,
              gmail_dead, trial_email_wrong_amount, …)
  action      closed vocabulary (relabel | fold | hide | undate | strip |
              retry | skip_crm | page_ops | report_only)
  evidence    row id / message id / quote / source span
  actor       2.0_check | rule | parent_tap | stripe | watchdog | weekly_number
  outcome     applied | refused | verified | recurred
  blast       last-copy-guard, consent scope, flag
```

**Unrecognised class = `report_only`.** It cannot hide, fold, or skip a send. That is how we stop the 2.0 check from deleting a real event because it felt “off.”

**`hold` is not an action on Digest 2.0.** `systemic` becomes `report_only` + send. 1.0 may still park a clipped / empty letter. The OS knows which engine it is on.

Parent taps are Findings with `actor=parent_tap`: dismiss, unhide, calendar add, “that’s not mine.” Those are labels. They promote or demote a class. LUP already does a slice of this for dismissals. The OS generalizes it: **the parent is the eval set we already have and barely use.**

---

## 4. The loop (this is the product)

```
Sense → Diagnose → Act → Verify → Learn
```

Not eight emails that list problems.

### Sense (cheap, always on)

- Per send: 2.0 check + deterministic autofix + delivery receipt (`digest_jobs`, Resend, Gmail).
- Per hour: watchdog (missed digest, dead Gmail, Anthropic brownout, cron red).
- Per day: 2.0 scoreboard (`oneshot_qa` shape), CRM send log, first-briefing outcomes.
- Per week: THE NUMBER (capture / date / kid / extra). This is the board meeting.

### Diagnose (policy, not vibes)

One table maps `class → action → blast-radius rule`. The 2.0 `CHECK_ACTIONS` table is the seed. Expand it to CRM / SMS / onboard. No new scanner tier. No 219th flag that *is* the action.

Blast-radius rules that never retire:

- A fold that would remove the last copy is refused.
- A hide of a named-kid row with no junk class is refused (cardinal sin).
- A CRM money email that cannot state a true amount sends nothing.
- An unclassified finding cannot act.

### Act (fix and send)

Four speeds, one policy:

| Clock | Who | What |
|---|---|---|
| **Milliseconds** | Deterministic autofix | Can’t-make-it-worse HTML. Already exists. Keep. |
| **This send** | 2.0 janitor | Rubric actions + lede strip. Then send. Never park. |
| **Overnight** | Repair agent | Class fix with a test. Edits the briefing prompt or a golden, not a live parent’s row as the whole fix. |
| **Monday** | Eval agent | THE NUMBER. If it dropped, that is the incident. Narrative is forbidden. |

A shipped mistake rides. We never send a second “oops” briefing. June 18 was right about that. The overnight agent fixes tomorrow, not today’s envelope.

### Verify

Every applied action writes `outcome`. Tomorrow’s send is checked for recurrence (`fingerprint` we already use in the morning report). Recurred → the class is not actually fixed; it escalates to overnight repair, not to Alix’s inbox.

THE NUMBER is the only fleet claim we are allowed to make out loud.

### Learn

- Parent taps update LUP-class memory (dismiss / unhide / add).
- Recurring fingerprints become goldens, not markdown briefs that rot.
- Prompt / rubric edits hash themselves (the judge cache already salts on prompt version). A change that fails the golden set does not merge.
- Error budget: if `wrong_kid` on consented accounts rises week over week, new hide-classes freeze until it falls. We do not “ship a filter to make the email look cleaner.”

---

## 5. The product map (end to end)

Quality is not “the HTML looked pretty.” It is every moment she paid $240 for.

| Moment | What “good” is | Auto-fix | Needs you |
|---|---|---|---|
| **Signup / OAuth** | Gmail connects once. Kids named. | Retry OAuth. Don’t re-prompt the full consent wall if we caused it. | Google verification / client-id breakage |
| **First scan** | 30-day backfill finishes before first briefing | Wait for backfill (Amy/Meg class). Don’t send a fake “quiet so far.” | Inbox empty for a real reason |
| **First briefing** | Looks like a DailyNest letter, her kids, this week | 2.0 janitor. Founder check-in is a note, not a QA shift. | Send never went out |
| **Daily 2.0** | Contract in §2, in the body | Fix and send | Missing after send time |
| **SMS** | Right-moment, kid-true, not adult civic | Same rubric classes; quiet hours already exist | Twilio down / pumping spike |
| **Dashboard taps** | Rare. Gold labels. | Stamp Finding. Don’t ask her to “manage.” | — |
| **Trial / pay** | Amount and date are true | Skip send if Stripe amount unreadable | Coupon / retired household price lying |
| **Failed card / reconnect** | She hears from us, not only from Stripe | Lifecycle emails. No duplicate of Stripe dunning once inventoried. | Policy call: who owns dunning |
| **Pair household** | Two inboxes, one briefing, no double charge | Invite expiry / cancel-prior already exists | Merge two paid accounts by hand |
| **School calendar** | Days off 30 days out | Seed + assurance line. Never auto-apply a random ICS. | New school with no public calendar |
| **Ops** | Site up, one worker not wedged, spend cap not dark | Brownout: defer 2.0 rather than fail-open junk (Aug 12 U-Haul class) | Anthropic / Render / disk |

The OS is one Finding stream across this map. Today each row is a different cron, a different email, a different markdown file.

---

## 6. What she actually sees (the cockpit)

Three artifacts. That’s the whole founder UI.

**1. Daily, after the 7am wave (the `oneshot_qa` shape, company-wide)**

```
Tuesday Aug 18
9 briefings sent. 14 CRM quiet (paused on purpose).
Hid 3 junk rows on its own. You do not need to look.
Will retry: Lauren (Gmail still disconnected — reconnect mail already sent).

NEEDS YOU (1):
Meg: no briefing after send time. We will retry. You do not tap.
```

No Mac Trash. No `NEEDS_FOUNDER.md` dump. No spot-check novel. Hides are a count.

**2. Monday: THE NUMBER**

Capture / date / kid / extra. Trend. Not quotable below the pooled floor we already have. WRONG_DATE > 0 is still a same-day incident. This remains the only sentence we are allowed to say about “quality” in public or in a board meeting.

**3. Live: `/admin/quality`**

One page. Loop health: applied / refused / recurred, by class, last 7 days. Not 40 surgical `/admin/fix-karyn-spotcheck` routes. Those stay as scalpels. They are not the cockpit.

If the daily email is clean, she does not open the page.

---

## 7. The agents (how a power-AI company actually runs)

Not “an overnight robot that reads a markdown queue.” Four jobs, shared Finding store, shared goldens, shared spend cap.

| Agent | Lives in | Forbidden |
|---|---|---|
| **Janitor** | The 2.0 send path | Holding. Inventing a class. Guessing a kid. |
| **Repair** | Overnight, after the quiet window | Editing prod rows as the whole fix. Pushing during send blackout. New scanner tiers. |
| **Eval** | Monday weekly-number + PR gate | Softening the number. Running on non-consented accounts. |
| **Ops** | Watchdog / brownout / Stripe | Pretending a 502 is a digest-quality issue. |

Alix is not Agent 5. She is the person who accepts a new class in the policy table when Eval says the class is real and Repair cannot express it yet.

Cost rule: **one smart check on the 2.0 path, not 28,000 judge calls a month.** The judge is a 1.0 fossil. It does not join the OS. THE NUMBER uses the consented simulator, not a fleet-wide second model.

---

## 8. Policy table (seed)

Digest 2.0 already has the right seed. The OS makes it the law, then adds the rest of the product.

| Class | Action | Never |
|---|---|---|
| `wrong_kid` | Relabel (blank pill) | Delete the row |
| `duplicate` | Fold; survivor stays | Remove last copy |
| `marketing` / `adult` / `civic` / `stale` | Hide, recoverable | Hide a named-kid row that isn’t this class |
| `date_suspect` | Undate, keep | Invent a date |
| `calm_lede` | Strip sentence, send | Park |
| `quiet_start_lie` | Wait for backfill / refuse send | Ship “quiet so far” on a full inbox |
| `gmail_dead` | Retry + reconnect CRM | Hold the briefing for a founder tap |
| `money_amount_unknown` | Skip that CRM send | Guess $240 |
| `unclassified` | Report only | Act |
| `systemic` (2.0) | Report only, send | Hold |
| `clip` / `empty` (1.0 only) | Hold | — |

New classes enter this table the way a type enters an API: Eval shows the class on consented accounts, Repair proposes the action, Alix accepts once. Not a flag. A row.

---

## 9. What we refuse

- Another scanner tier, promoter, or 219th flag that *is* the quality system.
- Waiting for Alix to send a 2.0 letter.
- Semantic AI rewrite of HTML (June 18 was right: detector + deterministic fix, never a rewriter on the send path).
- Resurrecting Radar / entity-store as the cure for duplicates.
- Dumping spot-check or `NEEDS_FOUNDER.md` into the daily email.
- Treating Hidden footer as “she’ll find it” (she won’t; the body is the product).
- Fleet-wide eval on non-consented inboxes.
- Overnight spend that dwarfs the day’s product cost.
- Calling it live because it merged. `/health` SHA is live.

---

## 10. How this uses what we already built

We do not start over. We stop adding parallel reporters.

| Keep | Promote | Retire (after soak) |
|---|---|---|
| 2.0 janitor + rubric actions | The company policy table | `systemic → hold` on 2.0 |
| Deterministic autofix | Health counts on the cockpit | Per-incident founder HELD mail on 2.0 |
| `oneshot_qa` email shape | The daily cockpit for all surfaces | Morning report’s Mac-trash dump |
| THE WEEKLY NUMBER | The Monday board meeting + PR gate | Judge as a live hide-writer |
| LUP dismiss memory | Parent-tap labels on all surfaces | Repeat Offenders markdown as the work queue |
| Production Log recurrence SQL | Verify step | Surgical one-shot `/admin/fix-name` as the system |
| Brownout / AI-outage guards | Ops agent | Fail-open junk (U-Haul class) |
| Check-in / lifecycle CRM | Surfaces in the map | Nurture while `CRM_EMAILS_PAUSED` |

---

## 11. Build order (only if she says go)

Do not boil the ocean. Three slices. Each one is shippable alone.

**Slice A — 2.0 is the janitor (already in flight).** Fix and send. Scoreboard with no tap. 1.0 still parks a clipped letter. Policy table lives in code as `CHECK_ACTIONS`, `systemic` stops meaning hold.

**Slice B — one Finding store + one daily cockpit.** Every surface writes the same record. The daily email is the `oneshot_qa` voice for briefing + ops + first-send. Morning report and spot-check become feeds, not founder-facing products.

**Slice C — learn.** Parent taps as labels. Recurrence → golden. THE NUMBER gates prompt/rubric edits. Repair agent works goldens overnight, not live rows. Judge hide-path retired on 2.0 accounts.

Postgres and CRM money-protection stay on `GO_FORWARD`. This OS does not jump the line. It makes sure that when those ship, they write Findings too.

Sunset for any new flag this work adds: retire when 2.0 is the only briefing path and the cockpit is the only founder email, or keep as a never-send kill switch.

---

## 12. Acceptance

She accepts this design when these are true:

1. A 2.0 miss is fixed in the letter or counted. It is never a tap.
2. She can name, in one breath, what she looks at: daily scoreboard, Monday number, `/admin/quality` if the scoreboard is not clean.
3. A new defect class cannot act until it has a row in the policy table.
4. THE NUMBER is the only accuracy claim.
5. We can point at the Finding for a Betty-class morning and see `applied`, not `held`.

Open questions for her (the only ones that change the design):

1. Is the daily cockpit **2.0 families only** until fleet cutover, or company-wide including 1.0 holds?
2. Does she want `/admin/quality` at all, or is the email enough?
3. When THE NUMBER is not quotable (too few items), do we still freeze new hide-classes?

---

*End of design. Do not implement from this file until the founder says go.*
