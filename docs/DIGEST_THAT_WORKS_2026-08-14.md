# The digest that actually works

**Date:** 2026-08-14 (compressed timeline; founder agreed the deltas)
**Status:** 2.0 live engine ON for Alix + four friendlies (Jordan, Becky,
Samantha, Lauren). Rollback = unset `ONESHOT_DIGEST_ENABLED`.
**2026-08-15 addendum (this session):** the May 1 / 120-day-floor
signup scan now exists. First 2.0 morning per account also runs the
first-digest double-check once. Meg is still not on the live or
shadow list — her Hour 0 is still the unpaid wrong-kid bar.
**FORMAT BAR (founder, 2026-08-14 evening):** her 7am scheduled digest
is the right format, about 80% excellent. Frozen HTML:
`tests/fixtures/oneshot_2026_08_14/alix_7am.html` (Resend `fe79e8ed`).
Copy that. Do not redesign. Do not score against `alix_old_engine.txt`
(plaintext MIME puts to-dos first; the email she reads does not).
Do not cut her over until 2.0 matches that HTML.
**GRADE BAR (founder, 2026-08-25, after Erin Bone):** the letter is the
Resend **HTML**. Never the plain-text twin in the same send. Erin’s
Saturday text dump said “found 98 things”; the HTML she opened was
“Your daily briefing.” Rule: `.cursor/rules/grade-shipped-letters.mdc`.
**This file wins** for digest architecture. CRM and Postgres stay in
`docs/GO_FORWARD_2026-08.md`.

If a session wants to add another scanner filter, it is reading the wrong
doc.

---

## 1. Plain English

The digest got worse for an immediate reason and a deep one.

**Immediate:** August 12, 5pm Eastern, the Anthropic spend cap hit. Every
AI call failed for hours. The pipeline is built to fail *open* — if the
AI cannot answer, junk still goes through. Real customers got a U-Haul
quote, a newspaper salary article, a tech newsletter, and another
product's digest, as if those were kid events. New customers got that as
their first email.

**Deep:** the codebase stopped trusting Claude and tried to out-think it
with rules. Every wrong kid name became a new Python file. Four months of
that produced 218 flags (most never flipped), a 12,000-line parser, a
24,000-line renderer, and 31+ functions that can rewrite a kid's name,
hide a row, or change a date.

When you open Claude and ask "what do I need to know about my kids," you
get a good answer because Claude sees the pile at once. The pipeline
shreds each email into database rows, throws away the context, then 31
writers fight over the pieces. Rules cannot win that fight. Judgment is
not a rule.

**The product:** one Claude call writes the briefing. Code keeps memory,
delivery, and safety. Code does not edit content it disagrees with — if
the briefing is wrong, we fix the briefing call.

The prototype is live (`oneshot_digest.py`, `/admin/oneshot-preview`).
**Spend cap: raised (founder, 2026-08-14).** Live `/health` is `1964f7e`.
It has still never been *run* on a real inbox. That is Hour 0.

---

## 2. Tonight, reviewed

Good incident response. And more flags on the tower. Live as of `1964f7e`.

| Feature | Read |
|---|---|
| Retro cleanup of Aug 12 junk | Run it (dry-run → you look → execute) |
| Brownout guard (failed AI review ≠ PASS) | Flip. Honesty, not R&D |
| AI outage guard (defer mail instead of fail-open) | Flip. Same |
| Provenance floor | Emergency floor. Leave off |
| Truth-list text | Has holes. Leave off |
| Duplicate collapse | **Leave off** — twins vanish with no Hidden footer |
| Program-setup fold | Cosmetic. Leave off |
| **One-shot digest** | **The one that matters. Run it.** |

Tonight added ~7,500 lines, 8 flags, 0 retired. Then `6205152` added B4.8
after a freeze was named. Four of tonight's own commit messages say the
sunset is "when the one-shot architecture ships."

### Defects still true on live (do not block Hour 0)

