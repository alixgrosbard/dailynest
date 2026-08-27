# Grades — held 7am letters, 2026-08-27

Live: `8c4418f8`. Checker evidence **on**. Quote-verify **off**. Uncertain-class **off**. A sibling set the live pause on at 2:11am ET after Ben's letter. Claude's `KEEP 7AM` for Ben was already on this PR. After Courtney's preview saved we set the pause back to **off**. Confirmed on `/admin/flags`: pause off. Site healthy on the same commit.

**Live 7am did send.** Site still `8c4418f8`. Emily Silnicki got a real letter (Resend `9a283be6`, delivered 7:14am ET). Overnight preview fail-closed once; the live send did not. This file started ~1:05am ET before the wave. Last night's 7pm wave is not a 7am evidence test.

**Method limit (Claude post-wave, comment 5438512364, confirmed here on Resend HTML):** a held preview can be *worse* than the letter that shipped. zrousou's overnight file had TeamSnap only in the grey inbox line. The letter she received (`92dee1e2`, 7:06am ET) has a real row: *Download TeamSnap ONE and accept the invite for Elias*, Karina in the detail, Open on the source email. Same inbox, same code, different run. **A preview-only miss is not a delivered miss.** Confirming a defect means the Resend HTML.

The class is still real where the live HTML still has it: Jenna (`abb0bcce`) mentions Munsey Park first day only inside meal funds. No first-day row.

`persist=false` previews do **not** write Hidden-footer rows, so "Left out" on these files is not comparable to a real send. Compare titles to yesterday's **Resend HTML** instead.

Excerpt count from live logs: `[check-evidence]` only prints when the 40-row cap is hit. No cap line ≠ zero excerpts and ≠ excerpts landed. **Unmeasured on this run.** The always-on counter lives on Claude's review branch. The A/B helper with excerpt-counting (`shadow_flag_ab.py`) **is on this PR**. It is **not on live**. Do not deploy this branch overnight.

