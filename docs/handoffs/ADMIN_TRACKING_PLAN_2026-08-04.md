# Admin tracking upgrade — plan for execution

**Written 2026-08-04. Founder ask, verbatim goals:**
1. Track who has entered kid info (name/school/grade) — specifically the cohort who signed up BEFORE those fields were required at onboarding, who got the email blast asking them to fill it in.
2. Track who signed up for the SMS feature.
3. Clean up false/misleading admin alerts.
4. Some kind of per-user quality score or open rate.
5. General: make /admin maximally useful for tracking as the school year begins.

**Executor: a Sonnet session. Read CLAUDE.md first. Deploys are manual; push to main, founder deploys. Log every shipped piece to the Production Log AND tick/add Roadmap rows per the standing protocol.**

---

## Piece 1: Kid-info completeness card (the email-blast follow-up)

**What she needs:** a list, not a count. "Who has NOT filled in kids yet" is the actionable view — she may personally nudge them.

**Data already exists.** `children` table has `name`, `school`, `grade` per kid, `users` has `created_at`. The required-fields change shipped 2026-07-31 (`ONBOARD_REQUIRED_FIELDS`); anyone created before that date could complete onboarding with no kid/school/grade.

**Build:**
- New admin endpoint `/admin/kid-completeness?key=...` returning an HTML table (follow the existing `/admin/digest-audit` pattern): one row per active, onboarded user — email, signup date, # kids, # kids missing school, # kids missing grade, and a status bucket:
  - `complete` — ≥1 kid, all kids have school+grade
  - `partial` — ≥1 kid but missing school or grade somewhere
  - `none` — zero kids
- Default the view to the pre-2026-07-31 cohort (the blast recipients); `&all=1` widens to everyone.
- Card on `/admin` (admin_dashboard.html, near the funnel): three numbers — complete / partial / none for the cohort — linking to the endpoint. Numbers only, no new queries inline on the dashboard render path if it's already heavy; compute in the route that renders the card.
- Household-aware: kids live on the household state owner. Resolve membership the same way the dashboard route does (see `_resolve_state_owner_uid`) so a partner account doesn't show as "none" when the primary has the kids.

## Piece 2: SMS signup tracking

**The real opt-in is one thing:** `users.sms_opted_in_at IS NOT NULL` (the carrier-compliant form at /settings/account#sms-optin). Sends gate on it exclusively (verified in sms_moments.py). That's the number the card shows.

**FIRST, run one prod query:** `SELECT COUNT(*) FROM texting_beta_requests`. That table was written by the public /texting page and by an old onboarding text-reminders box (removed 2026-08-03 in the onboarding split). Rows there never converted to a real opt-in — nothing reads them for sends. The founder was told "there are two populations"; she rightly pushed back that there's one opt-in. Both true: one OPT-IN, but possibly a stranded request queue.
- If the count is 0 (or only founder test rows): build a single-number card, delete the two-population framing, done.
- If it's non-zero with real customers: those people typed a number expecting texts and never got any. Surface them as a follow-up list (email, phone last-4, when) and tell the founder the count before building anything fancier.

**Build:** card on /admin ("Texting: N opted in"), linking to `/admin/sms-signups?key=...` — email, phone last-4 only (never render full numbers on an admin page), opted-in date. Plus the stranded-requests list only per the query above.

## Piece 3: Alert cleanup (the false/misleading ones)

Do this as an AUDIT FIRST, fixes second. Known suspects, verified in code 2026-08-04:

- **"N need attention" (briefing card)** — `briefing_generator._customers_needing_attention` counts a success older than `ATTENTION_STALE_DAYS` as needing attention. A user on a WEEKLY digest schedule legitimately has 6-day-old successes; verify whether weekly/weekday users are being counted as stale (read `ATTENTION_STALE_DAYS` and check against `digest_frequency`). If so, make staleness schedule-aware (stale = missed their OWN expected cadence, not a flat N days).
- **Re-auth alert emails** — the session transcript shows duplicate "[DailyNest Alert] Digest paused for re-auth" emails for the same user minutes apart (timjasoncc, 23:47 and 23:54 on 08-02). Find the sender (grep `Digest paused for re-auth`) and add a per-user dedup stamp (once per re-auth episode, not per scan attempt).
- **"watching N" on the customer home** — known misleading (counts patterns that never act; household-scoping bug suspected). Already noted in the dashboard-mocks audit. Fix the count to Active-state patterns only, or kill the number.
- **Watchdog "missed digest"** — check whether it respects `pause_until` / `digests_stopped_at` / dead-token pause states before alerting; an intentionally-paused user showing as "missed" is a false alert.
- Sweep `/admin` for anything else that renders a warning color off a query the founder has learned to ignore — ask her for her list of "alerts I don't trust" before guessing beyond the above; log each as its own Production Log row (Type: Fix shipped or Diagnosis).

## Piece 4: Per-user engagement (open rate) + quality score

**Open tracking already exists and is populated:** `digest_history.opened_at` / `opens_count` are stamped by the Resend webhook (`resend_message_id` lookup). Nothing new to collect — just surface it.

- **Per-user open rate:** opens ÷ digests sent, last 30 days, from `digest_history`. Caveat to display in the UI: Apple Mail privacy proxies inflate opens; treat as relative signal, not truth. Good for ranking ("who never opens"), bad as an absolute %.
- **Per-user quality/health score — keep it dumb and explainable.** Do NOT build an AI scorer; compose 4 booleans she can act on:
  1. kid info complete (Piece 1)
  2. opened ≥1 digest in last 14 days
  3. no failed digest job in last 7 days (`digest_jobs`)
  4. not in re-auth/dead-token pause
  Score = count of true (0–4). Render as a dot row or /4 in a single `/admin/customer-health?key=...` table: one row per active customer — email, score, open rate, last digest status, kid completeness, SMS state, trial/paid state. **This table is the real deliverable of the whole plan: one page she scans daily in September instead of six.**
- Sort default: score ascending (worst first), tiebreak by trial-days-remaining so at-risk trials float up.

## Piece 5: September-readiness recommendations (opinionated, small)

- **Weekly cohort email digest to NOTIFY_EMAIL** (optional, ship last): counts only — new signups, completions of kid info, SMS opt-ins, health-score distribution WoW. She should not have to open /admin to know if the blast worked.
- **Don't build:** per-digest content quality scoring (the judge/QA cron already grades digests nightly — link its output into the health table rather than inventing a second scorer).
- **Funnel cards already shipping** (`onboarding_steps_last_14d`, added 2026-08-03) — surface on /admin if not yet rendered; it's in the health-metrics JSON but may not have a card.

## Execution order

1. Piece 3 audit (findings doc first, founder confirms which alerts to change)
2. Piece 1 (blast follow-up is time-sensitive)
3. Piece 2
4. Piece 4
5. Piece 5

## Rules for the executor

- Admin routes: gate on `request.args.get('key') == os.environ.get('ADMIN_KEY', '')`, fail-closed on empty; read-only SQL only in the new endpoints — no state mutation from a GET.
- No schema changes needed for Pieces 1, 2, 4 — everything reads existing tables. If you think you need a new table, stop and re-read the data section above.
- Never render a full phone number on an admin surface; last-4 only.
- Tests for each endpoint (pattern: `tests/test_admin_*.py` files) — at minimum the auth gate, the household resolution in Piece 1, and the two-population separation in Piece 2.
- The founder's admin key was pasted into a chat transcript on 2026-08-04 (and at least once before). **Rotation is already an open Roadmap item — treat it as blocking the end of this workstream:** rotate in Render (web + all cron services), confirm `/admin` works with the new key, then mark the row done.
