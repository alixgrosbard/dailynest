# Live shadow-letter test — Thursday 8:54pm ET, 2026-08-27

**Ask for the reviewer:** Challenge the method and the “helpful or not” calls. Do not treat “engine ran” as “the last day’s fixes helped a parent.” Grade only what Gmail showed (Resend HTML). Do not grade the plain-text twin, `digest_history`, or a local preview.

This is a test writeup. No product code. Nothing here is a ship decision.

## Verdict in one page

The live 2.0 engine **ran**. Four admin-triggered shadows (Alix, Jordan, Betty, Becky) each produced a real briefing and Resend **delivered** it to the founder. No empty letter. No fail-closed. No Nordstrom-class store junk in the HTML.

Most of the **letter fixes that landed on the site in the last ~24 hours did not get a fair parent-visible test** on this run:

- ~~The second reader may look, and it is given the sender’s words, but **report-only is on** — findings do not hide, relabel, or undate. A parent would not see those floors work.~~ **WRONG. See the correction below — the second reader acted on all four letters.**
- First-day keep-alive **code is on the site; the switch is off**. Betty’s and Becky’s first-day rows came from the writer, not that switch.
- First-two-letters extra-careful read applies to **new** families. These four are existing friendlies.
- Overnight copy-back of a hidden kid line is a **cutover** path. Shadows `persist=False` and do not move anyone.
- Two-clock-times (Korver) is **sublines that disagree**. Alix’s “8:45–11:00 AM · 8:45 am” is a range plus the start clock, not two contradictory practice windows.

**Honest call:** the live pile is **helpful as plumbing and as floors that did not explode**. It is **not proven helpful as “parents got cleaner letters tonight because of yesterday’s merges.”** The three GitHub merges that would change every letter (careful read on every send; that read fixes silently) were **not on the box**.

## CORRECTION (added 2026-08-28 after review, from the live logs)

**The second reader ran and it ACTED on all four letters. Report-only did nothing.**

`ONESHOT_CHECK_REPORT_ONLY` is read at exactly one place in the repo
(`oneshot_digest.py:6875`), inside the `elif` branch that only runs when there is no
check client — the Grok-grades-Grok fallback. That branch did not run. The primary
path (`oneshot_digest.py:6843-6850`) fires whenever `claude_check_for(user_email)` is
true (env `ONESHOT_CLAUDE_CHECK`, **not** `CHECK_VENDOR`), calls `run_check` with
`force_rubric=True`, and turns the findings straight into `hide_flags`.

Render app logs for the four runs:

| Family | Checked at (UTC) | Findings | Acting |
|---|---|---|---|
| Jordan | 00:54:14 | duplicate 1, marketing 3 | **4** |
| Alix | 00:54:20 | date_suspect 17, duplicate 4, marketing 2, wrong_kid 2, adult 1, stale 1, newsletter_prose 1 | **28** |
| Betty | 00:55:41 | wrong_kid 5 | **5** |
| Becky | 00:56:20 | duplicate 6, wrong_kid 4, marketing 1, date_suspect 1 | **12** |

All four logged `[oneshot-check-openai] … model=gpt-5.6-sol`. Mapped to families by the
`[oneshot-shadow] saved/sent` lines 2-4 seconds later.

**What this changes:**

- **The letters graded above are POST-checker output**, not raw writer output. Every
  read in "Per-family HTML" was of a letter ChatGPT had already edited.
- Alix's letter had **17 dates stripped** and Betty's had **5 kid pills blanked** by the
  checker. Nobody has looked at whether any of that was right. That is now the most
  interesting unexamined number in this test.
- **Q4 (Himes internship) is a confirmed checker miss.** Becky's run returned zero
  `adult` findings. An acting checker with the sender's subject in front of it read that
  row and kept it. It is not "report-only muzzled the only actor."
- **Q5 (Betty duplicate) is a confirmed checker miss.** Betty's run returned zero
  `duplicate` findings, while Becky's returned six. The fold path works; it did not fire
  on the health-enrollment twin.
- **Q1 is answered:** checker evidence was live AND acting. "Plumbing only, not
  parent-visible" was wrong.
- The "not proven helpful" verdict still stands for first-day keep-alive, the
  first-two-letters read, and the cutover copy-back. It does **not** stand for the checker.

**Method lesson:** a shadow HTML cannot show a checker hide (the row is simply absent,
and the Hidden footer is a DB read that `persist=False` leaves empty). Grade the
`[oneshot-check-*]` log line and the `digest_quality_events` row alongside the HTML, or
the test is blind to the thing it is trying to measure.

**Separate finding, not about the letters:** every admin request logs its full query
string, so `ADMIN_KEY` sits in plaintext in Render's app logs (30-day retention) for
each of these calls, and for every cron that passes the key in a trigger URL. Rotate,
and move the key to a header or POST body.

