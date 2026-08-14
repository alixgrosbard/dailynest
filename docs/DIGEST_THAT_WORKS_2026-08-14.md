# The digest that actually works

**Date:** 2026-08-14
**Status:** proposal. No product code. No flags to flip.
**For:** Alix. One sitting to read. Then a yes/no.

This is the answer to: *if a parent who already knows Claude connected Gmail
and said "review my inbox and tell me what I need to know about my kids,"
you'd get a briefing people would pay for. Why can't this codebase do that,
and what would?*

It does **not** replace CRM or Postgres work. Those stay in
`docs/GO_FORWARD_2026-08.md`. This file is the digest architecture. If a
session wants to add another scanner filter, it is reading the wrong doc.

---

## 1. The one-minute version

DailyNest's job is simple: every morning, be as good as Claude reading that
parent's Gmail.

The codebase is not that. It is a machine that:

1. looks at **one email at a time**,
2. extracts rows with a ~12,000-line parser,
3. then runs **dozens of later patches** that try to un-stupid the rows
   (wrong kid, junk, duplicates, stale dates),
4. then paints them into an email with a ~24,000-line renderer.

Each time a parent finds a bug, we add a patch. The patches fight. The
digest gets worse. Tonight did this again.

The fix is not a 219th switch. The fix is to **let Claude read the pile
once**, the way a person would, and keep only the product around it
(Gmail, memory, buttons, send).

We already built a prototype of that tonight (`oneshot_digest.py`). It has
not been run on real mail because the API spend cap is hit. That run is
the next action. Everything else in tonight's swarm should freeze.

---

## 2. What I reviewed

- Tonight's GitHub: PR #9 (clue door, merged), PR #12 (program-setup fold,
  merged), plus the overnight swarm that landed on `main` after 02:00 UTC
  (one-shot prototype, provenance floor, truth-list text, AI-outage guard,
  retro cleanup, duplicate collapse). Open: PR #11 (context bullets), PR
  #10 (row-context charter).
- The actual mail Meg Vlasto and Becky Katz Davis received last week
  (`docs/reviews/DIGEST_READ_MEG_BECKY_2026-08-13.md`).
- The plans that already named this and were not built: June 7 vision,
  Radar pause (June 21), Convergence (July 19), GO_FORWARD (Aug 13), the
  holistic briefing in `main.py` (paused May 31).

Counts on `main` this morning:

| Thing | Number |
|---|---|
| Registered flags | **218** |
| `claude_parser.py` | 11,945 lines |
| `digest_sender.py` | 23,791 lines |
| `web_server.py` | 42,228 lines |
| Python files at repo root | 146 |
| Test files | 709 |
| Tonight's oneshot module | **556 lines**, ~60-line prompt |

The quality charter written yesterday already said the flag count reached
209. Tonight added more. None of the new ones are on. The email a parent
opens tomorrow is the same email.

---

## 3. Tonight, in plain English

Six parallel teams patched the old machine. One team built the new one.

