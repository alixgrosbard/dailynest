# DailyNest Digest-Quality Code Audit — 2026-05-29

> **Audit target:** `main` @ `ecae5ff` ("B-27/28/29/30: read .ics + .docx + .xlsx + image attachments").
> Run from a read-only `git worktree` of `main` (the audit was requested from `feature/sms-capture`, which
> forked before the entire digest-quality body of work landed — see "Branch finding" below).
> **Method:** orientation map (6 readers) → adversarial verification (13 candidates, each told to *refute*) →
> TDD fixes (failing test first) → full-suite regression. Every fix committed locally on
> `audit/code-quality-2026-05-29`; **nothing pushed.**

---

## Explain-it-like-I'm-5

Every morning a little machine reads all of a parent's school/kid emails and writes one tidy note:
"here's what's happening, here's what you need to do." That note is the whole product.

This audit was a **safety inspection of that machine** — not new features, just checking it doesn't
*quietly lie*. Five questions, and what we found:

1. **Does it ever skip an email and not tell anyone?** Yes — two spots could throw away a whole *stack*
   of emails on a hiccup, silently. **Fixed** (the scanner now keeps them; the parser now leaves a trail).
2. **Does it put the right kid's name on the right thing?** Mostly — but "early dismissal for all grades"
   could get tagged to one kid, and a kid's own "Family Friday" class event got wrongly relabeled "Family."
   **Both fixed.**
3. **Does junk mail sneak in?** Rarely — but the reverse was happening: a real Chuck E. Cheese *party
   confirmation* was being hidden as junk. **Fixed.**