## What was on the box

| | SHA | When (ET) |
|---|---|---|
| Live `https://dailynest.io/health` | `f0a8a78875be` | Deployed ~6:47pm Thu Aug 27 |
| GitHub `origin/main` at writeup | `64b84b1b` | Four commits ahead of live |

Live deploy includes, among other things: checker evidence, junk-beats-store, grade-band grader check, first-two-letters deep read, cutover visible-only copy-back, two-clock-times subline guard, first-day keep-alive **code**, promo-price honor, partner list, homepage copy.

**Not on the box (merged, waiting to ship):**

- #192 every letter gets the careful read, not just a new family’s first two
- #194 that read fixes the letter and emails nobody
- #195 shorter Cursor chats (talks to Alix, not the letter)
- `64b84b1b` grader: a checker-hidden 2.0 row no longer counts as coverage

Do not restart into a send window to pick those up. `deploy-safety` at 9:20pm ET Thu still said wait (`01:00-02:00 UTC`, one family in that hour).

## Live switches that change how to read this test

Read from `/admin/flags` on the **running** commit (`f0a8a788`). Code defaults are not prod.

| Switch | Live | What that means for this test |
|---|---|---|
| 2.0 engine | on | Shadows used the live writer |
| Grok writes | on | Banner said `grok-4.6` on all four |
| Shadow copies | on | Admin run emails the founder only; `persist=False` |
| Fleet 2.0 | off | Expected; friendlies are named |
| Second reader | on (`ONESHOT_CLAUDE_CHECK`, `CHECK_VENDOR=openai`) | ChatGPT read all four **and acted** — see correction below |
| Rubric actions | env off, but **forced on** | The acting path passes `force_rubric=True`, which overrides the env |
| Sender-word evidence on each row | **on** | Checker payload has description + subject |
| Quote must appear in evidence | off | Not in path |
| “Not sure” demote | off | Not in path |
| Checker report-only | on, but **never consulted** | Only read in the Grok-grades-Grok fallback, which did not run |
| First-day keep-alive | **off** | Writer-only first-day rows |
| Junk floor may beat a saved row | **on** | Could have fired; we did not see a store-junk title |
| Cutover copy-back counts visible rows only | **on** | Not exercised |
| One thing / we-read-N | **on** | Code list is Alix, Jordan, Becky, Lauren |
| Adult-only floor | **on** | Does not hide a title that names a registered kid |
| First-two-letters extra read count | default 2 | Existing friendlies should not spend it |
| Fail-closed founder mail | off | A dead write logs; no alarm email |

## Method

1. Admin `/admin/oneshot-shadows/run?user=EMAIL&execute=1` per family, not `user=all`. **Correction:** the logs show all four spawned inside 0.3s of each other (`[oneshot-shadow] spawned for …` x4 at 00:48:50Z), so this was four concurrent Grok jobs on one worker — the load shape `user=all` was avoided for, just reached by four separate calls. Space them next time.
2. Skip Samantha — Gmail reconnect, not a letter bug. A Thursday preview for her was already 273 bytes / failed.
3. Grade **Resend HTML** (`get-email` after `list-emails`). Subject counts. Plain-text dump does **not** count (it still says things like “found 28 things” and dumps the store).
4. Confirm disk artifact + `[oneshot-shadow] sent … → alixgrosbard@gmail.com` in logs.
5. No second send, no deploy, no flag flip.

**What this is not:** a before/after on the same inbox slice. A dual 1.0-vs-2.0 grade. A new-signup first letter. An overnight cutover. A morning scheduled send (those four already got their usual letter).

## Resend (the letters)

All four: To founder only. Status **delivered**. Writer `grok-4.6`. Banner: “2.0 shadow of … Their usual digest already went to them. This copy is only for you.” Datebar Thursday · August 27.

| Family | Resend id | Created UTC | Subject (inbox) | HTML bytes | Rows in HTML |
|---|---|---|---|---|---|
| Alix | `c7aab8a4-4a81-4568-b086-fc003a970047` | 00:54:22 | `[2.0 shadow — alixgrosbard · grok-4.6] Tomorrow: Future Stars Basketball Camp + 26 more` | 70488 | 27 |
| Jordan | `799c4fbf-1b61-48c1-a351-0f00d017ad12` | 00:54:17 | `[2.0 shadow — jpkafenbaum · grok-4.6] Coming up: Point O'Pines Reunion: charter bus Sun + 15 more` | 42367 | 16 |
| Betty | `a507f311-ec0f-4954-b1fe-740e1fe6f102` | 00:55:45 | `[2.0 shadow — bettyojones · grok-4.6] Tomorrow: OWSC: Fall competitive games begin + 29 more` | 74663 | 30 |
| Becky | `6074def8-f17a-4d28-bc30-3a7e10ff3626` | 00:56:25 | `[2.0 shadow — beckykatzdavis · grok-4.6] Tomorrow: Summer Chess Camp: last day + 32 more` | 80775 | 33 |

