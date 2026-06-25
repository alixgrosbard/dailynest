# Judge fleet-flip + retroactive cleanup — runbook (2026-06-25)

Founder decision: turn the judge ON for all customers and clean the existing
marketing/junk backlog. Reviewer signed off (Gate #2 PASS, zero false-drops / 30
accounts). This is the step-by-step. Everything here is recoverable and reversible.

## What's already shipped (on `main`, deployed)

- **Judge consumer** (`judge_consumer.py`, wired in `main.py:run_digest_for_user`)
  — the one safe place that turns a judge verdict into a render action. Two
  Render env flags gate it, both read at call time (a dashboard flip takes
  effect on the next digest send, no redeploy):
  - `JUDGE_RENDER_ENABLED` (default OFF) — does the consumer run at all.
  - `JUDGE_RENDER_SHADOW` (default ON) — ON = practice mode (compute + log,
    change nothing). Set to an off-value (`0`/`off`/`false`) to APPLY.
- **Retroactive sweep** (`/admin/judge/dry-run-live?...&execute=1`) — runs the
  same judge over existing stored items and recoverable-hides its `drop`
  verdicts, so junk already sitting in digests (e.g. "1 Degree Celsius") gets
  hidden, not just blocked going forward.

The consumer contract (non-negotiable, already coded):
- `drop` → `mark_event_hidden`/`mark_action_hidden` (reason `judge_relevance`)
  → the existing "We hid the following items…" recoverable footer. NEVER deletes.
- Fail-open: any judge error/timeout/parse-failure → SHOW. Only `relevance=='drop'`
  hides. `self_sufficient==False` is NOT a drop signal.
- Over-blank guard: the judge may ADD/confirm a kid, never ERASE a confident
  prior kid.

## Step 1 — Flip to practice mode fleet-wide (Render dashboard)

On the `dailynest` web service → Environment:
1. Add/set `JUDGE_RENDER_ENABLED` = `1`
2. Confirm `JUDGE_RENDER_SHADOW` = `1` (or leave unset — it defaults ON)

This runs the judge on every digest in **log-only** mode. Nothing in any
customer's email changes. Watch the logs for the `[judge-consumer]` lines:

```
[judge-consumer] user=######## shadow=True judged=N show=.. compress=.. drop=.. hidden=0 ...
```

`hidden=0` is expected in shadow. Scan a few hours of these across the fleet for
any inbox where `drop` is implausibly high or a known-good item shows as a drop.

## Step 2 — If clean, flip to live (Render dashboard)

Set `JUDGE_RENDER_SHADOW` = `0` (or `off`). Now `drop` verdicts recoverable-hide
in the live digest. **One-switch rollback:** set `JUDGE_RENDER_SHADOW` back to
`1` — instantly reverts everyone to safe on the next send, no redeploy.

## Step 3 — Retroactive cleanup of the existing backlog

The endpoint (admin-key gated). Default is read-only; `&execute=1` applies the
recoverable hides. Conservative by default: items that smell real (had a kid, a
real date, or `activity_type=camp`) are SKIPPED — only clean junk is hidden.

Recommended order:

```
# 1. Founder, read-only preview (see what WOULD be hidden):
/admin/judge/dry-run-live?key=$ADMIN_KEY&user=alixgrosbard@gmail.com&limit=60

# 2. Founder, execute (recoverable-hide the junk on your own account):
/admin/judge/dry-run-live?key=$ADMIN_KEY&user=alixgrosbard@gmail.com&limit=60&execute=1

# 3. Eyeball your digest; the hidden junk lands in the "We hid…" footer (one-tap restore).

# 4. Fleet sweep (every active user, busiest-first) — run when you're watching:
/admin/judge/dry-run-live?key=$ADMIN_KEY&all=1&limit=60&execute=1
```

Each call returns a `job` token; poll `...&job=<token>` for the aggregate
(`hidden`, `skipped_maybe_real`, `drop`, etc.). The job store is in-memory, so
**don't redeploy mid-sweep** (a `git push` to main redeploys and kills the
running job). Re-running is safe — `mark_*_hidden` is idempotent and refuses
already-dismissed / user-kept rows.

## Known gaps (not blockers for the junk-hiding goal)

- **Privacy `shared_label` rendering is NOT wired into this consumer.** The judge
  computes a de-identified label for sensitive items (inhaler/EpiPen/financial),
  but the consumer only applies relevance (hide) + attribution (additive). The
  co-parent/nanny copy still renders the raw title for sensitive items — same as
  today, no regression, but the privacy win is a fast-follow (a `digest_sender`
  change, per `JUDGE_FLIP_CONSUMER_REQUIREMENTS.md` §3).
- **`maybe_real_dropped` items are skipped** by the retro sweep, so a small set of
  borderline drops stay visible. That's the safe direction; widen with
  `&include_maybe_real=1` only with eyes on it.

## Security reminders

- Rotate BOTH the admin key and the Anthropic API key after this session — both
  were handled in plaintext during the build.
- The Render MCP was erroring (400 on `list_workspaces`) at flip time, so the two
  env-var flips above must be done in the Render dashboard by hand.