4. **If a parent fixes/keeps something, does it stay fixed?** No — the machine would re-hide it the next
   morning. **Fixed** (it now remembers the parent's choice).
5. **Does it ever send the same note twice?** It could, after a database hiccup. **Fixed.**

Bottom line: the machine was basically honest, but it had a handful of quiet edge-case failures. Those are
now fixed, each with a test so they can't come back. Nothing here was an everyday, every-customer failure.

---

## Top-level summary

**Verdicts:** 13 candidates verified. **8 confirmed real bugs (all fixed, TDD).** 5 refuted as
intentional / already-defended / theoretical (a good sign — the adversarial pass earned its keep and the
report isn't padded with false positives).

### Top fixes shipped (8 + 1 polish, local commits only)

| # | Sev | Fix | Commit |
|---|-----|-----|--------|
| V2 | P2 | **Scanner fails OPEN** on a classify-batch error (was silently dropping up to 50 AI-needed emails). Also **resurrected `test_smart_scanner.py`** (dead on main → scanner had zero live coverage). | `b8c528d` |
| V5 | P2 | **User-kept lock**: an un-hidden item is no longer silently re-hidden on the next scan. | `434f5d6` |
| V1 | P2 | **Parser batch-drops are now durable + greppable** (`DROPPED_BATCH`/`TRUNCATED_BATCH`) instead of vanishing silently. | `9ac6271` |
| V3 | P2 | **Per-item failure isolation** for action-item persist (one DB error no longer ships the raw, unfiltered list). | `be99b22` |
| V4 | P2 | **Post-send bookkeeping can't flip a delivered digest to `failed`** → kills the catch-up double-send. | `68868e7` |
| V11 | P2 | **timezone-aware "today"** via shared `time_utils.today_iso(tz)` — west-of-UTC evening users no longer lose same-day events. | (shipped, follow-up) |
| V8 | P3 | `schedule_changes` now run through the all-school reroute (no more "early dismissal, all grades" on one kid). | `ea9c63c` |
| V10 | P3 | A3 pre-send converged with `is_all_school_title` — stops over-flipping kid-specific "Family Friday" titles, and gains broader coverage. | `3a95fe3` |
| V7 | P3 | Removed bare `chuckecheese.com` from the parser marketing list — real party confirmations stop being soft-hidden. | `ea9c63c` |

### Top items deferred (with reason)

1. **V11 — naive `datetime.now()` past-event gate (P2, real) — NOW FIXED (follow-up commit).** West-of-UTC
   users on an *evening* digest could lose same-day events (Render runs UTC; late in the UTC day "today"
   rolls forward). Fixed via a shared `time_utils.today_iso(tz)` / `local_now(tz)` helper threaded through
   the parser's past-date filter, the parser prompt's "TODAY'S DATE" strings, the two date-math helpers, the
   greeting date, and the three `main.py` persist/scan gates; each parser now receives the parent's IANA
   timezone (`users.timezone`, default Eastern — matching the scheduler's own default). NOTE: the 90-day
   learned-patterns cutoff was intentionally LEFT on UTC because it matches SQLite's UTC `CURRENT_TIMESTAMP`.
   Covered by `tests/test_timezone_today.py` (tz math + a frozen-clock parser test proving a Pacific 7 PM
   user keeps a same-day event while the UTC path drops it).
2. **V1 split-retry recovery.** V1 made truncated/errored batches *observable*; the *recovery* (halve the
   batch so its JSON fits under `max_tokens` and re-extract) needs a hot-loop refactor with correct
   per-sub-batch source attribution. Documented; deferred.
3. **V4 catch-up reconcile (belt-and-suspenders).** The shipped guard removes the trigger. A second layer —
   have catch-up skip re-dispatch when a same-day `digest_history` row already exists — is a good follow-up.
4. **V5 bulk path.** Apply the same `user_unhidden_at` guard to the `/admin/reattribute-all` re-hide UPDATE
   for consistency (operator-triggered, low frequency).
5. **Admin route tests** (`/admin/reattribute-all`, `/admin/forget-emails`) and the **Tier 2.1 in-cascade
   test** — real coverage gaps, but the endpoints were *refuted* as scale/risk concerns (V13), so lower
   priority than the correctness fixes above.

### Confidence level

**"System is solid (post-fix); for current scale it works."** Pre-fix it was closer to *"several real but
low-frequency silent-degradation bugs."* None were everyday, every-customer failures — every confirmed bug
required a specific trigger (an API hiccup, a DB-lock under write contention, a west-of-UTC evening user, a
lopsided multi-kid household with a specific title, or a parent who recovered an item and then re-scanned).
The recent digest-quality work (attribution_rules, grade-mismatch, hidden footer, marketing suppression,
dedup) is well-built and well-tested; the integration test composes the two validators correctly. **No
ship-freeze.** The one P2 I deliberately deferred (V11 timezone) has since been fixed in a follow-up
commit — so all confirmed audit bugs are now resolved.

### If I were paying $240/year, am I getting what I paid for?

Honestly — yes, with caveats. The core promise (one accurate morning briefing) is delivered on a normal
day; the bugs I found were edge-case *silent* degradations, not the everyday experience. The three that
would actually have bitten a paying parent: an email silently dropped on an API hiccup (V2/V1 — rare but
*invisible*, which is the worst kind for a trust product), a correction that didn't stick (V5 — erodes
trust for exactly the engaged users who bother to fix things), and an occasional double-send (V4 — annoying,
not dangerous). All three are now fixed with regression coverage. The real caveat isn't a bug — it's
**observability** (Track 7): the system mostly `print()`s to stdout, and per the latest usage data the
digest is read-only and 61% of users never open the dashboard, so a *new* silent bug wouldn't be reported
by users — it would just quietly cost you a renewal. V1 added the first greppable failure markers; that
instinct should be extended. **Net: a fair-value product that just got materially more trustworthy, with a
clear, short list of follow-ups.**

---

## Baseline (regressions are unambiguous)

`main` @ `ecae5ff`, system `python3` 3.9.6:

| | Before audit | After audit |
|---|---|---|
| passed | 695 | **720** (+25: resurrected scanner suite + ~17 new audit tests) |
| failed | 20 | **19** (8 `test_web` + 11 `test_digest`, all pre-existing & owner-flagged out of scope) |
| errors | 8 (all `test_smart_scanner`) | **0** (resurrected) |
| xfailed | 2 | 2 |

**No new failures or errors introduced by any of the 9 fixes.**

---

## Track 1 — End-to-end pipeline traces

Four representative emails traced scanner→parser→validators→persist→render. Key silent-disappearance points:

- **ECFS newsletter + PDF (school-wide event in the PDF).** Admitted at Tier 3 (school-token); PDF text
  appended pre-parse (fail-open if pypdf missing). Disappearance points found: **(a)** a marketing-flagged
  item is excluded from BOTH the digest body *and* the hidden footer (`get_hidden_items_for_user_since`
  filters `hidden_reason != 'marketing_sender'`) — intentional for junk, but it means anything mis-classified
  as marketing vanishes with zero trace (this is exactly why **V7** matters and why the marketing detectors
  must stay conservative); **(b)** the **newsletter second pass truncates `body[:12000]` head-only** while
  the main pass keeps head+tail — a school-wide date in the *tail* of a long PDF newsletter can be missed by
  the very pass meant to catch every dated bullet. *(New finding, P2, documented — related to V1's truncation
  theme; not fixed this round.)*
- **Paperless Post invite (date in body).** Admitted via kid-name / activity tiers; extracted as event or
  (no date) as an action item. Clean.
- **Chuck E. Cheese marketing.** `mg.chuckecheese.com` dropped pre-AI at Tier 2; **bare `chuckecheese.com`
  party confirmations** were admitted by the scanner but then soft-hidden by the parser — **fixed by V7.**
- **Camp Walden + `.ics`.** `.ics` parsed into events; admitted via activity-platform / keyword tiers. Clean.

---

## Track 2 — Silent-failure hunt (verdicts V1–V6)

- **V1 (P2, fixed)** — parser silently dropped a whole batch on API error / truncated JSON. Now durable +
  greppable. `9ac6271`.
- **V2 (P2, fixed)** — scanner fail-closed dropped up to 50 emails per failed classify batch. Now fail-open.
  `b8c528d`.
- **V3 (P2, fixed)** — action-item persist shipped the raw list on a single DB error. Per-item isolation.
  `be99b22`.
- **V4 (P2, fixed)** — delivered digest marked `failed` by post-send bookkeeping → double-send. Guarded.
  `68868e7`.
- **V5 (P2, fixed)** — un-hidden item silently re-hidden next scan. `user_unhidden_at` lock. `434f5d6`.
- **V6 (P3, refuted — already defended)** — `confirm_event` ignores `rowcount`, but the `/add/<event_id>`
  route fetch-or-404s first, so a 0-row UPDATE is unreachable; no duplicate calendar add. (Independent
  double-click TOCTOU race noted as a *separate*, theoretical concern; and +Calendar is low-usage per the
  latest data, so low priority.)

---

## Track 3 — Interaction bugs between recent changes (V5, V9, V10, V12)

- **V5 (fixed)** — the resurrection scenario (un-hide / re-attribute then re-scan). Re-attribution half was
  *refuted* (already defended on the automatic pipeline); the un-hide half was real and is fixed. The canary
  test only covered the *dismiss* path, which created false confidence — now covered for un-hide too.
- **V9 (refuted — benign)** — grade-mismatch (6b) before all-school (6c): the item is hidden either way; only
  the footer's kid-pill differs (cosmetic). The retroactive path filters `hidden_at IS NULL`, so forward and
  retroactive can't disagree. `test_grade_mismatch_guard.py:174` already pins order-independence.
- **V10 (fixed)** — A3 vs `attribution_rules` phrase-set drift. **Note:** the audit's first-pass fix
  suggestion was wrong (verified against the real `^family` regex) — corrected to converge on
  `is_all_school_title`. `3a95fe3`.
- **V12 (refuted — intentional)** — EXCLUDE-beats-learned-binding precedence is documented anti-leak intent
  and doesn't collide with real school/activity senders; the skip-TTL "refreshes on every rejection" premise
  is contradicted by control flow (skip-dropped emails never reach the learner). Optional defense-in-depth
  (domain-scoped Tier 2 match) noted, not shipped.

---

## Track 4 — Test-coverage gaps with real risk

- **Closed:** `test_smart_scanner.py` resurrected (was dead — scanner had zero live coverage); fail-open
  contract pinned; `_build_user_context_block` now covered. New regression tests for V1/V3/V4/V5/V7/V8/V10.
- **Open (deferred):** route tests for `/admin/reattribute-all` + `/admin/forget-emails`; a test proving the
  Tier 2.1 marketing prefilter actually runs *in the cascade* (not just the pure function); attachment
  extractors (`.docx`/`.xlsx`/OCR) remain untested — the OCR path needs the `tesseract` system binary that
  CI can't `pip install`, but `.docx`/`.xlsx` *could* be fixture-tested and aren't. Documented.

---

## Track 5 — Performance + scale at 10× (47 → 470 users)

**The headline scale concern was refuted (V13).** `/admin/reattribute-all` runs under the real
`gunicorn --timeout 240`... *no* — the real timeout is **600s** (`render.yaml:25`); the candidate assumed
240. The per-user loop does only indexed SELECTs + pure-CPU regex (no network/AI), so it finishes well
inside budget even at 470 users. **No fix shipped because there's no break at target scale.** Genuine
watch-items (documented, deferred): it has **no resume cursor** (a much-higher-scale or mid-run-crash
concern), returns HTTP 200 on partial failure, and its docstring cites a stale 25s/240s budget that should
be corrected. Other scale notes: the parser's ~13k-token prompt × batches is the dominant cost-per-digest
(measure before optimizing); the scanner's per-message metadata fetch is serial (fine at current scale).

---

## Track 6 — Production verification

**Deferred to 2026-05-30 by owner request** (this *is* the owner's "pull real digests and look for mistakes"
task). After the audited fixes deploy, sample real digests via `/admin/digest-audit` +
`/admin/inspect-emails` and look for attribution mistakes / missing content / marketing leakage. The admin
key was provided in chat for a one-time pull and **was not persisted** by this audit; mechanism + key
handling to be confirmed with the owner (the key will be rotated afterward). This is the real test of
whether attribution quality is good on *live* data — the code audit can only prove the machinery composes
correctly, not that the model's extractions are right.

---

## Track 7 — Methodology + observability

The pervasive pattern is `print()` to stdout, not greppable structured logs. Combined with the latest usage
finding (digest is read-only; ~78% open but only ~19 click; 61% never visit the dashboard), **users won't
report silent failures — they'll just churn.** So silent-failure *detection* matters more here than in a
typical product.

- **Added this round:** greppable markers `[parser] DROPPED_BATCH` / `[parser] TRUNCATED_BATCH` /
  `BATCH_JSON_MALFORMED` + a per-run `_dropped_email_ids` counter (V1); a fail-open scanner log (V2).
- **Still missing (cheap, recommended):** record the parser's `_dropped_email_ids` count onto the
  `digest_jobs` row so `/admin` can surface "digest N shipped degraded"; greppable markers for
  attribution reroutes, marketing suppressions, and hidden/dismissed-resurrecting events; a daily count of
  digests that shipped with a non-empty drop list. **How we'd detect a new bug in 24h today:** mostly we
  wouldn't, unless it raised an exception that marked a `digest_job` failed. That's the biggest gap — not a
  bug, but the thing most likely to let the *next* bug hide.

---

## Appendix — refuted candidates (investigated, not bugs)

V6 (confirm_event / duplicate calendar — already defended), V7-as-stated (three marketing detectors are
layered by design, not drift — only the one bare-domain polish was real), V9 (grade-vs-all-school precedence
— benign), V12 (scanner tier ordering + skip-lock — intentional; mechanism contradicted by control flow),
V13 (admin endpoint scale — theoretical; premise rested on a wrong 240s timeout). Distinguishing these from
the 8 real bugs is the point of the adversarial pass — the report is not padded.