Betty and Becky were whale-trimmed in logs (Betty 87403→74417 at 30d; Becky 86873→80535). Becky conserved one saved to-do. Gather logged many `[extract-body] html2text pad_tables crashed` — fail-open retry, send still happened.

No “Left out” footer. No Hidden footer. **This proves nothing either way:** the Hidden footer is a DB read (`get_hidden_items_for_user_since`) and shadows run `persist=False`, so it is empty whatever the checker did.

## Per-family HTML (not the text dump)

### Alix

- One thing: “Upload Jack's OTC Medication Form to Magnus Health.”
- Receipt: “We read 62 emails. 7 need you.”
- Tomorrow / Later / To do · 6 open.
- Still in the letter: “Dunk tank volunteer slot (Jack's dad)” — title names Jack, so the adult-only floor is **designed** to leave it. Not a floor miss.
- Title + suffix like `Pre-K Transition, Whole Group (8:45–11:00 AM) · 8:45 am` is a **range and its start**, not Korver (two sublines, 4:00–6:00 vs 4:00–5:30). Folded Pre-K phase-in bullets under one heading list different groups’ windows. That is crowded, not the shipped two-clock bug.
- Duplicate-feeling Pre-K Regular Schedule rows (with and without hours).

### Jordan

- No one-thing. No receipt. He is on the **code** test list with Alix and Becky. Betty is not. So Jordan’s missing lines are a real question (env narrow, picker skip, or shadow email cache) — not “Betty-shaped.”
- Tomorrow: Yankee Trails headcount + quote deadline (Family).
- Kept `Penguin City Swim: Dribbl 1st–3rd Grade Boys Basketball` on Mason. Grade-band mismatch lives in `letter_grader` and is **report-only, not in repair**. Even if Mason is outside 1st–3rd, this run could not have taken the pill off. A prior keep-via-grade-veto note from the session is the intended “don’t delete the row” posture, not proof the band is right.

### Betty

- No one-thing / receipt — **expected** (not on that test list).
- Writer put **Breck School: First Day of School 2026–27** (Mon Aug 31, John) in Later. Switch off, so this is not keep-alive evidence.
- Duplicate “Submit overdue health enrollment to Breck School.”
- “Fwd: There's Still Time to Join Us This Summer” still in Later — leftover summer, not store-Nordstrom.

### Becky

- No one-thing / receipt — same question as Jordan.
- Writer put **Riverside School: First Day of School · 8:30 am** (Millie) under Tomorrow. Switch off.
- “Congressman Himes District Internship (Bridgeport/Stamford), Fall Cohort” in the letter. Civic / grown-up. Worth a reviewer look: adult-errand vs adult-only vs civic filter vs report-only checker.
- SAT / Rosh Hashanah conflict row is labeled as a conflict in the title, not a two-clock subline.

## Per-fix: helpful tonight, or not?

| Last-day live change | In this test path? | Parent-visible in these four HTMLs? | Call |
|---|---|---|---|
| Checker sees sender subject + description | Yes (flag on) | **Yes** — the checker acted on all four (4 / 28 / 5 / 12 findings applied) | **Live and acting.** Whether the edits were RIGHT is unexamined: 17 dates stripped on Alix, 5 kid pills blanked on Betty. |
| Quote-verify / “not sure” demote | No (off) | No | Not live-as-behavior. |
| Junk may beat a saved row | Yes (flag on) | No Nordstrom / PlacePartner title. Did not prove a conserved junk row was dropped. | Floor on. No hit, no miss we can name. |
| Grade-band catch | Grader/report path | Jordan 1st–3rd on Mason still shipped | Still not helpful in the letter — but note Jordan's checker run returned zero `wrong_kid`, so the checker also did not object. |
| Markup in title | Would show if it leaked | None seen | Unmeasured (no leak to catch). |
| Empty letter must not grade clean | N/A — all four built | Engine health only | Not exercised. |
| First two letters extra-careful read | No (not new signups) | No | **Not tested.** |
| Deep-read refuses wrong-vendor model | No | No | Not tested. |
| Cutover copy-back counts visible rows | No | No | **Not tested.** |
| Two different clocks in one row (Korver sublines) | Would show if a correction-fold shipped | No 4:00–6:00 vs 4:00–5:30 pair. Alix range+start remains. | **No Korver regression.** Does not clean range+suffix. |
| First-day school keep-alive | Switch **off** | First-day rows present from the **writer** | Code on site, **behavior off**. Do not credit the switch. |
| One thing + we-read-N | On; list Alix+Jordan+Becky+Lauren | **Alix only** in HTML | Helpful for Alix. Jordan and Becky read 119 / 118 emails, so the count was never zero — the gate is `ONE_THING_ACCOUNTS` / `RECEIPT_LINE_ACCOUNTS` narrowed on Render. Neither env is registered on `/admin/flags`, so that page cannot answer it. |
| Promo price / partner admin / homepage / blog | Other surfaces | Not a letter test | Out of scope here. |

## Other live signals (not these shadows)

- Watchdog ~7:33pm ET: Laura Altman and Samantha missed because **Gmail reconnect**, not a killed write.
- Nightly QA (previous night): 60/60 sent clean; 29 of 119 self-checks failing (pre-existing).
- Samantha Thursday preview already failed (273-byte artifact). Do not treat a reconnect as a 2.0 writer outage.

## What I want Claude to challenge

1. **Report-only + evidence-on.** Is it fair to call “checker evidence” live-helpful, or must we say it cannot help a parent until report-only is off (or #194 ships and is deployed)?
2. **Jordan / Becky one-thing.** Code list includes them. HTML does not. Is `ONE_THING_ACCOUNTS` / `RECEIPT_LINE_ACCOUNTS` narrowed on Render, or did the picker / `_cached_user_email` on the shadow path skip them?
3. **Dunk tank (Jack’s dad).** Floor correctly keeps a registered-kid name. Is that the product we want, or should “dad / volunteer slot” still drop?
4. **Himes internship on Becky.** Which live floor should have taken it, and did report-only hide the only actor that would?
5. **Betty duplicate health enrollment.** Is that a writer twin, a store re-add, or a fold the two-clock / exact-dupe pass should have caught?
6. **First-day rows with the switch off.** Confirm they are writer output, not a silent keep-alive. If yes, flipping the switch would only add **overnight survival**, which this test cannot see.
7. **Did we over-claim “last 24 hours of live fixes helped”?** Draft answer: **engine yes; parent-visible letter upgrades from yesterday’s merges, mostly no / unmeasured.** Push back if the HTML says otherwise.
8. **Ship #192/#194 next?** Only after a quiet hour. This writeup is not a ship ticket. A re-shadow **after** those commits are on `/health` is the test that can answer “does the careful read change the letter.”

### Answers (2026-08-28 review)

1. **Report-only + evidence-on.** Answered: the reader acted. See CORRECTION.
2. **Jordan / Becky one-thing.** Not the picker and not `_cached_user_email` (Alix shares that
   code path and got both lines; email counts were 119 / 118, so `receipt_sentence` never hit
   its zero-count return). It is the two narrowing envs. Confirm in the Render dashboard —
   `/admin/flags` does not register them (`web_server.py:43999-44000`).
3. **Dunk tank (Jack's dad).** By design, not a miss: `adult_only_findings` skips any row whose
   title names a roster kid. The same exemption keeps "Interview a nanny for Oliver's
   afternoons" in the letter. Narrowing it is a product call, not a bug fix.
4. **Himes internship.** Confirmed checker miss. No deterministic floor could have taken it —
   `civic_content.py` is wired only into `main.py`'s 1.0 B4.6 block (`main.py:4183`) and 2.0
   returns early at `main.py:2188`, so the 2.0 path never runs the civic filter; the adult-only
   needles do not cover a congressional internship. Worth a bench case.
5. **Betty duplicate.** Confirmed checker miss (zero `duplicate` findings on her run).
6. **First-day rows with the switch off.** Confirmed writer output. `first_day_conserve_enabled()`
   is read once (`oneshot_digest.py:6096`) and only widens the horizon for stored `open_events`;
   it cannot inject a row.
7. **Did we over-claim?** On the checker, yes — it was doing more than the writeup credited, and
   the edits it made went ungraded. On keep-alive, the deep read and the copy-back, the
   "not tested" call was right.
8. **Ship #192/#194 next?** Order still right. But #192 is a smaller change than assumed: the
   careful read was already running on every one of these letters. The open question is now
   quality, not coverage.

## Reproduce

```
# live SHA must still be the one we graded, or say so
curl -sS https://dailynest.io/health

# one family; never user=all on one worker
# GET /admin/oneshot-shadows/run?user=EMAIL&execute=1&key=$ADMIN_KEY

# then Resend list-emails / get-email — read HTML only
```

Do not paste the admin key into this file, chat, or the PR.

## Artifacts (session disk, not git)

HTML copies used for screenshots (same bytes as Resend HTML, plus the shadow banner):

- `/opt/cursor/artifacts/shadow_alix.html`
- `/opt/cursor/artifacts/shadow_jordan.html`
- `/opt/cursor/artifacts/shadow_betty.html`
- `/opt/cursor/artifacts/shadow_becky.html`

Do not commit those. They carry signed “See email” tokens.
