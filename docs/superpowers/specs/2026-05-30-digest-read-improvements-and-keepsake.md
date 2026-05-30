# Digest read-improvements + end-of-year keepsake — design spec (2026-05-30)

## Why
Live engagement data (see `docs/FEATURE_IDEAS_2026-05-29.md` + memory `digest-revealed-behavior`)
shows DailyNest is consumed **read-only**: 78% open, ~19 unique clickers/week, #1 action is
"See email" (parents jump to the real message), "+ Calendar" effectively dead, 61% never open the
dashboard. The bets below make the **read** better and add an emotional retention hook — without
adding anything new to click. All three digest changes ship **gated to `alixgrosbard@gmail.com` only**
for first-on-self testing; the keepsake ships first as a hand-built preview (no deploy).

## Scope (this spec)
Three additive digest-render changes + an end-of-year keepsake. **Out of scope:** byte-level
truncation / Gmail-clip fix (separate reviewed follow-up — a wrong truncation hides a real item);
any `claude_parser.py` change (inline answers reuse already-extracted fields only).

### 1. "Needs you" — pinned open-decisions block
- **Behavior:** a short block at the very top of the digest listing the user's *standing* open
  decisions — pulled from the DB, not just this run — so a still-open RSVP keeps showing until handled.
  Closes the orphan-bug class (Mia/Sheera: action_items created May 8, still `dismissed_at IS NULL`,
  silently stopped rendering).
- **Data source:** `action_items` for the user where NOT dismissed (`dismissed_at IS NULL`),
  NOT done (`done_at IS NULL`), not hidden, with a parseable `deadline`. New read-time getter in
  `database.py` (e.g. `get_open_decisions(user_id)`); no schema change.
- **v1 limits:** deadline within next ~10 days OR overdue ≤ a few days; cap ~5; de-duped against the
  dated list below (same item never appears twice).
- **Overdue rule (resolved):** show overdue items a few extra days with gentle copy
  *"(due Fri — still open)"*, then drop.
- **Render:** new section emitted at top of `_generate_html_v2` (`digest_sender.py:2000+`), before the
  dated buckets assembled in the v2 render pipeline (`digest_sender.py:3998-4197`).
- **Risk:** LOW — additive; removes/hides nothing.

### 2. Inline answers — the decisive detail, in the row
- **Behavior:** surface the one fact that today forces a "See email" — what to bring, the dollar
  amount, the RSVP-by date — into the row text/eyebrow. Only when present + confident; otherwise the
  row is unchanged and "See email" remains the fallback.
- **Resolved:** only surface when extraction is confident; never guess (a wrong amount inline is worse
  than none).
- **Data source:** already-extracted fields — `items_to_bring` (already attached to event rows),
  `deadline` (already an eyebrow), plus amount where the parser already captured it. No new parser work.
- **Render:** extend `_v2_render_action_row` (`digest_sender.py:3158-3282`) and
  `_v2_render_event_row` (`digest_sender.py:3284-3577`) to print the detail line.
- **Risk:** LOW-MED — render-only, but trust-sensitive; gate behind a confidence check + the
  per-user allowlist; verify on a real send before exposure.

### 3. Safe reorder
- **Behavior:** float decision/deadline ("Needs you") items toward the top of each dated section.
- **Explicitly NOT included:** byte-level truncation (held).
- **Render:** ordering step within the v2 render pipeline (`digest_sender.py:3998-4197`).
- **Risk:** LOW — ordering only; nothing dropped.

### 4. End-of-year keepsake ("Jack & Lucie's school year, in moments")
- **Preview-first (this session, no deploy):** hand-built brand-correct recap from Alix's real digests
  so she judges voice/format. Productionization gated on her approving the format.
- **Production (follow-up):** its own email (not a daily-digest section). Curation gate = items
  tagged to a real kid AND `memory_type='milestone'` from `child_history` (write path
  `database.py:~6713`). Reuses brand shell + `SATURDAY_RECAP_CLOSERS` voice.
- **Data limitation (honest):** `child_history` only spans since signup, so "the year" = "the stretch
  we tracked." Frame the recap so that reads as intentional ("your DailyNest year"), not thin.
- **Fix first:** the possessive-spacing bug ("Bodie 's" / "Jack 's") in the "Memory kept" render.

## How it ships safely
1. **Preserve in-progress SMS work:** the uncommitted changes on `feature/sms-capture` (web_server.py,
   database.py, tests) get committed to that branch (WIP) or stashed — they ship with NONE of this.
2. **Clean base:** build these on a new branch off `origin/main` (what prod runs), so only these
   changes deploy.
3. **Gating idiom:** small allowlist constant + gate fn returning True only for
   `alixgrosbard@gmail.com` (mirror the `FIX_IT_ALLOWLIST` / `_compute_*_enabled` pattern; user email
   is cached as `self.user_email` in `DigestSender.__init__`, `digest_sender.py:749-766`).
4. **Verify before exposure:** test-send the rendered digest to Alix and confirm via
   `/admin/last-digest-html` BEFORE the live 7 AM send. Then push to main.
5. **Per-commit approval** (standing rule) provides the review checkpoints.

## Verification
- Unit/render tests for the new getter + each render branch (follow existing `tests/` patterns).
- A real test-send to alixgrosbard before the next 7 AM digest.
- Confirm no other customer's render path changes (allowlist-gated).