1. **Family-noise widening is ON.** `844e879` + `FAMILY_NOISE_FILTER`
   default ON. `20th`–`99th birthday` can hide a grandparent's 70th.
   Gate it default-off on the next quiet deploy.
2. **Duplicate collapse is a silent hide.** Twins dropped from render,
   not in the Hidden footer. Leave the flag off.
3. **Folds restick kid names.** Duplicate collapse and program-setup
   fold run `_v2_fold_kid_union` and ignore `door_kid_source=blank`.
4. **Truth-list mode drops "Still pending"** from plain text (legacy
   `else` only).
5. Smaller: provenance floor strips generic school tokens;
   retro-cleanup timestamps are naive; flag docs say `retro_outage_junk`,
   code writes `retro_junk`.

---

## 3. Why the current codebase cannot do the job

Judgment is applied per email, then destroyed. 31 writers, no owner.
The model is called ~28,000 times a month to hide one row at a time.
Fail-open shipped the U-Haul quote. Each layer was a reasonable answer
to a real bug. The architecture manufactures the next one.

---

## 4. Digest 2.0 — the daily run

Code never edits content it disagrees with. If the briefing is wrong, we
change the briefing call (prompt, inputs, goldens), not a rewriter.

Per household, each morning:

1. **Gather.** New mail since the last digest (both parents). Lightly
   cleaned. **Attachments and linked PDFs extracted** (`link_fetcher` —
   load-bearing, not optional; Radar died because it skipped this).
   SMS / save@ always in. Cheap "is this even kid mail?" pre-filter
   stays for the signup deep scan (back to May 1, 120-day floor — see
   below) until cost is measured; daily 20–60 can skip it.