Claude Code on this PR: **19 graded, 19 `KEEP 7AM`, no holds.** Morning summary (comment 5435927596): send the 7am wave. Last five (comments crossed; already KEEP): [erica](https://github.com/alixgrosbard/dailynest/pull/181#issuecomment-5435536182), [heather](https://github.com/alixgrosbard/dailynest/pull/181#issuecomment-5435616477), [jenna](https://github.com/alixgrosbard/dailynest/pull/181#issuecomment-5435701545), [mark](https://github.com/alixgrosbard/dailynest/pull/181#issuecomment-5435833785), [zrousou](https://github.com/alixgrosbard/dailynest/pull/181#issuecomment-5435920341). Silnicki first attempt was `NO VERDICT` on the 200-byte fail stub; retry is KEEP. We are not treating the sibling pause as the call. Pause is off.

**Roster is done.** All 19 of tonight's 7am letters are in `letters/` and graded here. Last file 3:34am ET (`zrousou`). Nothing emailed. Do not start another preview. Do not merge this as a product change. Do not deploy this branch. 7am at 11:00 UTC will send unless someone else pauses.

## Live Alix letter vs the three screenshots (8:00am ET, 2026-08-27)

Graded **Resend HTML** only (`df73786c`, to `alixgrosbard@gmail.com`, subject *Lucie has Theme Day today*, sent 7:09am ET, status clicked). Co-parents got the same subject. Site `/health` `8c4418f8`. Whole-school floor **on**. Times-keep **on** (including the honest picnic pin). Camp last-day guard **off** (watching only). Do not grade the plain-text dump in the same Resend payload — it lists picture day, harvest festival, and extra to-dos the HTML never showed.

### 1. Whole-school attribution — improved

- **First day of school** (Thu Sep 10): **Jack · Lucie**, not Lucie alone. Detail: "First day of the 2026–27 school year." The word **Family** is not on this row; both kids are. Closures (Yom Kippur, Indigenous Peoples' Day) do say **Family**.
- Logs at send time: `[shared-school-floor] pill 'Lucie' -> Family (sibling shares that school)` many times during her render.
- Picnic (Tue Sep 8) is also **Jack · Lucie**. Pre-K Orientation (Wed Sep 9) is **Lucie only** — Pre-K is hers; that is not a whole-school miss.
- Picture day / curriculum night / back-to-school night: **not in this HTML** (22 visible rows + "+4 more coming up"; those titles are 0). Unmeasured for those rows.
- **Side effect landed:** Lucie's Pre-K Transition, Whole Group (8:45–11:00 AM) · 8:45 am is its **own row** on Thu Sep 10 (Lucie). Yesterday it was deleted. Still there this morning. (Same stored id as first-day in the HTML links — parent still sees two rows.)

### 2. Made-up camp last day — gone, not still showing

Timer expected *Ramapo Country Day Camp: last day* to **still** show Friday Sep 4 because the guard is off. **HTML has 0 "last day".** Fri Sep 4 is the parent photo-ID form (Jack · Lucie). Ramapo appears only as Theme Day today (Lucie).

Guard confirmed **off** on `/admin/flags`. `[camp-milestone] SHADOW …` line: **none** on this run. That print only fires when there is at least one last-day candidate. Writer never put the row in the brief (`[oneshot] brief events=24 … uid=f6c53b4b` at 11:08 UTC), so there was nothing to watch. Overnight held file already had it gone. Right for her letter. **Do not credit the off guard.** Shadow counts for this row: unmeasured (candidates=0, no line). Neighbor log at 11:09:02 UTC: `[roundup-source] SHADOW … would_undate=0 titles=[]`.

### 3. Missing times — times-keep was live; picnic and orientation still have no clock

`e56fe222` / `c62dff9d` are in live `8c4418f8`. This is **measured**, not unmeasured.

- Picnic Tue Sep 8: "ECFS Link Family welcome picnic." **No** 5–6:30pm. **No** Sheep Meadow. The honest pin said the picnic stays blank — that is what she got.
- Pre-K Orientation Wed Sep 9: "Orientation for Pre-K parents on Wednesday, September 9th." **No 9am** on the row. Future Stars today/tomorrow do have · 9 am. The pin said orientation gets 9am; this letter does not.

### Mechanical (`letter_grader`, roster Jack / Lucie)

fails **3**, warns **0**, rows **22**.

- `duplicate_rows` Future Stars Basketball Camp 9 am today vs tomorrow — **false positive** (two days, two ids).
- `duplicate_rows` Pre-K Transition Whole Group 8:45 am — **false positive** (separate days; same class as overnight).
- `repeat_row_id` first day of school and Sep 10 Pre-K Transition share one saved id — plumbing, not a parent-facing miss. Both rows rendered.

Subject matches Theme Day. One thing: Theme Day. Receipt: We read 101 emails. 3 need you. No Left-out footer. Checker on her live run: findings=10, applied hide=5 fold=3 relabel=1.

Claude does **not** have yesterday's Resend HTML. Their last-five notes check whether a thing is absent from **today's** letter. Day-over-day comparisons in this file are ours (Resend HTML IDs in each family). They are reporting absence, not endorsing the comparison.

**Preheader vs body (Claude, confirmed):** the grey inbox line is the model's leftover `summary`, cut to 120 characters, written **before** hides/folds. The existing "don't preview a today claim" guard only blanks if the summary says today/tonight. Ben (tomorrow / Week 11), Blair (Sep 4 health forms), Courtney (yesterday's Adventure Day), Danielle Aaron (Packer+ after-school forms), and **zrousou (TeamSnap / Karina)** all sail past it. `HIDE_AUTHORITY_ENABLED` is **on** in prod — it only swaps the *today* headline onto survivors, so an empty Today section still falls through to that summary. `TRUTH_LIST_TEXT_ENABLED` is **off**. We are not flipping it overnight. We are not building a fourth mechanism.

**Store-floor ratchet (Claude, 1:55am ET, confirmed):** junk that ships once is saved as an open item. Next morning, conserve re-adds it and the adult / marketing floors skip anything `_from_store` or `_conserved`. `ONESHOT_ADULT_ONLY_FLOOR` is **on** in prod (`/admin/flags`). That is why Ashley D's PlacePartner Parks shift is still the whole Today section, why Meg's Nordy Club came back after a marketing hide, and why Ashley Russo's DRESSES alt-text and Allison's CSS `RSVP now` row will not die. We are not changing conserve overnight. That is Alix's call.

**See-email tokens in git history:** HEAD is stripped. Older SHAs on this branch still have the blobs. Rotating `SECRET_KEY` is the only thing that invalidates them, and it signs every customer out and restarts the box. We are **not** rotating it while she is asleep.

**Claude's morning three (comment 5435927596) — not overnight, not a hold:**

1. **Writer wobble.** Schiller previewed twice 8 minutes apart, nothing changed: 16 vs 15 rows, only 12 titles in common. Each version had a real registration to-do the other never wrote. 2.0 writer is at the model's default randomness. Nobody chose that on purpose.
2. **“Setup steps” burying the important thing.** Three families got a to-do titled literally “Setup steps.” On zrousou, unpaid urgent care + missing immunization hide under those two words. Same letter subject **“Your day's clear”** over an unpaid medical bill: `digest_sender.py` only suppresses that line for a to-do **dated today**; hers are all undated.
3. **Dates dropping off the nearest things.** Mark: football Games 1 and 2 undated, Games 6 and 7 (seven weeks out) have exact dates. Medical imaging has a time (10:45 am) and no day. Subject leads on a 10th–12th grade orientation pinned to a 9th grader whose own description says Class of 2030; a library challenge asserts “Grades 2–5 (Jay's eligible age band)” about the same 9th grader.

Cherry-picks **on this PR** (still do **not** deploy): grader stub `67c79064` (a failed build must not grade as clean — Silnicki's 200-byte stub now fails) and thread-local A/B `62f78638` (the A/B no longer writes `os.environ`). Markup-in-title check stays on Claude's branch. Not the junk-floor switch. Not fail-closed alerts (an env save restarts the box).

**CI red on this PR is main's red.** Five pytest failures on `20dff70c` ([run 33052098782](https://github.com/alixgrosbard/dailynest/actions/runs/33052098782)): clip-fixture too small (77827 vs 78000), rule-block cap `110 < 110` (twice), Frances pickup count. Re-ran all five on a detached `origin/main` (`8c4418f8`): same five fail. Not the cherry-picks. Not a 7am hold. Not fixing at this hour.

**Grader `duplicate_rows` false positives (Claude, confirmed independently — do not patch overnight):** `check_duplicate_rows` compares titles only. Identical titles are `confident=True`, which is the flag that means a repair may fold one copy without a human. Alix's four Lucie Pre-K Whole Group days (Mon Sep 14 8:45–11, Wed Sep 16 8:45–1, Thu Sep 17 8:45–1, Fri Sep 18 lunch-for-everyone) share a title; the dates sit in the Coming Up labels and never land on the row. Pills are all Lucie, so a pills-only fix does not save her (it would save Betty's three Breck health forms and Allison's Carter/Quinn Awana forms). Two of those four days have identical hours, so a detail-line compare is also not enough — the date is the real answer, and the parser does not extract one. Findings are themselves deduped on the title key, so the group emits **one** fold, not three: one of Lucie's four days per run. Whether that compounds across mornings (hidden rows stay out of Coming Up; the writer may rewrite them) is unmeasured — we are not claiming it. `letter_repair` is **effective off** on live (chained to dress rehearsal). Tonight's held HTML has no row ids (`href="#"`), so a repair plan would skip anyway. A live letter with real ids would fold if that switch became effective. Not a 7am hold. Alix's mechanical `fails=2` are two false positives, not two defects.

## How to read "missing" rows

Do **not** treat every gone-vs-yesterday title as a reason to pause. These are not one risk class.

- **Confirmed loss:** Andrea — Edmondson Elementary Labor Day (no school), Mon Sep 7. A published school-closure day is childcare planning. This is the one to chase.
- **Proven fabrication (gone is the system working):** Alix — Ramapo last day Fri Sep 4. Ramapo ended **August 21**. The Sep 4 came off an ECFS photo-ID deadline in a round-up that never says "Ramapo" (`6c79e53`). Designed behaviour was **undate** (keep the row, drop the date). Tonight it vanished entirely. Right direction, unconfirmed mechanism. **Not a reason to pause.**
- **Same shape as Ramapo, not proven real:** Meg — All-Sports Summer Camp season end. Suspect until an email names that camp and that date.
- **Watch-for, not a dated obligation:** Betty — Camp Illahee acceptance notification. Untidy if gone, not a missed form.
- **Unlabeled tomorrow camp last-day (watch, not pause):** Ben — Summer camp Week 11 ends Fri Aug 28. Preheader still names it. Body does not. Not Labor Day. Not a reason to hold the whole 7am wave.
- **Inbox preview names something the body dropped (watch, not pause):** Ben — Week 11 ends tomorrow; Blair — Reid's health forms due Sep 4; Courtney — Wednesday Adventure Day; Danielle Aaron — Packer+ after-school forms/fees. zrousou TeamSnap was this class **in the held file only**. Live HTML has the row. Same leftover-summary class for the others. Fix is not overnight.
- **The letter cites an event it did not render (watch, not pause):** confirmed **live** on Jenna (`abb0bcce`). `Munsey` is in meal funds ("add funds before the first day") and the bus-watch row. There is no first-day-of-school row. zrousou's TeamSnap was this class in the **preview**, not in the letter she got. Still KEEP on Jenna: holding does not give her the first day.
- **Ramapo-shaped, still not a pause:** Ben — Summer camp season end Fri Sep 4. Same date as Alix's fabricated Ramapo last day.
- **Dated Coming Up vanished (watch, not pause):** Danielle Aaron — Packer Fall Conference (Tue Sep 22) and Family FriYAYs (Fri Sep 25) were Later in yesterday's HTML. Tonight there is no Later section. Checker only folded two duplicate to-dos. Writer, not hide.
- **First day of school row gone (watch, not pause):** Jenna — Munsey Park Elementary first day. Same as the cites-but-did-not-render class above. Meal funds for that day are still in.
- **Labor Day no-school KEPT:** Mark — "No school, Labor Day" is in. Fenway BBQ/pickleball is gone (`Fenway` 0 in today's HTML, Claude confirmed). Not Andrea's loss repeating.
- **Date moved, not just slipped (watch, not pause):** Heather — Future Stars drop-off/pick-up dated Fri Sep 4, a week after the camp's own last day (Aug 28, her Tomorrow row). Claude logged it season-end-suspect from today's letter. Yesterday's Resend HTML (`e93bdf53`) had it Wednesday; that upgrades suspect → **moved**.

The loudest measured signal is **dates stripped**. Claude: if undating is running at this volume, it is the biggest quality lever in the set — bigger than duplicates. Andrea 10, Betty 11, Erica 10, Mark 11 (football Games 1 and 2 undated while Games 6 and 7 seven weeks later carry exact dates; a medical imaging appointment has a time and no day), plus the Ashleys. Andrea's Spirit Week and Early Release now say Ongoing while the sentence underneath still names Monday / a pickup time. Real duplicate count tonight is **3 of 19** (Claude corrected: Betty's three Breck health forms are three kids, not one form three times).

---

## alixgrosbard@gmail.com

File: `letters/2026-08-27T050555_alixgrosbard.html`
Built: 12:59am–1:05am ET. persist=false, send=false, days=2, memory=1.

**Subject (what she'd see):** Coming up: New York Empire Baseball Wed + 28 more
**One thing today:** Schedule back-to-school physicals and submit any required school or sports forms.
**Receipt:** We read 88 emails.

### Mechanical (`letter_grader`, roster Jack / Lucie)

fails **2**, warns **0**, rows **29** — both fails are **false positives** (titles-only duplicate check; four separate phase-in days).

- fail `duplicate_rows`: Pre-K Transition, Whole Group 8:45 am listed more than once — **Mon Sep 14 / Wed Sep 16 / Thu Sep 17 / Fri Sep 18**, hours lengthening. Real school days. `confident=True`.
- fail `duplicate_rows`: Pre-K Regular Schedule Begins listed twice (one with the clock from Remember) — same class, not two copies of one day.

Subject matches the first Later row. No Today / Tomorrow section (nothing due Thursday 8/27).

### Checker logs (uid f6c53b4b)

- `[check-rubric] findings=10 by_class={'adult': 3, 'duplicate': 5, 'stale': 1, 'marketing': 1}`
- `[oneshot-check-openai] acting=10`
- `[check-rubric] hide skipped — store floor`
- `[check-rubric] applied={'hide': 4, 'fold': 5}`
- **No** `[check-evidence]` excerpt-cap line (cap 40 not reached). Excerpt **count unmeasured**.

### Parent read

Not a pause. No wrong-kid pill on a named row (First day of school is Family, which is the whole-school floor — yesterday's shipped letter pilled that one Lucie).

**Missing vs yesterday's Resend HTML** (`139696e4`, Wed 8/26, also no Left-out footer):

- **Ramapo Country Day Camp: last day (Fri Sep 4) — gone.** That date is a **proven fabrication**, not a real kid day. Ramapo ended August 21. The Sep 4 came off an ECFS photo-ID deadline in a round-up that never says "Ramapo" (`6c79e53`). **Do not pause on this.** Designed fix was undate (keep the row, drop the date); tonight the whole row vanished. Right direction, unconfirmed whether checker hid it or the writer never wrote it.
- **Picture retake day moved to Thu Oct 22** — gone.

**Still in, and shouldn't be a kid to-do:** Dunk tank volunteer slot (Jack's dad), Sat Oct 17. Adult volunteer. Evidence-on did **not** hide it (store floor may have protected it). Same row was in yesterday's letter.

**Duplicates a parent would notice:** Lucie's Pre-K transition days are **not** duplicates. They are four separate days. The mechanical fail is wrong. Regular schedule begins appears twice on Tue Sep 22 (Remember vs Coming Up wording) — still not a hold.

**Stale leftover in To do:** "Watch for mid-August email from New York Empire Baseball" — it is Aug 27.

**One thing** is a real form (physicals), not a quiet line over a today deadline. Fine.

**Times:** Mattheo 12 pm, Pre-K clocks on several transition days. Indigenous Peoples' Day stayed Mon Oct 12 (not invented).

### Left-out vs yesterday

Yesterday Resend HTML: no "Left out" line (count **0**).
This preview: no "Left out" line. **Not a fair comparison** — persist=false does not write the footer. Checker still hid 4 and folded 5 in this render.

### LIVE send (Resend HTML, 7:09am ET)

Graded at the top of this file ("Live Alix letter vs the three screenshots"). Subject *Lucie has Theme Day today*. First day is Jack · Lucie. Lucie Sep 10 phase-in survived. Ramapo last day is gone. Picnic and orientation still have no clock. Mechanical fails=3, two FPs plus shared id on first-day / phase-in.

### Gate-shaped (this family only)

Cannot run the real A/B on live. From this one letter: the checker **did** act (4 hides / 5 folds). Newly-disappear count vs a true off-side brief is **unknown**. Excerpts **unmeasured**. **Not safe to call a pass.**

---

## andrea.mana2@gmail.com

File: `letters/2026-08-27T051410_andrea.mana2.html`
Built: 1:08–1:14am ET. persist=false, send=false, days=2, memory=1.

**Subject (what she'd see):** 5 things need you today
**One thing / receipt:** neither line is in this letter (not on her allowlist).
**Kids on the roster:** Keza, Zoe, Ezra.

### Mechanical (`letter_grader`, roster Keza / Zoe / Ezra)

fails **4**, warns **0**, rows **17**

- fail `subject_matches_body`: subject is a count, not a named row (grader quirk; the body does have today rows)
- fail `duplicate_rows`: EES Science Test twice (Today + Later/Ongoing)
- fail `duplicate_rows`: Setup steps twice (Keza + Zoe)
- fail `wrong_kid_pill`: "Ees Pe Skating Permission Form deadline, Keza" pilled **Zoe** (same defect was in yesterday's shipped HTML)

Sections: Today, Later, To do 6 open. No Tomorrow.

### Checker logs (uid b9f9c243)

- `[check-rubric] findings=35 by_class={'date_suspect': 10, 'newsletter_prose': 2, 'civic': 1, 'marketing': 4, 'stale': 1, 'duplicate': 16, 'sensitive_detail': 1}`
- `[oneshot-check-openai] acting=35`
- hide skipped — store floor (×3)
- hide skipped — last copy of "Reply to Isabelle Seabolt about Zoe's Expression City preference"
- hide skipped — last copy of "Pre-register for Nashville's Nutcracker Youth Cast auditions"
- `[check-rubric] applied={'undate': 10, 'hide': 3, 'fold': 16}`
- **No** `[check-evidence]` cap line. Excerpt **count unmeasured**.

This is the loudest checker pass so far. Ten undates is why several school days now say **Ongoing** instead of the real date.

### Parent read

Not paused. No new wrong-kid vs yesterday — the Keza-in-title / Zoe-pill skating row was already in the Wed 8/26 Resend HTML (`4c8291c2`). Checker classes tonight did **not** include `wrong_kid`, so it did not relabel it.

**Missing vs yesterday's Resend HTML** (grade the HTML only; ignore the plain-text dump in the same payload; yesterday also had **no Left-out line**):

- **Edmondson Elementary: Labor Day (no school), Mon Sep 7 — GONE.** **This is the only confirmed real loss in the first four families.** A published school-closure day is childcare planning. Checker hid 3 rows. Not 100% proven as a checker hide (writer could have dropped it), but it was in yesterday's HTML and is not in this one. **Not the same class as Ramapo.**
- **Register Keza for EES Choir 2026-27 (Mon Sep 14) — GONE.**
- **Submit Ees Pe skating permission form for Keza** (the correctly pilled Keza action) — GONE. A Keza "Setup steps" line still says the form is due today, so this is not a clean disappearance.
- Keza to-dos gone from the visible 6: quiet-exit/break plan, independent reading, Press Ganey survey (the survey is adult hospital mail — fine if that one hid).

**Dates the checker likely stripped (10 `date_suspect` undates):** Spirit Week, K-5 Early Release, and the science-test twin now sit under **Ongoing** with no Monday / Sep 30 / Thursday. Yesterday's HTML had Mon Aug 31 (and the clothes list), Wed Sep 30 · 1:58 pm, and Thursday. Early Release also lost the 1:58 clock. Music kept "6 pm" in the title but lost Tue Oct 6.

**Still in, shouldn't be a kid to-do:** IdentoGO fingerprinting 9:20 am — WCS school-worker volunteer background check. Adult. Evidence-on did **not** hide it.

**Junk that yesterday also had:** Setup steps, RSVP thank-you subject as a to-do.

**Today rows that are real:** Ezra's Otter Creek talk, Keza's science test, skating form (due today). Subject "5 things need you today" is a stretch — IdentoGO is one of those five.

### Left-out vs yesterday

Yesterday Resend HTML: no "Left out" line (count **0**).
This preview: no "Left out" line. **Not a fair comparison** — persist=false. Checker still hid 3, folded 16, undated 10 in this render.

### Gate-shaped (this family only)

Checker **did** act, a lot. Newly-disappear vs a true off-side brief is **unknown**. Excerpts **unmeasured**. **Not a pass.** Labor Day is the confirmed loss to chase. The 10 undates (Spirit Week / Early Release now Ongoing while the sentence still names Monday) are the louder signal.

`DIGESTS_PAUSED` still **not** set. Claude said KEEP 7AM.

---

## bettyojones@gmail.com

File: `letters/2026-08-27T052426_bettyojones.html`
Built: 1:15–1:24am ET. persist=false, send=false, days=2, memory=1.

**Subject:** Today: Glengowla Tours: Sheepdog herding + 30 more
**Kids:** Anne, John, Mary.
**One thing / receipt:** not in this letter.

### Mechanical (`letter_grader`)

fails **1**, warns **0**, rows **31**

- fail `duplicate_rows`: Submit overdue health enrollment to Breck School (Anne + John in Later; Mary still has a third copy in To do)

Sections: Today, Tomorrow, Later, To do 3 open.

### Checker logs (uid 5e68b0c6)

- findings=18 `{wrong_kid: 6, date_suspect: 11, newsletter_prose: 1}` acting=18
- applied `{relabel: 6, undate: 11, hide: 1}`
- `[oneshot-detect] exact_duplicate=3` applied fold 3
- `[oneshot-conserve] re-added action "Submit Anne's overdue health enrollment to Breck School"`
- **No** `[check-evidence]` cap line. Excerpt **count unmeasured**.

### Parent read

Not paused. Relabel blanked the tennis eval pill (row still there: "Mary and Anne confirmed…"). That is the intended wrong-kid move — keep the row, don't guess a kid.

**Missing vs yesterday Resend HTML** (`fb7aa502`, no Left-out line):

- U10 team/parent meeting, PEAK RSVP — those were Wednesday. Fine.
- **Watch for Camp Illahee acceptance notification for Anne and Mary — GONE.** A watch-for, not a dated obligation. Untidy, not a missed form. **Not the same class as Labor Day.** Checker hid 1.
- OWSC Practices Begin — gone (may have been Wednesday's start).

**Still in, messy:** "Fwd: There's Still Time to Join Us This Summer" as a dated John row on Mon Sep 7. Adult-ish leftover. Health enrollment still listed three times. Volunteer DIBS ($200) still in. First day of school is pilled John while the line under it talks about Mary.

Sheepdog herding today matches the subject. Kindergarten open house and first day of school are still there.

### Left-out vs yesterday

Yesterday HTML: **0**. This preview: none. persist=false. Checker hid 1, undated 11, relabeled 6.

### Gate-shaped

Not a pass. Excerpts unmeasured. One hide. Relabels kept the tennis row.

---

## meg.murphy07@gmail.com

File: `letters/2026-08-27T053122_meg.murphy07.html`
Built: 1:25–1:31am ET. persist=false, send=false, days=2, memory=1.

**Subject:** Today: Saltaire Camp: Weenie Roast + 24 more
**Kids:** Eddie, Charlie, Louie.
Mechanical: **0 fails, 0 warns**, rows **25**. Sections: Today, Tomorrow, Later, To do 6 open.

### Checker logs (uid 46bbf7f3)

- findings=13 `{marketing: 6, wrong_kid: 3, duplicate: 3, date_suspect: 1}` acting=13
- applied `{hide: 3, relabel: 3, fold: 3, undate: 1}`
- hide skipped last copy of Chelsea Piers Thursday Training, Friday Training, and Louie's DASH fee
- conserve re-added handbook attestation, Keren Adler tutor reply, Louie flex schedule, transportation forms, David Levy call, financial aid, **and Nordy Club marketing**
- **No** `[check-evidence]` cap line. Excerpt **count unmeasured**.

### Parent read

Not paused. Two things here matter more than the missing camp-end row:

- **Wrong kid on today's first row.** Weenie Roast · 11:15 am is pilled **Louie**; yesterday's HTML pilled **Charlie**. The line under it says "find Louie's group flag." Relabel is specified to **blank** a pill, never swap a sibling. Either the writer moved it or something is doing what relabel must not.
- **Conserve undid a marketing hide.** Checker classed Nordy Club "A Month of Beauty" as `marketing`; conserve re-added it; it rendered as a to-do. A hide a later stage silently reverses is worse than no hide — the ledger records a fix that did not happen.

**Missing vs yesterday Resend HTML** (`2699c3fe`, no Left-out line):

- Keren Adler evaluation 9am — that was Wednesday. Fine.
- **All-Sports Summer Camp season end (Charlie) — GONE.** Same *shape* as Ramapo (camp-session-end). Treat as **suspect**, not a confirmed loss, until an email names that camp and that date.
- Reply to Keren Adler about the tutor — conserve put it back, then it still did not make the letter. Likely one of the 3 hides.

Indigenous Peoples' Day is still in (pilled Charlie with a "Fieldston Middle School Office" leftover prefix; yesterday it was Family). Religious school year-begins moved Family→Charlie.

### Left-out vs yesterday

Yesterday HTML: **0**. Preview: none. persist=false. Checker hid 3.

### Gate-shaped

Not a pass. Excerpts unmeasured. Weenie Roast sibling swap and conserve-vs-marketing are the live defects. All-Sports end is Ramapo-shaped, not a pause.

---

## ashleykrusso@gmail.com

File: `letters/2026-08-27T053729_ashleykrusso.html`
Built: 1:32–1:37am ET.

**Subject:** Coming up: Kindergarten Parent Support Night Fri + 14 more
**Kids:** Charley Jo, Jace, Jaxon.
Mechanical: fails **2**, rows **15** (duplicate parent-night RSVP+event; two HAT backpacking twins).

### Checker logs (uid 5226ed07)

- findings=22 `{date_suspect: 5, adult: 4, marketing: 2, stale: 6, duplicate: 5}` acting=22
- applied `{undate: 5, hide: 3, fold: 5}`
- many hide skipped — store floor; last-copy skips on both parent-night rows
- conserve re-added a pile of to-dos **including the broken `jpg" alt="DRESSES For Every Rsvp` row**
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read

Not paused. Old Orchard PBIS Store is pilled **Jace**; the other Old Orchard rows are Charley Jo. That's a sibling mix the checker did **not** class as wrong_kid.

**Missing vs yesterday HTML** (`417641c8`, no Left-out): Wednesday's "call if you miss the 8/26 appointment" — stale, fine. Vibe "classes begin" event dropped; the enroll to-do is still there.

**Pill change vs yesterday:** Old Orchard PBIS Store was Charley Jo in yesterday's HTML; tonight it is Jace. Checker had no `wrong_kid` class.

**Still in, junk:** the DRESSES image-alt garbage row was in yesterday's shipped HTML too. Evidence-on tried to hide marketing; conserve put it back. Same class as Meg's Nordy Club.

### Gate-shaped

Not a pass. Excerpts unmeasured. Conserve is fighting marketing hides.

---

## ashleywdeitch@gmail.com

File: `letters/2026-08-27T054718_ashleywdeitch.html`
Built: 1:38–1:47am ET.

**Subject:** Today: PlacePartner Opportunity: Island Vibes + 26 more
**Kids:** Cody, Oliver, Teddy. Mechanical: **0 fails**, rows **26**.

### Checker logs (uid 0ddd62f8)

- findings=37 `{date_suspect: 14, duplicate: 11, stale: 2, marketing: 3, dismissed_returning: 4, newsletter_prose: 1, adult: 1, wrong_kid: 1}` acting=37
- applied `{undate: 14, fold: 11, hide: 1, relabel: 1}`
- hide skipped store floor ×10
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read

Not paused. Claude: `KEEP 7AM` — Cody's tuition, Oliver's forms, Teddy's appointment are real and holding would cost them. **Oliver's Metro United Academy last day is still in.** That is a real last-day that named the program; keep that distinct from Ramapo-shaped fabrications.

**Still in, shouldn't be a kid to-do:** PlacePartner volunteer shift is the first Today row (adult park stewardship). Adult-only floor is **on** in prod. Checker marked adult:1; store floor skipped the hide. Claude confirmed the cycle: once it shipped 8/26 it is `_from_store` / `_conserved`, so the floor is blind. Same ratchet as Meg's Nordy Club and Russo's DRESSES.

**Missing vs yesterday HTML** (`9d1bdd0c`, no Left-out): Register Oliver for Dribbl End of Summer Camp; Eden and Rayah birthday party. Hide=1 so at most one of those is a checker hide.

### Gate-shaped

Not a pass. 14 undates. Adult volunteer still leading the letter.

---

## allison.hamilton33@gmail.com

File: `letters/2026-08-27T055433_allison.hamilton33.html`
Built: 1:48–1:54am ET.

**Subject:** Coming up: Whitlow Elementary: Fun Day Tue + 7 more
**Kids:** Carter, Quinn. Mechanical: fails **2**, rows **8** (Awana form twice; CSS junk title `border-radius: background- RSVP now`).

### Checker logs (uid 61e15560)

- findings=11 `{wrong_kid: 2, duplicate: 1, newsletter_prose: 4, marketing: 1, date_suspect: 1, adult: 1, stale: 1}` acting=11
- applied `{relabel: 2, fold: 1, undate: 1, hide: 4}`
- hide skipped store floor ×3
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read

Not paused. Awana week 2 was Wednesday — gone is fine. Fun Day (Tue Sep 22) is new and real.

**Missing vs yesterday HTML** (`12d9ee03`, no Left-out): Review the 3231 form from Roswell Pediatrics (kid medical — the one that matters). Week 1 class newsletter (newsletter_prose). Whitlow PTO volunteer ask. Hide=4 on an 8-row letter. Conserve logged re-adds for the PTO ask, MySchoolBucks, and Reply-to-Laura; none of those three rendered.

**Pill / date vs yesterday:** UFA Arsenal spring-break trip was **Family** and dated Fri Aug 28. Tonight it is pilled **Carter** and undated, while the sentence still says "Registration is due Friday" (that is tomorrow). Relabel is specified to blank, never swap. Third family with a pill move (Meg Charlie→Louie, Russo Charley Jo→Jace, here Family→Carter).

**Still in, junk:** CSS title `border-radius: background- RSVP now` was in yesterday's shipped HTML too. Store-floor ratchet. Same class as Russo DRESSES / Meg Nordy / Deitch Parks.

### Gate-shaped

Not a pass. Four hides. Medical form missing vs yesterday.

---

## bfzaretsky@gmail.com

File: `letters/2026-08-27T060148_bfzaretsky.html`
Built: 1:55–2:01am ET.

**Subject:** Coming up: CGPS: First Day of School for First Wed + 9 more
**Kids:** Noa, Romy. Mechanical: fail **1** (preheader talks about summer camp Week 11 ending; the body never shows it), rows **10**.

### Checker logs (uid 6298b921)

- findings=30 `{newsletter_prose: 3, marketing: 4, wrong_kid: 3, adult: 2, duplicate: 14, stale: 1, sensitive_detail: 1, date_suspect: 2}` acting=30
- applied `{hide: 6, relabel: 3, fold: 14, undate: 2}`
- hide skipped store floor ×4
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read

Claude: `KEEP 7AM` for Ben. Week 11 is a **watch**, not a pause. Sep 4 season-end is Ramapo-shaped. A sibling paused anyway. We are taking that pause off.

Yesterday HTML (`80b9b1f8`, no Left-out) led Later with two unlabeled camp rows:

- **Summer camp: Week 11 ends, Fri Aug 28** — tomorrow. Preheader tonight still names it. Body does not. Loudest miss on this letter. Unlabeled, so not Labor-Day class.
- **Summer camp: season end, Fri Sep 4** — same date as Alix's fabricated Ramapo last day.

Also gone vs yesterday HTML: after-school class register; class-rep meeting; Cocoon fall register; Dance with Miss Rachel; Spirit Wear Sort; AYAM medical invoice. Hide=6 so some of those may be checker hides. First day of school and Back to School Night are in. Good.

**Pills:** Gymnastics season-start was Noa yesterday, tonight Noa+Romy. Welcome breakfast was Noa, tonight Noa+Romy. Relabel 3 is specified to blank, not add a sibling.

### Gate-shaped

Not a pass. Week 11 tomorrow missing is the one to watch. Sep 4 is not a pause. Excerpts unmeasured.

---

## blairfrosenberg@gmail.com

File: `letters/2026-08-27T060922_blairfrosenberg.html`
Built: 2:02–2:09am ET.

**Subject:** Coming up: Yellowstone Adventure Tours Mon + 15 more
**Kids:** Reid. Mechanical: fail **1** (preheader names Reid's physical and health forms due Fri Sep 4; the body never shows them), warn **1**, rows **16**.

### Checker logs (uid a348a8ac)

- findings=13 `{date_suspect: 8, newsletter_prose: 1, duplicate: 2, marketing: 1, adult: 1}` acting=13
- applied `{undate: 8, fold: 2, hide: 1}`
- hide skipped store floor ×2
- No `[check-evidence]` cap.

### Parent read

Not a pause. Yellowstone tour and Reid's fall classes (tennis, soccer, Spotlight, hip hop) are in.

**Preheader vs body:** intro names Reid's physical and health forms due Fri Sep 4. No body row. Claude: `KEEP 7AM` — closest of the nine to a hold, still not one. The preview is 113 characters so Gmail may cut the deadline. Yesterday's Resend HTML (`c6aace2c`) did **not** have that physical row either, so this is not a newly-disappeared vs yesterday. Same class as Ben's Week 11. We are not rebuilding the preheader overnight.

**Folded, not gone:** Submit Yellowstone tour lunch order still sits under the Yellowstone event. Do not grade that as a loss.

**Gone vs yesterday HTML** (no Left-out): Follow up with Christine about bus logistics; Finalize Katz's Deli catering; Drop off H&M return (adult — hide=1, fine).

**Dates stripped (undate 8):** Carmel Car was Thu Sep 3 in yesterday's HTML, now **Ongoing**. September 9 birthday party still says September 9 in the title and now says Ongoing.

**Still in, junk:** Sholom Sprouts (ages 0 to 5) and `Click Here To Rsvp`. Store-floor ratchet class.

### Gate-shaped

Not a pass. Eight undates. Excerpts unmeasured.

---

## courtney.glickman@gmail.com

File: `letters/2026-08-27T061854_courtney.glickman.html`
Built: 2:12–2:18am ET.

**Subject:** Tomorrow: Upper School Orientation at Geffen + 30 more
**Kids:** Kinsley, Easton, Carter. Mechanical: fails **2**, rows **29**.

- fail `preheader_matches_body`: intro still names Wednesday's Upper School Off-Campus Adventure Day. That was **yesterday**. Missing from Thursday's body is correct. Stale preview line, same honesty class as Ben, not a new loss.
- fail `duplicate_rows`: Register Easton for Curtis Fall Extension twice (dated Sep 3 + "when registration opens September 3")

### Checker logs (uid f9ff8456)

- findings=16 `{date_suspect: 6, duplicate: 8, wrong_kid: 1, newsletter_prose: 1}` acting=16
- applied `{undate: 6, fold: 8, relabel: 1}`
- hide skipped store floor ×1
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read

Not a pause. First day of school (Easton Mon Aug 31), Back-to-School Picnic, orientation, questionnaire, and the extension signup are in.

**Gone vs yesterday HTML** (`bc8257cb`, no Left-out): Adventure Day (was Wednesday — expected); Fall Theater Parent/Guardian Info Night via Zoom; Confirm Easton finished Curtis summer reading. Voice Lesson likely folded into Vocal Lesson, Carter.

**Still in, undated (6):** Geffen First Day of Academic Classes and Gold Week now say Ongoing.

**New and real:** Kinsley Teen 1 / private lessons; medical authorization for New West Charter.

### Gate-shaped

Not a pass. Six undates. Excerpts unmeasured.

---

## danielehoffman97@gmail.com

File: `letters/2026-08-27T062349_danielehoffman97.html`
Built: 2:22–2:23am ET (quiet inbox; fast).

**Subject:** Your day's clear
**Kids:** Luna. Mechanical: fail **1**, rows **2**.

The grader says the preheader names Granite City unexcused absences and the body never shows it. That's a **false fail**. The body has "Follow up on unexcused absences" with "Periods 1 and 2 on August 24 were marked unexcused." Same item, shorter title.

### Checker logs (uid b20c9ae7)

- findings=1 `{newsletter_prose: 1}` acting=1
- hide skipped — store floor
- No applied hides/folds/undates
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read

Not a pause. Quiet letter. Yesterday's HTML (`538c192f`) had the same absences to-do as the only row. Tonight that row is still in, plus "Review newly installed apps on device."

### Gate-shaped

Not a pass (excerpts unmeasured). Nothing newly disappeared vs yesterday HTML.

---

## danielle.alexandra.aaron@gmail.com

File: `letters/2026-08-27T063012_danielle.alexandra.aaron.html`
Built: 2:25–2:30am ET.

**Subject:** Your day's clear
**Kids:** Mila. Mechanical: fail **1**, rows **4**.

The grader says the preheader names Packer+ after-school setup (forms or fees) and the body never shows it. That is a **real fail** this time, not Daniele's wording mismatch. Yesterday's Setup steps were "review the confirmation for outstanding forms or fees" and "add approved pick-up contacts." Tonight Setup steps is CampBrain all-day / Chess Team. `after-school` is only in the grey inbox line.

### Checker logs (uid bbb36a7a)

- brief `events=0 actions=5 conserved_actions=3`
- findings=2 `{duplicate: 2}` acting=2
- applied `{fold: 2}`
- No hide / undate / relabel
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read

Not a pause. Sebastian's birthday RSVP is in. Chess Team is **folded under Setup steps**, not gone.

**Preheader vs body:** intro still names Packer+ after-school forms and fees. Body does not. Same class as Ben / Blair / Courtney.

**Gone vs yesterday HTML** (`084028c0`, no Left-out):

- **Packer: PS/LS Fall Conference sign-ups open, Tue Sep 22** — whole Later section is gone. Yesterday's subject led with this. Checker did not hide (only folds). Writer dropped Coming Up.
- **Packer: Family FriYAYs begin, Fri Sep 25** — same.
- Review Packer+ after-school confirmation — gone from Setup; still named in the preview line.
- Add approved pick-up contacts — gone.

**Still in / folded:** Chess Team (Pelikings) under Setup. Packer+ All-Day via CampBrain is its own row *and* a Setup bullet (the two folds).

**New vs yesterday HTML:** Log in to the Packer site for the 26-27 calendar.

**Writer, not checker:** brief `events=0 actions=5 conserved_actions=3`. Zero events is why Later vanished. Yesterday's Resend preheader named Yom Kippur (Sep 21, no school); tonight's names Packer+ setup. Neither calendar date is in tonight's body.

### Gate-shaped

Not a pass. Two dated Packer calendar rows missing is a watch, not Labor Day. Excerpts unmeasured.

---

## emily.silnicki@gmail.com

File: `letters/2026-08-27T063409_emily.silnicki.html`
Built: 2:31–2:34am ET.

**This is not a letter.** Preview **fail-closed**. The file is a 200-byte stub:

`Preview failed: Expecting value: line 1 column 1 (char 0)`

Subject comment: `[2.0 preview failed — emily.silnicki]`. No rows. Checker never ran (no `[check-rubric]`).

That JSON error is an empty model reply. `ONESHOT_FAILCLOSED_ALERTS` is **off**, so live 7am would also log-only and she would get **nothing**. Yesterday's Resend HTML (`6fa95880`, subject "Simon's appointment on Friday") had 18 rows including the Friday POC appointment, swim classes, PS 9 phase-in, and Operoo forms.

We are **not** pausing the whole 7am wave on one fail-closed. A sibling retried her at 2:36am ET (overlapping Emily Schiller). **The retry worked.** Real letter: `letters/2026-08-27T064311_emily.silnicki.html`.

### Retry letter (the one to grade)

Built: 2:36–2:43am ET. persist=false.

**Subject:** Simon's appointment tomorrow
**Kids:** Margot, Simon. Mechanical: fails **0**, rows **15**.

Friday POC appointment is in Tomorrow. Pre-K phase-in, swim, Operoo interview, and the library holds are in.

### Checker logs (uid 3d473776)

- brief `events=8 actions=23 conserved_actions=7`
- findings=14 `{adult: 6, duplicate: 5, date_suspect: 1, marketing: 1, wrong_kid: 1}` acting=14
- applied `{undate: 1, hide: 6, fold: 5, relabel: 1}`
- hide skipped last copy of PS 9 Pre-K phase-in
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read vs yesterday HTML (`6fa95880`)

Not a pause. Simon's Friday appointment is the headline, correctly moved to Tomorrow.

**Gone vs yesterday HTML** (hide=6, mostly classed adult):

- Order piano books before September 9 (Simon)
- Dance with Miss Rachel: Twinkle Toes III Ballet (Margot)
- Laurie Berkner Concert (Family)
- Complete PS 9 school directory and class-supplies forms
- Verify and update contact info in the PS 9 A-Z portal

Ballet and piano books are real kid rows. Watch whether adult-hide ate them. Not Labor Day. Not a wave pause.

**Still in:** POC appointment, both phase-in days (pilled Simon, same as yesterday), swim, Operoo interview (Margot), dismissal form, SwimJim, Arts and Athletics after-school.

NYPL prefix is gone from the school rows. Library holds still have a blank pill (same as yesterday).

### Gate-shaped

Not a pass. Six hides. Excerpts unmeasured. First-attempt fail-closed was a flake.

Claude Code `KEEP 7AM` on the retry (comment 5435400855). Called it the cleanest scorecard of the night. Subject, preheader, Tomorrow, and the Friday 2:45 POC row all agree. We are **not** flipping `ONESHOT_FAILCLOSED_ALERTS` overnight (Render env save restarts the box).

### Live 7am (the letter she actually got)

Graded from Resend **HTML** (`9a283be6-874f-4a4f-987c-8aa32d8c8ff6`), not the plain-text dump. Delivered **7:14am ET** (2026-08-27 11:14 UTC) to `emily.silnicki@gmail.com`. Status **delivered**. Subject **Simon's appointment tomorrow**. Same subject as the overnight retry.

**She got a letter. 7am did not fail-closed.**

HTML (what Gmail shows):

- Date line Thursday · August 27. Headline “Your daily briefing.” No One thing (she is not on that test list).
- Preheader: *Also: Pre-register for Simon's POC, POC Upper West Side: appointment*. That matches Tomorrow. Leftover-summary class, but honest this time.
- Tomorrow: pre-register for POC (Simon) + POC Upper West Side appointment · 2:45 pm (Simon).
- Later: NYPL holds Sat Aug 29; SwimJim Tue Sep 1 (Margot & Simon); A-Z supplies Thu Sep 10; one Pre-K phase-in row on Thu Sep 10; regular arrival Mon Sep 14; half day Wed Oct 14.
- To do, 6 open: SwimJim register (Simon); sign enrollment documents (Family — **new vs the held retry**); watch for class assignment (Simon); Setup steps (NYCSA + vaccinations, Simon); Operoo dismissal (Simon); Margot’s PS 9 interview on Operoo.
- Show 3 more (held retry said Show 2 more). No Left out / We hid footer.
- Memory kept: 7 moments for Simon, 1 for Margot (held retry was 6 + 1; live persist wrote).

Vs the overnight retry HTML (`064311`):

- Same subject, same Friday 2:45 POC in Tomorrow, same swim / supplies / regular start / half day / Operoo interview.
- **Two phase-in days became one Thursday.** Held retry had a Group A/B row and a separate “phase-in · 8:40 am” row. Live HTML puts both “First phase-in day” and “Second phase-in day” under one Thu Sep 10 title with **8:40 am**. That clock belongs with the later phase-in day, not Sep 10. Watch, not fail-closed.
- **Arts and Athletics after-school** was a visible to-do on the held retry. It is **not** in the 14 visible live rows. Live has Show 3 more, so it may be behind that link. Unmeasured. Do not call it gone.

Did **not** commit the live HTML (See-email tokens are a login). Resend id is the pointer.

---

## emilyschiller27@gmail.com

File: `letters/2026-08-27T064417_emilyschiller27.html`
Built: 2:36–2:44am ET.

**Subject:** Today: Hyman Fine Health Office + 17 more
**Kids:** Casey, Cameron. Mechanical: fail **1** (Health Office drop-off listed twice), rows **16**.

### Checker logs (uid 94a0ffab)

- brief `events=8 actions=13 conserved_actions=22`
- findings=26 `{duplicate: 10, marketing: 7, date_suspect: 3, stale: 3, newsletter_prose: 2, wrong_kid: 1}` acting=26
- applied `{undate: 3, hide: 4, relabel: 1, fold: 10}`
- hide skipped store floor ×6
- hide skipped last copy of KidFactor Open House and CheerFactor tumbling
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read vs yesterday HTML (`880f4005`)

Not a pause. First day of school, Back-to-School Night, NEDA, CheerFactor, flag football, and the Attleboro game are in.

**Expected gone:** Mass Premier Courts tryout was Wednesday 5pm. Missing from Thursday is correct.

**Gone vs yesterday HTML:** Buy tickets for Ski Ward End-of-Summer Bash (Family). Yesterday's HTML said Friday bounce houses / tubing. Thursday night, Friday is **tomorrow**. Hide=4 marketing may have eaten a real Friday plan. Watch, not Labor Day.

**Stale Today:** Health Office drop-off is the whole Today section. The sentence still says the nurse was available **Tuesday 8/25**. Store floor skipped hides. Duplicate of that same drop-off later in the letter.

**New:** KidFactor Open Play Open House (hide-skipped so the last copy stayed).

Claude Code `KEEP 7AM` on this letter (comment 5435400855). Health Office listed twice is the one fail. Preheader matches a row that is actually in the body.

A sibling spawned a **second** Schiller preview at 2:44am ET, 33 seconds after this one saved. That run saved as `letters/2026-08-27T065228_emilyschiller27.html`. Checker `applied={'undate': 4, 'relabel': 2, 'hide': 1}` acting=24. Same Health Office duplicate. Writer wobble vs 064417: second letter dropped flag football and KidFactor Open House, renamed the Attleboro row to "Walpole Game Day Set Up", and added Casey's dismissal form. **064417 is the letter we grade.** 065228 is the accidental extra, not a new family.

### Duplicate preview (do not grade as a second family)

File: `letters/2026-08-27T065228_emilyschiller27.html`. Mechanical: fail **1**, rows **15**. Ski Ward Friday tickets still gone. 8/25 still in the Health Office sentence.

### Gate-shaped

Not a pass. Twenty-six acting findings. Excerpts unmeasured.

---

## erica.s.cohn@gmail.com

File: `letters/2026-08-27T070023_erica.s.cohn.html`
Built: 2:53–3:00am ET.

**Subject:** Today: Matthew's Magic Pollinator Garden + 26 more
**Kids:** Austyn, Davey, Meyer. Mechanical: fail **1** (pollinator garden listed twice), rows **27**.

### Checker logs (uid fa303864)

- brief `events=20 actions=21 conserved_actions=9`
- findings=36 `{marketing: 16, date_suspect: 10, duplicate: 3, sensitive_detail: 3, wrong_kid: 2, adult: 1, stale: 1}` acting=36
- applied `{undate: 10, hide: 8, relabel: 2, fold: 3}`
- hide skipped last copy of Austyn Saturday FAST, Labor Day BBQ, Hoops Saturday/Monday clinics
- hide skipped store floor ×6
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read vs yesterday HTML (`1c18dfff`)

Graded from Resend **HTML**, not last-digest, not plain text. Preheader names the pollinator garden, which is actually in the body.

Not a pause. First day of school (Meyer Wed Sep 2) and ECC first day (Austyn Sep 9) are in. Labor Day BBQ Mon Sep 7 is in.

**Expected gone:** Popsicles on the Playground was Wednesday evening.

**Gone vs yesterday:** RSVP to Cole/Davey/Rory's 5th birthday; VCSP Labor Day *fireworks tickets* (BBQ stayed); intramural soccer register; "send Mrs. Bass a letter describing Meyer" (nut-free snack line and supply list are in). Hide=8 marketing may have eaten the birthday RSVP. Watch, not Labor Day.

Claude KEEP (comment 5435536182). They could not see yesterday's Resend; they confirmed **today's** HTML: `fireworks` 0, `birthday` 0, `RSVP` 0. Ten undates match what they found independently on Mark. If undating is that volume across families, they call it the biggest quality lever — bigger than duplicates.

**Dates stripped (undate 10):** Chalk the Walk, Rally & Pep tumbling, Sylvan Robotics now Ongoing. Pollinator garden is Today *and* Ongoing.

**Still in, junk-shaped:** Register for PAC summer classes; Smash 101 summer camp. Store-floor ratchet.

**Blank pill:** ECC first day of school, Nevatim.

### Gate-shaped

Not a pass. Ten undates, eight hides. Excerpts unmeasured.

---

## heather.n.soffer@gmail.com

File: `letters/2026-08-27T070859_heather.n.soffer.html`
Built: 3:01–3:08am ET.

**Subject:** Tomorrow: Session 13 / Basketball Camp (Charles) + 16 more
**Kids:** Charles, Luca. Mechanical: fails **0**, rows **17**.

### Checker logs (uid ea4fa717)

- brief `events=11 actions=19 conserved_actions=7`
- findings=20 `{marketing: 9, duplicate: 6, wrong_kid: 2, newsletter_prose: 2, date_suspect: 1}` acting=20
- applied `{hide: 7, relabel: 2, undate: 1}`
- hide skipped store floor ×4
- fold skipped last copy of Nordy Club, parent ID form, Fall Friday Club, Book a tour, RSVP workshop, $300 credit
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read vs yesterday HTML (`e93bdf53`)

Graded from Resend **HTML**, not last-digest, not plain text. Preheader names Session 13 last day, which is actually in Tomorrow.

Not a pause. **Session 13 last day is in.** That is the opposite of Ben's missing Week 11.

Yesterday's Wednesday letter already called Session 13 last day **that day**. Tonight the subject says **tomorrow** (Friday Aug 28). Same camp, date slipped two days. Watch, Ramapo-shaped, not a hide.

Claude KEEP (comment 5435616477). They flagged Future Stars “Drop-off & Pick-up” dated **Fri Sep 4** as season-end-suspect from today's letter alone. Yesterday's Resend HTML (`e93bdf53`) had it Wednesday — that upgrades suspect → **moved**. Session 13 last day **kept**.

**Expected gone:** Camp Laurel intro call (Wednesday 11am).

**Gone vs yesterday HTML:** financial-aid forms; Arrange kindergarten transition drop-off/pick-up. Luca's half-day first transition morning is still here, retitled **First day of camp**.

**Still in, junk:** Nordy Club (store floor, same class as Meg); Book a tour; `* RSVP to next workshop on Aug`.

Kindergarten transition later dates (extended day, first full day) are in. Birthday RSVPs are in.

A sibling started Jenna at 3:10am ET. That letter saved. Mark is next.

### Gate-shaped

Not a pass. Seven hides. Last day kept. Excerpts unmeasured.

---

## jenna.p.wood@gmail.com

File: `letters/2026-08-27T071915_jenna.p.wood.html`
Built: 3:10–3:19am ET.

**Subject:** Today: Youth T&F: Speed & Agility Session + 19 more
**Kids:** Della, Graham. Mechanical: fail **1** (Rally & Pep last day listed twice), rows **20**.

### Checker logs (uid d994067e)

- brief `events=8 actions=25 conserved_actions=6`
- findings=10 `{date_suspect: 3, marketing: 3, newsletter_prose: 2, duplicate: 1, wrong_kid: 1}` acting=10
- applied `{undate: 3, hide: 3, fold: 1, relabel: 1}`
- hide skipped store floor ×2
- `[audience-fit]` blanked Della/Graham on Girl Scouts and CYO gendered titles (HTML still shows Della on CYO Girls — persist=false)
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read vs yesterday HTML (`00f41108`)

Graded from Resend **HTML**, not last-digest, not plain text. Preheader names tonight's Youth T&F, which is actually in Today.

Not a pause. **Rally & Pep last day and Hoops Week 9 end are in.** Youth T&F is Today.

**Stale Today?** Yesterday's Wednesday letter also said "tonight's Youth T&F." Thursday still says tonight. Recurring Thursday sessions look right; still a watch.

**Gone vs yesterday HTML:** Munsey Park Elementary first day of school; Vibe Coding Venture Lab last day (as a row); Field Hockey season start; Field Hockey PlayDay; remaining theCoderSchool weeks. Hide=3. First-day-of-school missing from Coming Up is the loud one — same *shape* as Andrea's Labor Day (childcare planning), not proven the same class. Meal funds for the first day are still in.

Claude KEEP (comment 5435701545). **Cites an event it did not render** — true of this held file, and **true of the live letter too**.

### Live 7am (the letter she actually got)

Resend `abb0bcce-9e2c-4f3d-9efc-48d67abe852a`, delivered 7:10am ET. Subject *Today: Youth T&F: Speed & Agility Session + 15 more*. Graded HTML.

**The first-day miss shipped.** HTML titles include bus assignments and *Add Munsey Park meal funds on MySchoolBucks* with “add funds before the first day.” No row titled first day of school. 16 visible rows. This one is not a preview-only scare.

**Still in:** CYO Girls Basketball (Della), Girl Scouts first meeting, Spike Set volleyball, Yellow Jackets uniform.

Mark and zrousou are graded. Roster is done.

### Gate-shaped

Not a pass. Three hides, three undates. First day of school gone vs yesterday. Excerpts unmeasured.

---

## mark.anfang@gmail.com

File: `letters/2026-08-27T072718_mark.anfang.html`
Built: 3:20–3:27am ET.

**Subject:** Today: Scarsdale High School PTA: New Student + 23 more
**Kids:** Jay, Taylor. Mechanical: fails **2** (9th Grade Orientation twice; tackle football twice), warn **1**, rows **23**.

### Checker logs (uid b00bb9b6)

- brief `events=11 actions=22 conserved_actions=10`
- findings=24 `{date_suspect: 11, duplicate: 5, adult: 4, marketing: 2, newsletter_prose: 1, wrong_kid: 1}` acting=24
- applied `{undate: 11, hide: 7, fold: 5, relabel: 1}`
- grade veto kept four mismatches on Jay (10th–12th orientation, library babies/PreK, MS 6th orientation, MS 7th/8th sports)
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read vs yesterday HTML (`d43fb7e8`)

Graded from Resend **HTML**. Preheader names the 10th–12th PTA orientation, which is in Today — honest preview of a **wrong-grade** row on a 9th-grader.

Not a pause. **9th Grade Orientation is Today** (was Tomorrow yesterday — correct). **No school, Labor Day is in.** First day of classes is folded under orientation, not gone.

**Gone vs yesterday HTML:** Fenway Labor Day BBQ and pickleball signup; Clothes Corner volunteer. Hide=7. The published school-closure day stayed. That is the opposite of Andrea.

**Wrong kid / wrong grade still in:** PTA New Student Orientation (10th–12th) pilled Jay. MS 6th-grade orientation pilled Jay.

Claude KEEP (comment 5435833785). `Fenway` 0 in today's HTML, confirmed. Weakest letter in the set: subject leads on a **10th–12th grade orientation pinned to a 9th grader** whose own description says “Class of 2030,” and a library reading challenge asserts *“Grades 2–5 (Jay's eligible age band)”* about the same 9th grader — a claim no source email can have contained. Football Games 1 and 2 undated; Games 6 and 7 seven weeks later carry exact dates. Medical imaging has a time and no day.

zrousou is graded. Roster is done.

### Gate-shaped

Not a pass. Eleven undates, seven hides. Labor Day no-school kept. Excerpts unmeasured.

---

## zrousou@gmail.com

File: `letters/2026-08-27T073452_zrousou.html`
Built: 3:29–3:34am ET. Last 7am family.

**Subject:** Your day's clear
**Kids:** Andreas, Elias. Mechanical: fail **1** (preheader names a TeamSnap invite the body never shows), rows **5**.

### Checker logs (uid 41c6f0d2)

- brief `events=0 actions=11 conserved_actions=1`
- findings=2 `{marketing: 1, sensitive_detail: 1}` acting=2
- applied `{hide: 1}`
- No `[check-evidence]` cap. Excerpt **unmeasured**.

### Parent read vs yesterday HTML (`e147e24f`)

Graded from Resend **HTML**, not the plain-text dump (that dump named CREA camps the HTML never showed).

Not a pause. Quiet letter, same as yesterday. Strep watch, PS 102 orientation, Catamount RFID, and Muddy Paws are in. Urgent Care balance and Flying Deer immunizations are folded under Setup steps, not gone.

**Preheader** names a TeamSnap invite from Karina. That row is not in the body (hide=1 marketing). Same leftover-summary class as Ben / Blair / Courtney / Danielle. Morning call stands.

Claude KEEP (comment 5435920341). `TeamSnap` and `Karina` each appear **exactly once**, both in the preheader, neither in any row. Same **cites-an-event-it-did-not-render** class as Jenna's first day. Subject says *“Your day's clear”* over an unpaid urgent care balance because the suppress-that-line guard only fires for a to-do **dated today**; hers are all undated. Urgent care + immunization are folded under **Setup steps**.

That TeamSnap miss is **true of this held file**. It is **not** true of the letter she received.

### Live 7am (the letter she actually got)

Resend `92dee1e2-d32e-4355-ad35-8ad7937b82b8`, delivered 7:06am ET. Subject *Your day's clear · Aug 27*. Graded HTML. Co-parent Karina got the same subject (`395100c0`).

**TeamSnap is a row.** Title *Download TeamSnap ONE and accept the invite for Elias* (Elias pill). Detail: *Karina added you as a contact; sign in with zrousou@gmail.com to get his schedule.* Open on the source email. Preheader still names Karina / TeamSnap — now it matches the body.

HTML to-dos (6 open):

1. Pay Centers Urgent Care outstanding balance (Family) — **its own title**, first on the list. Shadow had this buried under Setup steps.
2. Setup steps (Family) — immunization + Andreas Catamount RFID as sub-lines. A parent scanning titles still sees only “Setup steps.”
3. Monitor Elias (and Andreas) for strep
4. Reply to Muddy Paws
5. Watch PS 102 kindergarten virtual orientation
6. Download TeamSnap ONE…

**Shipped as graded:** subject *Your day's clear* over an unpaid bill (every to-do undated). Setup steps as a row title. **Did not ship as graded:** the missing TeamSnap row.

Claude: 6 rows / 7 tasks vs the shadow's 5. Confirmed. The extra one is the thing the preview said was gone.

### Gate-shaped

Not a pass. Excerpts unmeasured. Preview ≠ delivered.

---

## Roster close

All 19 letters are in. Live still `8c4418f8`. Pause off. Quote-verify and uncertain-class still off. Excerpts unmeasured on every family (`[check-evidence]` only logs the 40-row cap; no cap line tonight). A/B endpoint is on this PR, not live — do not deploy to run it.

**Claude: send the 7am wave. 19 KEEP, no holds.** Then post-wave (comment 5438512364): the wave sent; Silnicki got a letter; **zrousou's delivered HTML is better than the shadow** (TeamSnap is a row). Confirmed here on Resend HTML `92dee1e2`. Jenna's first-day miss **did** ship (`abb0bcce`). Subject *Your day's clear* and the Setup steps title also shipped.

Andrea Labor Day no-school remains the confirmed *held-file* loss vs yesterday HTML. Not re-graded on today's live send — she is not 7am. Yesterday she landed 8:07am ET (`4c8291c2`). Danielle Hoffman yesterday 8:02am ET (`538c192f`). Courtney and Ashley Russo are 10am ET (yesterday 14:06–14:07 UTC). Not misses.

Claude closed that caveat (comment 5438634762): **all 19 graded families are accounted for** — fifteen delivered in the 11:00 UTC wave, four on later slots. Do not chase Andrea or Danielle Hoffman as 7am misses.

Nothing merged. Nothing deployed. Do not merge PR 181.