| What landed | What it actually is | Does a parent see it? |
|---|---|---|
| Clue door (PR #9) | If we are not sure which kid, leave the name blank. Hide some adult/junk. | Not until you flip flags |
| Program-setup fold | Glue "download the app / sign in / use the app" into one card | Not until you flip |
| Duplicate collapse | Glue the same chess tournament listed 4 times into one row | Not until you flip |
| Provenance floor | After AI dies, hide rows that cannot prove they belong to this family | Not until you flip |
| Truth-list text | Make the plain-text part of the email match the HTML | Not until you flip |
| AI-outage guard | Don't treat "the AI call failed" as "all clear" | Not until you flip |
| Retro cleanup | Admin tool to hide the Aug 12 outage junk (U-Haul quotes as kid events) | Admin only |
| **One-shot digest** | **One Claude call over the raw inbox. 60-line prompt.** | **Admin preview only. Not run yet.** |

The first seven are more immune system. They are careful. They are not
stupid. They also do not produce the product.

The eighth is the product.

The row-context charter (PR #10) said the quiet true thing: *the system is
well defended against being wrong and has no mechanism for being right.*
Tonight's folds and floors are more defense. Claude reading the inbox is
the mechanism for being right.

---

## 4. Why months of Claude Code made it worse

Picture a smart friend reading your mail. She looks at the whole pile. She
knows Louie is at Ramapo, Charlie and Eddie are at Takajo, nobody goes to
NORY. She sees "Register Charlie and/or Louie…" and does not write Eddie
on it. She sees a mayoral candidate mixer and skips it. She sees the same
chess tournament four times and writes it once.

That is one job. One brain. One pass.

What we built instead:

```
Gmail
  → 6+ scanner tiers (keep / drop this email)
  → 12,000-line per-email extractor
  → ~8 "promoters" that stick a kid name on after the model spoke
  → clue door that tries to un-stick the name
  → persist + 3 stages of dedup
  → judge layer (July: ~28k model calls, ~two-thirds of the AI bill)
  → B4 / B4.5 / B4.6 / B4.7 hide-passes (org, camp, civic, provenance)
  → render: folds, duplicate collapse, pill logic, subject voice
  → email
```

Each box was a reasonable answer to one incident. Together they are a
committee that cannot agree.

Proof, from the writer table shipped last night
(`docs/PIPELINE_PRECEDENCE.md`): **more than 30 functions** can invent a
kid, blank a kid, hide a row, or change a date. The last writer is not
Claude. It is a pill function that still turns a blank into "Family"
unless another flag is on.

So of course Eddie lands on Charlie's Sawyer form. A promoter guessed
from the school domain. Later passes can hide junk, fold duplicates, and
blank pills — they cannot go back and *read the sentence*.

That is the disease. Adding `DUPLICATE_COLLAPSE_ENABLED` treats the
symptom (four chess rows). It does not give anyone a brain that would
have written one.

---

## 5. What Meg actually got (the quality bar)

From last week's delivered mail, not a simulation:

- **"Register Charlie and/or Louie…" labelled Eddie.** All 7 days. The
  title names the kids. The pipeline ignored the title and used the
  school.
- **NORY camp weeks in Today.** None of her kids go to NORY. Subject
  lines even led with NORY.
- **Adult rows with a kid pill:** rooftop bar, restaurant, mayoral
  candidate — on Eddie.
- **Charlie almost never has a lower-school row of his own.** Coverage
  is not "the family." It is "whoever the promoters could pin."
- Becky: fencing camp unlabeled for 7 days; stale June tennis dates
  sitting under Today in August; truncated titles; overflow hiding the
  real list.

A person with Claude and those two inboxes would not make these mistakes.
The model is not the problem. The assembly line is.

---

## 6. The architecture (three boxes)

Keep the product. Replace the committee.

```
┌─────────────────────────────────────────────────────────┐
│ 1. COLLECT                                              │
│    Gmail fetch. Cheap "is this even kid-adjacent?"      │
│    Follow links and PDFs (link_fetcher — this stays).   │
│    SMS / save@ always in.                               │
│    Attach: roster, what she already dismissed,          │
│    open to-dos we already know about.                   │
└──────────────────────────┬──────────────────────────────┘
                           │  a bag of documents + memory
┌──────────────────────────▼──────────────────────────────┐
│ 2. BRIEF  ← this is the product                         │
│    ONE Claude call over the whole bag.                  │
│    Short prompt (~60 lines, already in oneshot_digest). │
│    Output: events + to-dos, with kid / date / source.   │
│    After: two dumb checks, not a rule tower —           │
│      • date must appear in the source text, or no date  │
│      • an open to-do we already had cannot vanish       │
└──────────────────────────┬──────────────────────────────┘
                           │  structured briefing
┌──────────────────────────▼──────────────────────────────┐
│ 3. PRODUCT                                              │
│    Same email template. Same buttons. Same calendar.    │
│    Same Hidden footer. Same scheduler. Same SMS.        │
│    Dismissals persist so they stay gone tomorrow.       │
└─────────────────────────────────────────────────────────┘
```

### What we keep (earned, do not rebuild)

- Gmail OAuth, household, billing, send, scheduler
- `link_fetcher.py` — camp what-to-bring lives behind a PDF. Radar died
  because it skipped this. The new reader **must be fed those bytes.**
- User-submitted path (text a photo, forward to save@)
- Dismissal memory, Hidden footer, calendar add, co-parent
- The v2 email template (cream, pills, buttons) — Claude fills it; we
  do not redesign the letterhead
- The delivered-mail grader (`resend_grader.py`) as the **scoreboard**,
  not as a third extraction engine

### What we stop using as the brain

- The 12,000-line per-email extraction prompt
- The promoter tower (school / sender / activity / camp fan-out sticking
  names on after the model spoke)
- The B4.x hide stack as the way we decide "is this her family"
- The judge layer as the way we decide "is this a real item"
- Render-time folds as the way we decide "is this one thing or four"

Those can stay on disk during shadow. They do not get more flags. After
cutover they get deleted, not wrapped.

### Two dumb checks after the one call (the whole "rule tower")

1. **Grounding.** If the briefing printed a date, that date's digits have
   to appear in the source email (or the linked PDF). No span → the row
   still shows, undated. This is the Ramapo phantom-date lesson, as one
   check, not five date flags.
2. **Conservation.** If we already had an open to-do (permission slip,
   unpaid camp balance) and the new call forgot it, we keep it. Claude
   may not silently lose something she already knew. This is the cardinal
   sin, as one check.

That is it. Kid names, junk, duplicates, "is this NORY ours?" are
**Claude's job**, because they are judgment, and we already pay Claude.

---

## 7. Why the last rebuilds failed (so this one doesn't)

We have tried "just use the model" three times. All three missed a
different piece. This plan keeps those pieces.

| Attempt | When | Why it didn't become the product |
|---|---|---|
| Holistic briefing (`generate_holistic_briefing`) | May 2026 | It asked Claude to compose from the **already-wrong stored rows**, not from raw mail. Garbage in. Paused May 31. |
| Radar engine | June 2026 | Cleanup was nicer. **Substance was worse** — it never called `link_fetcher`, so the camp PDF (bus time, what to bring) was invisible. Founder paused it June 21 for that reason. Correct call. |
| "Live is the engine" | June 21 → now | We ported Radar's polish onto live, then spent two months adding flags. Flag count 209 → 218. Digests still have Eddie on Charlie's form. |
| Tonight's oneshot | Aug 14 | **First version that reads raw mail with a short prompt.** Not run. That is the only unfinished experiment that matches the quality bar. |

Rules so we don't repeat June:

1. **Feed the call the PDF.** `link_fetcher` output goes into the bag.
   If oneshot loses to live on "what to bring," that is a missing input,
   not a reason to rebuild the committee.
2. **Do not treat the current event store as truth.** The one-shot reads
   mail. Open to-dos are *memory to conserve*, not the briefing itself.
3. **When the model is wrong, add input or change the 60-line prompt.**
   Do not add a promoter. Do not add B4.8.
4. **Delete after cutover.** Dark flags that never flip are how we got
   218. The sunset is deletion, not "two clean weeks then maybe."
5. **One team, one branch.** Tonight's swarm is the process that
   manufactures flags. Stop it.

---

## 8. What people pay $240 a year for

Not 218 switches. Not "we hid the mayoral mixer recoverably."

They pay for a morning email that is as good as asking Claude, plus three
things Claude-in-a-tab does not do:

1. **It happens without asking.** 7am, every day, both parents.
2. **It remembers.** She dismissed the NORY catalog. It stays gone. She
   added Picture Day to the calendar. We don't nag it again.
3. **It follows the boring stuff.** The PDF behind the camp newsletter.
   The forwarded teacher thread. The photo she texted.

That is a product. Gmail cannot copy it. A prompt in a tab cannot copy
the memory or the alarm clock. The committee cannot copy the judgment.

Cost, for honesty: one Sonnet pass over ~120 emails is about $0.30–0.50
per household per day. The current judge layer alone was two-thirds of
the July AI bill. This is probably *cheaper*, not a luxury rebuild.

When AI is down (Aug 12): the old machine failed *open* and mailed U-Haul
quotes as kid events. The new one fails *closed* — send yesterday's
briefing, or send nothing with a quiet "we're catching up." Never invent
a child's day from a crashed classifier.

---

## 9. The sequence (yes/no gates, not a flag ladder)

No new env vars until Sitting 0 is a go. Live bytes do not move until
Sitting 2.

### Sitting 0 — the only experiment that matters (ops + you)

Raise the Anthropic spend cap. Deploy the oneshot that is already on
`main` (or wait for the next planned deploy — do not burn a midday
restart). Then:

```
/admin/oneshot-preview?key=…&user=meg's email&days=7&render=1&compare=1
/admin/oneshot-preview?key=…&user=becky's email&days=7&render=1&compare=1
```

You read both. Blind if you want. Three questions only:

1. Did it miss a real kid thing the old digest had?
2. Did it include junk / adult / unenrolled camp the old digest had?
3. Which one would you rather open tomorrow?

**Go** if 2 and 3 win and 1 is "nothing I'd panic about" (or a miss we
can see is a missing PDF, which Sitting 1 feeds in).
**No-go** if it drops real kid life. Then we add inputs, we do not
resurrect the committee.

Cap: a few dollars. The prototype already estimates ~$0.30–0.50 a run.

### Sitting 1 — feed it what Radar forgot (code, still admin-only)

If Sitting 0 is a go, the oneshot grows **inputs**, not rules:

- `link_fetcher` text for emails that are basically a link
- open to-dos + dismissed titles (memory)
- household roster the way a person would say it (names, schools,
  typed camps, grades)
- the two dumb checks (date span, conservation)

Still no customer send. Still the same 60-line-scale prompt. If the
prompt grows past ~100 lines of rules, we are rebuilding the swamp and
we stop.

### Sitting 2 — shadow on the three consented accounts

For one week, generate both briefings. Send the old one. Keep the new
one in admin. Grade both with the Resend grader we already have.
Scoreboard is the email she would have gotten, not a re-simulation.

### Sitting 3 — cut over extraction for consented, then fleet

The one-shot output lands in the **same tables** (`pending_events`,
`action_items`) so calendar / dismiss / SMS / Hidden footer keep
working. The renderer does not change. We are replacing the brain, not
the mailbox.

### Sitting 4 — delete the committee

Parser promoters, B4.x as quality, unused flags, the quality-fixer loop
that files a new guard per incident. Not "default OFF forever." Delete.

---

## 10. Freeze list (from this morning)

Until Sitting 0 has a founder read, do **not**:

- Flip `PROGRAM_SETUP_FOLD_ENABLED`, `DUPLICATE_COLLAPSE_ENABLED`,
  `PROVENANCE_FLOOR_ENABLED`, `TRUTH_LIST_TEXT_ENABLED`,
  `CLUE_ATTRIBUTION_ENABLED`, or the blank-pill family, *as the quality
  strategy.* They may be fine polish later. They are not the product.
- Start another parallel "digest quality" swarm.
- Add B4.8, a new scanner tier, or a 219th flag.
- Treat PR #10's α–ε ladder (more grader classes, then more render
  heuristics) as the path. Selection belongs in the one call.

Do:

- Raise the spend cap.
- Run Sitting 0.
- Keep CRM / Postgres on their own track. A briefing nobody trusts still
  does not get fixed by a reconnect email, and a reconnect email still
  does not get fixed by a new fold.

---

## 11. What "done" looks like

A parent can connect Gmail, and the next morning's email is what she'd
get if she pasted the week into Claude and said "what do I need to know
about my kids?" — plus memory, plus buttons, plus it arrived at 7am.

Meg's Sawyer row says Charlie and Louie. NORY is gone. The rooftop bar
is gone. The chess tournament is one row. Charlie has a life on the page
when the inbox had one.

We measure that on the mail Resend actually sent, once a week, on
accounts that said yes. If we cannot measure it, we say unmeasured. We
do not quote a proxy.

Until Sitting 0: production bytes unchanged by this document.