2. **Remember.** Compact block from the DB: roster · **yesterday's
   briefing as sent** (the email, not the junk tables) · dismissed /
   corrected items · open to-dos · **future-dated stored items even if
   they were not in yesterday's email** · **preference sentences** ·
   today's date and timezone.

   Two of these were proven load-bearing by the 2026-08-14 live read
   (see Hour 0 note in §5):

   - *Future-dated stored items.* Yesterday's sent email is not enough
     on its own: Lucie's Sept 2 gymnastics start (enrolled May 29,
     stored in `pending_events` since) was NOT in the Aug 13 sent
     email — it sat beyond the rendered horizon. Memory must carry
     future-dated stored rows and open to-dos from the store, with
     their source refs, or a September enrollment registered in May
     disappears the day we cut over. They are carried as candidate
     facts the model re-judges — not text it must repeat (that
     re-compose-the-junk-tables move is what killed the May rebuild;
     delta 5 still stands). The conservation net is the backstop
     either way.
   - *Preference sentences.* The founder's first live correction was
     "nanny stuff shouldn't be in there." In this architecture that
     becomes ONE stored sentence in the Remember block ("household
     staffing and childcare hiring are private — never in the
     digest"), honored every morning after. In the old architecture
     it would have been a new regex filter that eventually eats an
     email about the school's aftercare staff. Corrections become
     sentences, not code.
3. **Brief.** One Claude call. ~60 lines of rules. "You are this
   family's chief of staff. Here is the family, what you told her
   yesterday, what she's dismissed, and the new mail. Write today's
   briefing."
4. **Check.** One cheap second call: "Flag any line a parent would
   object to." Flags → Hidden footer, recoverably.
5. **Conserve (dumb, not judgment).** If an open to-do we already had
   is missing from the briefing, keep it. The model may not silently
   lose her homework. This is a net, not a rewriter of titles.
6. **Persist.** Thin layer into the **existing** `pending_events` /
   `action_items` tables so Dismiss, Hidden footer, calendar, SMS, and
   the grader keep working.
7. **Render.** Fonts and buttons. Not truth. No render-time kid/date
   mutation on the oneshot path.

   **The customer-facing format does not change (founder, 2026-08-14:
   "the format of the Digest should be the same as the existing one.
   People know it and like it.").** The oneshot emits the pipeline's
   exact `parsed_data` shape and renders through the SAME v2 template:
   same Today / Tomorrow / Coming Up sections, same kid pills, same
   Hidden footer, same subject voice. Digest 2.0 is a brain swap, not
   a redesign. A session that wants to change the layout is reading
   the wrong doc — that is a separate founder decision, not part of
   this cutover.

   **Founder bar, her own Aug 14 digest (old engine, still live):**
   the school/camp/program is clearly named on the row; Calendar /
   See email / Hide are the right buttons; the to-do list looks
   pretty good. 2.0 must keep all three. Org names come from
   `source_sender` into the existing renderer prefix, not a new
   layout. Hide needs a persisted row (live path). Shadows can show
   Calendar + See email without writing to their account.
8. **Fail safe.** AI down → **nothing ships.** Honest "delayed" note +
   founder alert.

### The signup deep scan (one-time, founder amendment 2026-08-14)

A fixed 30-day look-back at signup is wrong, and so is any fixed
window: a family signs up in December, but Lucie's September
gymnastics was enrolled in **May**, Jack's fall baseball in **May**,
school forms in **July**. Most of a school year's enrollments land
May–September. Even 120 days back from December misses May.

**Rule: the one-time signup scan reaches back to the most recent
May 1, with a 120-day minimum.**

- December signup → back to May 1 (~7 months): catches the whole
  May–Sept registration season.
- June signup → the 120-day floor (~February): catches the Dec–Mar
  summer-camp booking season.
- March signup → back to *last* May 1: catches the school year's
  enrollments AND the current camp-booking season.

Cost is tamed by two tiers, not by shrinking the window: the recent
~30 days go through in full fidelity; older mail passes an
enrollment-oriented pre-filter first (registration/confirmation/
schedule shapes, known activity platforms — iClassPro, LeagueApps,
CampMinder, TeamSnap, school portals). A June newsletter is dead by
December; a June enrollment confirmation with a future date is
exactly what the scan exists to find. Survivors go to the model in
chunks with one merge call. Estimated one-time cost: ~$2–5 per
signup — acquisition cost against a $240/year subscription, and it is
the difference between a first digest that already knows the family
and one that starts blind.

Existing customers get the same sweep **once at cutover** (their
stored items already cover most of it; the sweep back-fills what the
old scanner dropped). **Shipped 2026-08-15 for the live 2.0
allowlist.** Daily 2.0 is still a 2-day mail window; this sweep is
one-time, background, claim-guarded (`oneshot-may1:<user>:v1`), and
does not hold the morning send. Two tiers: last 30 days in full;
older mail only if it looks like a registration/confirmation. Chunks
of 40, greedy union, then `run_check` plus the first-digest reviewer
on the pile. Persist into existing tables so Remember sees fall
enrollments tomorrow. Admin:
`/admin/oneshot-deep-scan?user=EMAIL|all&execute=1` (dry default;
`&force=1` retries a claimed user). Signup `run_initial_scan_for_user`
now defaults to the same May 1 / 120-day floor (was 30 days). Slow
job timeout 30 → 90 min so the watchdog does not kill a still-running
sweep.

The first live 2.0 send also runs the first-digest double-check once
(`oneshot-first-check:<user>:v1`) on top of the cheap check call.
Hide verdicts recoverably hide the row. The send is not held. A
flagged first morning emails the founder. Rollback still cannot
unsend an email that already landed.

**Still not done, named so we do not pretend:** Meg has never been
shadowed. Capture parity is still a net (Remember + conserve), not a
score (`SCAN_DISPOSITIONS` / `RENDER_MANIFEST` are 1.0-scanner
instruments and do not watch this path). Friendlies have not been
told. A sent briefing cannot be recalled.

### Five deltas that are the plan, not footnotes

These are the disagreements with the first Digest 2.0 draft. Founder
agreed. They are load-bearing.

| # | Delta | Why it is not optional |
|---|---|---|
| 1 | **`link_fetcher` in Gather** | Last rebuild looked nicer and was worse because the camp PDF never reached the model. |
| 2 | **Cheap pre-filter until signup-scan cost is measured** | Daily 20–60 can go straight to Claude. A 30-day / 480-email scan cannot, until we have a receipt. |
| 3 | **Conservation net** | Open permission slip cannot vanish because today's call forgot it. Cardinal sin. Small code. Do not skip for speed. |
| 4 | **Hour 0 is a look, not the live engine** | Today's preview has no memory. Cutting an account over on Hour 0 quality without wiring Remember + Conserve re-shows dismissed junk and drops open to-dos. |
| 5 | **Yesterday's *sent email* is memory. The junk tables are not.** | May holistic failed by asking Claude to compose from already-wrong stored rows. |

### Why the last rebuilds failed

| Attempt | Why it didn't become the product |
|---|---|
| Holistic briefing (May) | Composed from the already-wrong stored rows. Paused May 31. |
| Radar (June) | Never called `link_fetcher`. Paused June 21. Correct call. |
| "Live is the engine" | Two more months of flags. Eddie still on Charlie's Sawyer form. |
| Tonight's oneshot | First version that reads raw mail. Not run. Hour 0. |

When the model is wrong: add input or edit the 60-line prompt. Never a
promoter. Delete after cutover. One team, one branch.

### Cost

Daily incremental: brief ≈ $0.06–0.12; check ≈ $0.02–0.04 → about $3–5
per household per month. Replaces the judge layer. Signup deep
scan (back to May 1, 120-day floor, two-tier) ~$2-5 once. Hour 0 preview ~$0.30–0.50.

### What gets deleted / what stays

After cutover: parser prompt + promoters, judge-as-quality, B4.x as
digest-path logic, render-time mutation, most of the 218 flags.
Scanner *tier stack* deletes after the pre-filter measurement.

Stays: Gmail + `link_fetcher`, scheduler, household, billing, CRM,
Resend, dashboard, Hidden footer, SMS, delivered-mail grader.

---

## 5. Compressed timeline — yes, with one brake

Claude's compressed calendar is right for **your** inbox and the
friendlies. It is too fast for **fleet**. The U-Haul bar is on the
floor (don't ship junk). The Meg bar is not (don't pin Eddie on
Charlie's Sawyer form). We trade the two-week graded shadow for speed
on consented accounts. We do not trade Meg.

Every step reverses per-account with one flag.

### Hour 0 — today

Run the preview that already exists. You, Meg, Becky. Same day. Not
just you — friendlies-by-day-3 is only honest if you saw their Hour 0
too.

```
/admin/oneshot-preview?key=…&user=alixgrosbard@gmail.com&days=7&render=1&compare=1
```

Three questions: did it miss a real kid thing; did it include junk the
old one had; which would you open tomorrow?

**A manual Hour-0-equivalent already ran (2026-08-14).** Claude read
the founder's real inbox (~200 emails, 7 days) through the Gmail
connector and wrote the briefing by hand — same rules as the oneshot
prompt. Founder read it live. Results: zero junk; found real items the
window contained (camp-gratuity deadline, welcome picnic, religious
school registration, first-day-of-school, the Sept 8 Wednesday-3:30
double-booking across both kids' activities); and produced exactly two
founder corrections, both of which are now §4 Remember requirements —
no nanny/staffing content (preference sentence), and the missed
May-registered September activities (future-dated stored items).
The judgment bar is met; the memory wiring is the whole remaining gap.
This does not replace running the real endpoint on Meg and Becky —
their inboxes are the hard cases.

If it loses on substance that lives in a PDF, that is a Gather miss
(delta 1), not a reason to rebuild the committee.

Old pipeline keeps sending everyone until you flip a person.

### Day 1–3 — wire the cutover, then you go live

Not a new engine. A switch in `run_digest_for_user`:

- Per-account flag / allowlist (`ONESHOT_DIGEST_ENABLED` or a
  three-email frozenset). Default off. Instant rollback = unset.
- Gather includes `link_fetcher` bytes.
- Prompt includes roster, dismissed titles, yesterday's **sent**
  briefing, open to-dos.
- One brief call + one check call.
- Conservation net before persist.
- Persist into existing rows so Dismiss / Hidden / calendar / SMS
  keep working.
- Fail closed: AI down → no send, founder alert.
- Oneshot path does **not** run the promoter tower, B4.x quality
  stack, or render-time kid mutation.

Your account goes live **when you like Hour 0 and this wiring exists.**
Hour 0 itself is not the morning send. First real send can be the
same day the wiring deploys, if you say go.

### Day 3–7 — friendlies

Meg, Frances, Becky — **only if their Hour 0 (or a Day-2 memory
preview) looked good.** Each send gets the check call. Per-account
instant rollback. Old pipeline still runs for everyone else.

If Meg's Hour 0 still says Eddie on Charlie's form, she does not
cut over. We edit the prompt. We do not add a promoter.

### Week 2 — not automatic fleet

Consented accounts + anyone you name. Spot-grade the real sends +
your eyes. That is the safety we are trading for the two-week shadow,
and it is enough **on this set**.

Fleet (everybody else) is **not** a calendar date. It is: three hard
accounts have had a few clean real mornings, wrong-kid is not back,
junk is not back. Could be day 10. Could be day 21. Unset one flag
and they are on the old machine again.

Then demolition: delete the tower. Each deletion PR gated on the
number staying flat.

### Can we go faster than Claude's calendar?

**Your inbox: yes. Fleet: no.**

The speed-up is parallel work, not skipped safety.

- **Hour 0 is already as fast as it gets.** The URL exists. Run you +
  Meg + Becky today. Do not wait for a new build.
- **Start the Day 1–3 wiring today, while Hour 0 is running.** Do not
  wait for you to finish looking before the switch is coded. If Hour 0
  looks good, your first real 2.0 send can be the next morning after
  that wiring deploys — that can be tomorrow, not day 3.
- **"Live as soon as you like Hour 0" is the trap.** Hour 0 has no
  memory. Liking the preview is the go/no-go. The morning send waits
  for Remember + Conserve + persist + fail-closed. That is hours of
  wiring, not weeks. Skipping it is how Radar shipped and paused.
- **Friendlies this week** only if *their* Hour 0 looked good. Same
  switch. Instant rollback.
- **Week-2 fleet is not a date we can beat, because it is not a date.**
  The U-Haul bar is on the floor (don't ship junk). The Meg bar is not
  (don't pin Eddie on Charlie's Sawyer form). Consented accounts can
  move as soon as those mornings are clean. Everybody else waits for
  that, whether that is day 10 or day 21.

### What we are not speeding up

- Conservation net. One afternoon. Skipping it is how a permission
  slip vanishes on her first 2.0 morning.
- `link_fetcher` in Gather. Same.
- Meg/Becky Hour 0 before *their* cutover.
- Fleet before those mornings are clean.

---

## 5b. Execution order — founder GO, 2026-08-14 (Cursor executes)

The founder said go. The plan above is final (May-1-anchored deep
scan rule accepted). Build order:

### 1. The founder's digest first

Wire the Day 1–3 switch exactly as §5 specifies (per-account
allowlist, Remember block per §4 including future-dated stored items
and preference sentences, conservation net, persist into existing
tables, fail-closed, no promoter tower / B4.x / render-time mutation
on this path). First stored preference sentence for her account:
household staffing / childcare hiring never appears in the digest
(founder, 2026-08-14). Her account flips to the live morning send
when she says go after reading her Hour 0 / shadow output.

### 2. Shadow duplicates for four friendlies — deliverable to the
founder ONLY

Founder instruction, verbatim intent: run Digest 2.0 duplicates for
**jpkafenbaum@gmail.com, beckykatzdavis@gmail.com,
samanthasrappaport@gmail.com, lcfreeman@gmail.com** (the account is
`samanthasrappaport`, not `samantharappaport`) **that only send to Alix**, while
those four customers keep receiving their usual pipeline digests,
completely untouched.

Hard rules for the shadow run:

- **Delivery:** the 2.0 version goes to `alixgrosbard@gmail.com` and
  NOWHERE else. Subject must be unmistakably a shadow, e.g.
  `[2.0 shadow — beckykatzdavis] <normal subject voice>`, so it can
  never be confused with her own digest or theirs.
- **Zero customer-visible change:** their real pipeline digest sends
  exactly as today, same schedule, same content. The shadow run must
  not delay, alter, or replace it.
- **Read-only against their data:** the shadow generation reads their
  mail window and their stored items but **persists NOTHING** to
  their `pending_events` / `action_items` / dismissals — no shadow
  rows, no dedup pollution, no processed_emails writes. Log the run
  and its cost; store the rendered HTML somewhere admin-visible if
  useful, but their customer-facing state is untouchable.
- **Same template** (the format is pinned in §4.7): the shadow renders
  through the real v2 renderer so Alix compares like with like —
  identical layout, different brain.
- **Timing:** generate at (or shortly after) each friendly's normal
  digest hour so the comparison is same-morning, same-window. If
  `DIGESTS_PAUSED` skips their real send, the shadow still fires
  (pause-skip path). Admin recovery:
  `/admin/oneshot-shadows` (disk backups) and
  `/admin/oneshot-shadows/run?user=EMAIL&execute=1` (founder-only,
  persist=False, does not wait on their send). Optional
  `&model=claude-sonnet-5` trials a labeled copy on that model only;
  live 7am stays on `config.yaml` (`claude-sonnet-4-6`). Unknown ids
  400. Subject is `[2.0 shadow — local · sonnet-5]` so the two
  Jordans are distinguishable.
- **Cost:** ~4 × $0.10–0.50/day. Log per-run spend under a dedicated
  caller name so it is separable in `claude_calls`.

These four are the founder's named friendlies; shadows go only to the
founder (who already receives their digest content in QA reports).
If any of the four asks to opt out, drop them from the list, no
questions.

### 3. What Alix reads for the go/no-go

For each shadow morning: did 2.0 miss a real kid item their real
digest had (memory or Gather gap — fix inputs); did 2.0 carry junk
their real digest also carried (both brains fail — fine, note it);
did 2.0 drop junk their real digest showed (the win); wrong-kid
claims (the Meg bar — a prompt fix, never a promoter). When a
friendly's shadows read clean for a few mornings, that friendly is a
cutover candidate per §5 Day 3–7 — still the founder's call,
per-account.

---

## 6. Why people pay $240

A tab does not have memory, continuity, 7am to both parents, a Hidden
footer, or a daily check over the whole page. That's the subscription.
The extraction rules never were.

---

## 7. Your decisions

1. ~~Raise the spend cap.~~ **Done.** 2026-08-14.
2. **Hour 0 today.** Open the oneshot on you, then Meg, then Becky.
   Say which you'd rather get tomorrow.
3. **Wiring starts today, in parallel with Hour 0.** Your inbox goes
   live when you like what you see *and* memory is in — that can be
   the next morning, not day 3, if Hour 0 is a yes.
4. **Friendlies Day 3–7** only after their Hour 0 looks good. Not a
   blanket yes.
5. **Fleet is not Week 2 by default.** You call it after clean
   mornings on the hard accounts.
6. Hard freeze on new old-pipeline rules while this ships. Incident
   response only. (`6205152` already slipped.)
7. Retro-cleanup execute + honesty floors: yes, in parallel, do not
   block Hour 0. Leave duplicate-collapse / folds / truth-list off.

---

## 8. Risks, honestly

Hour 0 has never produced a result. If capture parity fails, we stop.

Hour 0 has no memory. Liking it is necessary, not sufficient, for a
live send.

Compressed calendar means fewer graded shadow days. We are betting
the current pipeline is the worse risk. True for junk. Only true for
wrong-kid if Meg's Hour 0 is actually good.

Long windows still need chunk-and-merge. The signup deep scan (back to
May 1, 120-day floor) **ships with the friendlies cutover** (2026-08-15).
Daily send stays 2 days of new mail. The sweep is background, once.

A live send is irreversible. Unset the flag and they get 1.0 tomorrow.
It does not pull this morning's email out of their inbox. Watch the
first morning. Per-person off: `ONESHOT_DIGEST_ACCOUNTS` can narrow
the five.

API down → no digest today. Correct trade.

The last four plans were also confident. This one deletes on a
schedule, reverses per-account, and is killed by one Hour 0 read.

---

## 9. What happens now (2026-08-15)

This is the plan, in order. Not a date for fleet.

1. **Tonight / next deploy.** Code for May 1 sweep + first-send
   double-check lands. Push does not go live (`autoDeploy: false`).
   Manual Deploy when you say.
2. **Right after that deploy, before 7am.** Hit
   `/admin/oneshot-deep-scan?user=all&execute=1` so the five live
   accounts get their May registrations into the store *before*
   Sunday's briefing. The morning job will also spawn the sweep if
   this step is missed; it just might finish after 7am.
3. **Sunday morning.** Those five get a real 2.0 briefing (2-day mail
   + Remember + one double-check). You read yours. You watch theirs.
   Wrong kid or a dropped permission slip → unset
   `ONESHOT_DIGEST_ENABLED` (or narrow `ONESHOT_DIGEST_ACCOUNTS`).
4. **Not Sunday.** Meg still needs Hour 0 / a shadow to you before
   she is a cutover candidate. Do not add her to live from this
   change. Signup deep scan for *new* customers uses May 1 starting
   with this deploy.
5. **Fleet** is still not a date. Three hard accounts, clean
   mornings, Meg's wrong-kid bar, then you call it.

---

## 10. Getting everyone else onto 2.0 (2026-08-19)

This runs on its own. Target: the whole fleet by **2 September 2026**,
unless a quality check says stop.

The cutover is `oneshot_cutover.py` + `/admin/oneshot-cutover`.

1. **The big switch still wins.** Unset `ONESHOT_DIGEST_ENABLED` and
   nobody is on 2.0.
2. **Park beats everything.** `users.oneshot_blocked_at` keeps one
   family on the old briefing even if they were a friendly or the
   fleet flag is on.
3. **Promote is a database write.** `users.oneshot_live_at` puts a
   family on 2.0 with no deploy. The May 1 sweep spawns when they move.
4. **Grade before auto-move.** A 2.0 copy is scored against still-true
   named-kid items (existing families) or a real 1.0 parse of the same
   mail (new families). Dropping Lucie's gymnastics is a fail — 1.0 is
   clearly better, they stay. Dropping camp photos is not. A wrong-kid
   finding is a hold. Existing families auto-move only on pass (2.0 at
   least as good). New families auto-move unless 1.0 is clearly better.
5. **Daily waves, no click.** 05:00 UTC (quiet window). Quota is
   `ceil(remaining / days until 2 Sep)`, min 1, cap 12. A hold/fail
   is skipped for 2 days so one stuck family cannot freeze the line.
   Kill with `ONESHOT_CUTOVER_WAVES_ENABLED=0`. If ≥40% of a wave of
   3+ fail, the job **halts** and stays halted until
   `/admin/oneshot-cutover?unhalt=1&execute=1`. A missing read is
   inconclusive, not a pass.
6. **New signups dual-render.** First digest writes 1.0 and 2.0 in the
   background. They start on 2.0 unless 1.0 is clearly better. Kill
   with `ONESHOT_NEW_SIGNUPS_ENABLED=0`.
7. **A plain email every day.** Who moved, why, when. Whether 2.0 beat
   1.0 on real mail (and that 2.0 is one look at the inbox, not a pile
   of filters). Sent even on a 0-move day.
8. **Fleet last.** `ONESHOT_FLEET_ENABLED` is everyone left except
   parked, with no per-person grade. Do not flip this to skip the
   2-week path.

Per-person undo does not pull this morning's email out of their
inbox. It changes tomorrow.

