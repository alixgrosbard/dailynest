# Grades — held 7am letters, 2026-08-27

Live: `8c4418f8`. Checker evidence **on**. Quote-verify **off**. Uncertain-class **off**. `DIGESTS_PAUSED` **not** set.

No 7am letters have gone out yet (this file started ~1:05am ET). Last night's 7pm wave is not a 7am evidence test.

`persist=false` previews do **not** write Hidden-footer rows, so "Left out" on these files is not comparable to a real send. Compare titles to yesterday's **Resend HTML** instead.

Excerpt count from live logs: `[check-evidence]` only prints when the 40-row cap is hit. No cap line ≠ zero excerpts and ≠ excerpts landed. Unmeasured unless named below.

---

## alixgrosbard@gmail.com

File: `letters/2026-08-27T050555_alixgrosbard.html`
Built: 12:59am–1:05am ET. persist=false, send=false, days=2, memory=1.

**Subject (what she'd see):** Coming up: New York Empire Baseball Wed + 28 more
**One thing today:** Schedule back-to-school physicals and submit any required school or sports forms.
**Receipt:** We read 88 emails.

### Mechanical (`letter_grader`, roster Jack / Lucie)

fails **2**, warns **0**, rows **29**

- fail `duplicate_rows`: Pre-K Transition, Whole Group 8:45 am listed more than once
- fail `duplicate_rows`: Pre-K Regular Schedule Begins listed twice (one with the clock from Remember)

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

- **Ramapo Country Day Camp: last day** (Fri Sep 4) — gone. That is a real kid day. Checker had one `stale` finding and hid 4 rows. This is the one that would make us pause if we were sure the checker ate it. We are not sure: Remember did not re-add it either, so the writer may have dropped it. Still the wrong direction if the checker hid it.
- **Picture retake day moved to Thu Oct 22** — gone.

**Still in, and shouldn't be a kid to-do:** Dunk tank volunteer slot (Jack's dad), Sat Oct 17. Adult volunteer. Evidence-on did **not** hide it (store floor may have protected it). Same row was in yesterday's letter.

**Duplicates a parent would notice:** Lucie's Pre-K transition days stacked (whole-group 8:45 am more than once). Regular schedule begins twice on Tue Sep 22.

**Stale leftover in To do:** "Watch for mid-August email from New York Empire Baseball" — it is Aug 27.

**One thing** is a real form (physicals), not a quiet line over a today deadline. Fine.

**Times:** Mattheo 12 pm, Pre-K clocks on several transition days. Indigenous Peoples' Day stayed Mon Oct 12 (not invented).

### Left-out vs yesterday

Yesterday Resend HTML: no "Left out" line (count **0**).
This preview: no "Left out" line. **Not a fair comparison** — persist=false does not write the footer. Checker still hid 4 and folded 5 in this render.

### Gate-shaped (this family only)

Cannot run the real A/B on live. From this one letter: the checker **did** act (4 hides / 5 folds). Newly-disappear count vs a true off-side brief is **unknown**. Excerpts **unmeasured**. **Not safe to call a pass.**
