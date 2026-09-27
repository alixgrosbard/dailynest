# Write the letter once. Send those words. Never again at send time.

**Status:** building. Code default OFF. Do not flip until after tonight's 7pm ET wave.
**When this was written:** 5:48pm ET Sunday Aug 30, 2026.
**Next customer wave:** 7pm ET tonight (~15 families). Then 7am ET Monday (~47 on a 7:00 clock).

Cursor Task: every letter is built early, checked, then those exact words go out.

---

## Pushback — read this first

The thing you want that is right: **stop writing a new letter at 7am and at 7pm.** Write it once, early. The checker edits it. A person can still fix it. At their time, send **that** version. Felicia and Maisie both got a different letter than the one that had been sitting there. That is the bleed.

These next parts are wrong, and doing them would bleed more:

1. **You are not the reviewer for 50 families.** You already said that. A person in the loop for every letter is how letters go out late or not at all. The checker edits. Silence sends. A person can still tap a bad one. That hatch stays.

2. **"Perfect" is how we built the waiting room.** We parked letters, waited 45 minutes, and shipped the same letter. Betty. Cut that. The bar is: one write, checked, those bytes. Not a second human grade of the whole fleet.

3. **Writing it three hours earlier would not have saved Felicia.** The checker hid Adaleigh's FFA meeting. The parked letter would have been the broken one. We would have sent a polished wrong letter on time. The school-row rule has to hold **in the parked letter**, not as a 7:13am surprise.

4. **Do not try to freeze tonight's 7pm wave in the next hour.** About 15 families, all established, none on the first-two freeze. Building them now on the one web box is the same shape of job that killed letters on Aug 26. Some would park, some would still write at 7pm, and a restart would kill whoever was mid-write. Tonight 7pm still goes out the old way. We do not restart the site into that wave.

5. **If the early write misses, sending nothing is also churn.** The rule is not "no letter unless a person blessed it." The rule is **one write**. If the early write failed, write it once more and send **that**. Never a third "scheduled" render at 7:00.

6. **The letter ledger is the memory. This is the send path.** Rows vanishing overnight (27%) is the ledger. This plan does not wait for that. It also does not replace it. Park-and-send still re-derives from scratch each morning. It only stops the 7:00 rewrite of a letter we already had.

---

## What a parent should feel

She never gets a 7:00 letter that is a different document than the one that existed at 4:00. If we had to change a line, that change is in the parked copy. If we did not finish the early copy, she still gets a letter — from a second early write — not from a surprise render while the send clock is firing.

---

## Tonight, then the rest of the week

| Wave | When | What happens |
|---|---|---|
| **Tonight 7pm ET** | 23:00 UTC, ~15 families (12 New York at 7pm, plus Chicago 7/8pm) | **Let it send.** Do not deploy. Do not start 15 writes on the web worker. Zero of these families are in the first-two freeze. |
| **Tonight after that wave** | After 12:00am ET / once 23:00 UTC is clear. Prefer 10pm–2am ET (02:00–06:00 UTC quiet) | Ship the code + flip. Overnight tick writes **Monday 7am**. |
| **Monday 7am ET** | 11:00 UTC, ~31 New York + others on a 7:00 clock | First morning the whole 7am group can go out as parked bytes. |
| **Monday 7pm ET** | 23:00 UTC | First evening the 7pm group is written around 4pm, parked, sent at 7. |

Do not deploy 11:00–12:00 UTC or 23:00–00:00 UTC. Saving an env var restarts the box. The flag flip is the same restart as a deploy. Fold them into **one** quiet-window restart.

---

## How it works (plain)

We already have this for a new family's first two letters. It is too small, and it still lets 7:00 write a fresh letter if the park is missing.

Widen it to **every active family, every day**, both morning and evening.

1. **Write early.** One family at a time on the web box. Morning people: start in the quiet night, hours before 7am. Evening people: start about three hours before 7pm so the day's school mail is in it. (If we wrote 7pm letters at 4am, we would miss the whole school day. That is not allowed.)
2. **Check and edit.** Same writer, same checker, same first-two careful read for new families. The parked HTML is the letter.
3. **A person can still fix a line** at the freeze page. What is stored is what sends.
4. **At their time, send those bytes.** The 7:00 job does not write. It sees a parked letter and stands down. The one-minute sender sends the snapshot.
5. **If the early write never happened,** do not write at 7:00. Write once (recovery), park, send that. Same path. Never a scheduled surprise.

Rollback: unset the new switch. First-two freeze stays as it is today.

Sunset: when the letter ledger is the live letter, this park is the send wrapper around it, or it deletes. It is not the memory engine.

---

## What we will not change in this ship

- Felicia's missing FFA line (that is a redo of her letter, separate).
- The six trials with no Gmail.
- Overnight row-loss (ledger).
- Moving digest work off the web worker (convergence B7). Extra cost is fine until then. We still **serialize** so we do not take the site down.

---

## Build order

### 1. One switch: every family, not just the first two

New switch, default off, sits on top of the freeze we already have.

When on:

- Candidate list is every active, onboarded family. Drop "signed up in 30 days" and "fewer than two letters."
- The writer stamps "park this" on every freeze write, not only letters 1–2.
- The 7:00 job never writes for those families. Only the freeze write may write. Admin send stays an explicit override.

Tests: an established family (20 letters) is eligible three hours before their slot; a 7pm New York family is eligible at 4pm ET and not at 10am ET; flag off is byte-identical.

### 2. 7:00 / 7:00pm never writes

Today: no parked letter → the slot writes a new one. That is the surprise.

When the switch is on, `scheduled` / `catch_up` / ordinary recovery **do not call the writer**. They skip. The freeze tick (or a freeze-shaped recovery) is the only writer.

If a parked letter is waiting, skip as today.

If there is no parked letter and their time has come: one freeze write, even if we are inside the "too close" margin, then send those bytes. Cap still two freeze attempts per family per local day.

Tests: scheduled job with no hold does not send mail; freeze write still parks; a discarded park rebuilds via freeze, not via scheduled.

### 3. Do not send early if park fails

Today: if the park stamp is lost, the freeze write **sends immediately** (hours early). That is also a surprise.

When the switch is on: park failure does not send. The job fails. The next tick retries. Delivery still happens through the slot sender once a park exists.

### 4. Evening vs morning lead

- **Evening (7pm local):** keep ~3 hours. Needs that day's mail.
- **Morning (7am local):** 5–6 hours is fine (quiet night, little new kid mail). Puts the 7am ET pile inside 02:00–08:00 UTC.

Still one family at a time, two dispatches per five-minute tick. 31 New York 7ams fit in the quiet window. 15 evening families fit in a 3-hour afternoon lead.

### 5. Quiet-window ship

Code on `main` first. One restart in 02:00–08:00 UTC with the switch on. Confirm `/health`. Confirm the freeze tick names Monday 7am families. Do not flip during tonight's 7pm wave.

---

## Done looks like

- A 7pm family: parked HTML at ~4pm, same HTML in the Resend mail at 7pm. Grade the HTML.
- A 7am family: parked HTML in the quiet night, same HTML at 7am.
- Killing the parked row and watching 7:00 does **not** produce a new letter. It writes once more, parks, then sends.
- Flag off: only first-two families freeze, as today.

---

## Risks

| Risk | What we do |
|---|---|
| 15 evening writes on the web worker at 4pm | Keep two-at-a-time. Do not thread fan-out. |
| Restart during a freeze write | Same as today: the job dies. Recovery freeze-writes once. Slot still does not surprise-render. |
| Parked 3-hour-old letter misses a 5:30pm email | True. Same as first-two freeze. Evening lead stays short on purpose. |
| Checker still hides a school row | Separate. This plan stops the second write. It does not make the checker honest. |

---

## Not in this plan

Hand-editing Felicia. Reconnect mail for the six. Ledger W4. A founder email for every parked letter (you asked not to be mailed).
