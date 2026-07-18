# Learned User Patterns (LUP)

A trust-first dismiss-learning system. DailyNest watches which kinds of items a user clicks Dismiss on, and after enough evidence, quietly stops surfacing those items in their morning digest. The user always sees what was filtered and can undo any pattern with one tap.

Replaces the killed "A1" sender-blocking system. A1 broke trust by acting on a small dismiss count against an entire sender domain (a few "PTA gala" dismisses silently muted the entire school's email). LUP fixes A1's failure mode with a feature-based architecture, rate-based math, and multiple user-visible safety nets.

## What it does, in one paragraph

Every night at **3am UTC**, a Render cron pings the web service. The web service walks every user, looks at the items they've seen (exposures) and dismissed (dismisses) over the last 90 days, groups those by **feature** (grade, activity type, kid match, item type), and decides per-feature whether the user's dismiss rate is high enough to start filtering. Patterns move through three states: **Observed → Candidate → Active**. Only `Active` patterns filter anything from a digest. The very first time a pattern goes Active, the user's next digest carries a one-line "Heads up — we noticed you skip X. Undo anytime in Settings." footer. They can revoke any pattern from `/settings/learning`.

## Current state (2026-05-23)

| Setting | Value |
|---|---|
| Feature gate | Universal rollout as of 2026-05-24. Gate function `_lup_user_in_allowlist` returns True for all users. `LUP_DIGEST_ALLOWLIST_INTENDED` frozenset (14 emails) kept as dead-but-parked rollback artifact. |
| Kill switch | `LUP_FILTERING_ENABLED` env var on Render web service |
| Nightly aggregator | `dailynest-lup-aggregator` Render cron, daily 03:00 UTC |
| Observed → Candidate cooldown | 3 days |
| Observed → Active cooldown | 6 days |
| Min exposures for promotion | 8 |
| Min raw dismiss rate (Candidate) | 50% |
| Min raw dismiss rate (Active) | 80% |
| Min baseline multiplier | 2× user's overall dismiss rate |
| Sparse-user floor | 5 total dismisses (below this, no promotion ever). Lowered 2026-05-23 from 10. |

## Architecture, end to end

```
┌─────────────────────────────────────────────────────────────────────┐
│ Inputs the aggregator reads (per user, last 90 days)                │
│                                                                      │
│   • Exposures  ← action_items + pending_events                       │
│       (every row the user could have seen)                           │
│   • Dismisses  ← dismiss_signals table                               │
│       (one row per Dismiss click in the digest)                      │
│   • Positives  ← engagement_events (event_type IN                    │
│       ('assigned','calendar_added','email_viewed',                   │
│       'item_edited')) UNIONed with attribution_corrections           │
│       (Fix-It edits where field_changed != 'removed')                │
└─────────────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────────────┐
│ Render cron @ 03:00 UTC daily                                        │
│   dailynest-lup-aggregator → /admin/lup/run-aggregator (paginated)   │
│                                                                      │
│   For each user:                                                     │
│     1. compute_user_pattern_snapshot()                               │
│          groups items by feature (grade, activity_type, kid_match,   │
│          item_type), computes exposure_count, within_pattern_rate,   │
│          weighted_within_rate, baseline_dismiss_rate, positive_count │
│                                                                      │
│     2. decide_pattern_transition() for each snapshot row             │
│          pure function — state machine                               │
│          Observed → Candidate → Active                               │
│          or demote on hysteresis violations                          │
│                                                                      │
│     3. apply_pattern_decision()                                      │
│          writes to learned_patterns table                            │
│          stamps display_label, evidence_*, became_active_at          │
└─────────────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────────────┐
│ Next digest send for that user                                       │
│   _lup_filter_for_render() is invoked TWICE:                         │
│     a. _v2_render_sorted_rows  — for the main "This week" sort       │
│     b. the coming_up section in the main digest assembly             │
│   Both gated by LUP_DIGEST_ALLOWLIST + LUP_FILTERING_ENABLED.        │
│       for each item:                                                 │
│         score_item(item, user's active patterns, math protections)   │
│         if score is "hide" → log to filtered_items + drop from list  │
│                                                                      │
│   _lup_render_activation_footer()                                    │
│     for any Active patterns with activation_footer_sent_at IS NULL:  │
│       render "Heads up — we noticed you skip X. Undo anytime."       │
│       mark_activation_footer_sent() so this never re-fires           │
└─────────────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────────────┐
│ User visits /settings/learning                                       │
│   shows: active patterns, candidate patterns, last 7 days filtered  │
│   each row has a "Keep these visible" / "Don't filter this" button  │
│     → POST /settings/learning/<pattern_id>/revoke                    │
│     → revoke_pattern() sets state='revoked' (terminal)               │
└─────────────────────────────────────────────────────────────────────┘
```

## The pieces

| File | Role |
|---|---|
| `learned_patterns.py` | Pure feature extraction. `extract_features()`, `score_item()`, the architectural firewall (`_validate_feature_type` raises `ValueError` if any code tries to register a `sender_domain` pattern). No DB reads. |
| `lup_aggregator.py` | The aggregator engine. `compute_user_pattern_snapshot()` + `decide_pattern_transition()` + `apply_pattern_decision()` + `recompute_user_patterns()`. Holds all the threshold constants. |
| `cron_lup_aggregator.py` | Render cron entry point. HTTP-paginated call to `/admin/lup/run-aggregator`. |
| `web_server.py` (LUP admin endpoints) | `/admin/lup/run-aggregator`, `/admin/lup/status`, `/admin/lup/activity-type-distribution`, `/admin/lup/backfill-taxonomy`, `/settings/learning` (user-facing), `/settings/learning/<id>/revoke` |
| `digest_sender.py` (LUP filter + footer) | `LUP_DIGEST_ALLOWLIST` / `LUP_DIGEST_ALLOWLIST_INTENDED`, `_lup_filtering_globally_enabled()`, `_lup_filter_for_render()`, `_lup_log_filtered_item()`, `_lup_render_activation_footer()` |
| `templates/settings_learning.html` | The "What DailyNest has learned" page. Three sections: filtering / recently filtered / watching. |
| `database.py` (LUP tables) | `learned_patterns`, `engagement_events`, `filtered_items`, `lup_aggregator_runs` |
| `render.yaml` (cron block) | Documents the cron schedule. Service was created manually in Render dashboard (Render cron caveat). |

## The state machine (decide_pattern_transition)

Three states. Promotions are one-way except for hysteresis demotions back to `observed`. `revoked` is terminal. **All non-revoked states are visible at `/settings/learning`** — Candidate patterns surface in "What we're watching" so the user can preempt a future filter, and Active patterns surface in "What we're filtering" with a one-tap revoke.

Edge case worth knowing: the activation footer fires exactly once per pattern (gated by `activation_footer_sent_at IS NULL`). If a pattern goes Active → demotes via hysteresis → re-promotes, the footer **will not re-fire**. That's intentional (no nag), but means a flapping pattern surfaces silently the second time. The Settings page is the user's recourse.

```
                   ┌─────────────────────────────────┐
                   ▼                                 │
┌────────────┐         meets all                ┌──────────────┐
│  observed  │  ─── promotion thresholds ────►  │  candidate   │
└────────────┘         + ≥3 days at observed    └──────────────┘
       ▲                                                │
       │ hysteresis demote                              │ meets stricter
       │ (rate < 70% OR positive engagement             │ Active thresholds
       │  OR exposure < 8)                              │ + ≥6 days at observed
       │                                                ▼
       │                                          ┌──────────┐
       │                          hysteresis      │  active  │
       └──────────────────────────────────────────┤          │
                                                  └──────────┘
                                                       │
                                          user revokes │
                                                       ▼
                                                 ┌──────────┐
                                                 │ revoked  │  (terminal)
                                                 └──────────┘
```

Promotion gates (all must be true):

| Gate | Rule | Why |
|---|---|---|
| Exposure floor | `≥ 8` items matching the feature | Not enough data → no learning |
| Raw rate (Candidate) | `dismisses / exposures ≥ 50%` | Below this, it's noise |
| Raw rate (Active) | `≥ 80%` | Higher bar — we're about to start filtering |
| Baseline multiplier | `weighted_within_rate ≥ 2× user's overall dismiss rate` | This feature must dismiss at twice the user's baseline. Prevents promoting users who just dismiss everything. |
| No positive engagement | `positive_count == 0` for this feature | If user *also* engages positively with this feature (e.g., adds to calendar), don't filter. |
| Cool-down | `≥ 3 days at Observed` (Candidate), `≥ 6 days at Observed` (Active) | Day-1 noise damper. Lower than original 7/14 because other protections cover the safety case. |
| Sparse-user floor | User has `≥ 5` total dismisses (lowered 2026-05-23 from 10) | Sparse users get no promotion — too little overall data to trust patterns. |

Demotion (Candidate or Active → Observed):
- Rate dropped below 70% (`HYSTERESIS_RATE`)
- Positive engagement appeared
- Exposure dropped below 8

## Math protections (the "we will never silently filter X" promise)

Even when a pattern is Active and matches an item, `score_item()` refuses to filter under any of:

- `item.priority == True` (parser flagged it as priority for this user)
- `item.urgency == 'high'`
- Deadline within 7 days (`deadline` ≤ today + 7d)
- `kid_match == registered` (an event tagged to a registered child — never hide kid-specific items)

These are the **trust floor**. Without them, a "fundraising filter" could hide a fundraiser that's also a permission slip due Friday.

## Safety net stack

Going from innermost (math) outward (user):

1. **Math thresholds** — see promotion gates above.
2. **Sparse-user gate** — no promotion below 5 dismisses (lowered 2026-05-23 from 10).
3. **Math protections** — priority / kid_match / deadline items can never be filtered even when a pattern matches.
4. **Hysteresis demotion** — rate slip drops back to Observed.
5. **Cool-down** — minimum days in Observed before promotion.
6. **Activation footer** — every newly-Active pattern announces itself in the user's next digest, exactly once.
7. **Settings page** — `/settings/learning` shows all active and candidate patterns with one-tap revoke.
8. **Revoke is terminal** — `update_pattern_state` blocks re-promotion of a revoked pattern.
9. **Allowlist** — Universal as of 2026-05-24. Gate function `_lup_user_in_allowlist` returns True for all users; the `LUP_DIGEST_ALLOWLIST_INTENDED` frozenset of 14 emails (5 friendlies + 9 dismissers) is kept as dead-but-parked rollback (replace function body to revert). The `LUP_FILTERING_ENABLED` env var (item 10) remains the no-redeploy kill switch.
10. **Kill switch** — `LUP_FILTERING_ENABLED` env var. Set to anything falsy to turn off all filtering instantly, no redeploy.

## Database tables

| Table | One-liner |
|---|---|
| `learned_patterns` | One row per (user, feature). Holds state, evidence (exposures/dismisses/baseline), `display_label`, `first_observed_at`, `became_active_at`, `activation_footer_sent_at`, `revoked_at`. |
| `dismiss_signals` | Append-only log of Dismiss clicks. One row per click. Joined to action_items/pending_events by `(item_kind, item_id)` to get `activity_type`. **This is where dismisses live — not in `engagement_events`.** |
| `engagement_events` | Append-only log of POSITIVE engagement: `event_type IN ('assigned', 'calendar_added')`. `assigned` fires from on-deck assignment; `calendar_added` will fire from the +Calendar URL wrapper once it ships. |
| `attribution_corrections` | Fix-It edits. Counted as a positive signal when `field_changed != 'removed'` — re-attributing, re-dating, or otherwise editing means the user engaged. |
| `filtered_items` | Audit log. Every time `_lup_filter_for_render` hides an item, we log it here with `item_title_snapshot` + `source_sender_snapshot` so the audit page works even if the source row is deleted. |
| `lup_aggregator_runs` | One row per (run_id, user_id). Tracks status, started_at, completed_at, items_in_window, patterns_observed/candidate/active. Used by `/admin/lup/status`. |

## Admin endpoints

All gated on `?key=$ADMIN_KEY`.

| Endpoint | What it does |
|---|---|
| `/admin/lup/run-aggregator` | Paginated. Runs the nightly aggregator on demand. Called by the cron. |
| `/admin/lup/status` | Last run summary, pattern counts by state, duration percentiles. |
| `/admin/lup/activity-type-distribution` | Health check on the taxonomy. Verify `other` < 20% of classified rows before trusting aggregator output. |
| `/admin/lup/backfill-taxonomy` | One-time backfill of `activity_type` on NULL rows for friendlies. Dry-run by default; `&execute=1&limit=80` to actually process. Scope hard-bound to `LUP_DIGEST_ALLOWLIST_INTENDED`. |

## Common operations

### Check if filtering is on for a user

1. Open `/admin/lup/status?key=...`
2. Look at `patterns_by_state` — if `active` shows numbers, filtering is firing somewhere
3. To check a specific user, open their `/settings/learning` view (you need to be that user) or query `learned_patterns` directly via Render shell

### Add a new friendly to the allowlist

1. Edit `digest_sender.py` — add their email to `LUP_DIGEST_ALLOWLIST_INTENDED`
2. Send them the heads-up email via `/admin/lup/send-heads-up?key=...&email=...&name=...&execute=1`
3. Backfill their historical activity_type via `/admin/lup/backfill-taxonomy?key=...&execute=1`
4. Commit + push

### Turn LUP off instantly (kill switch)

Go to dashboard.render.com → DailyNest web service → Environment → set `LUP_FILTERING_ENABLED=0`. Save. The filter and footer return empty for all users on the next request. No redeploy.

### Revoke ALL filtering for one specific user

If one friendly says "this is wrong, turn it off for me" and you don't want to flip the global switch:

```sql
UPDATE learned_patterns
SET state = 'revoked', revoked_at = CURRENT_TIMESTAMP, revoke_reason = 'manual ops revoke'
WHERE user_id = '<that user_id>'
  AND state IN ('candidate', 'active');
```

Revoked is terminal — `update_pattern_state` refuses to resurrect a revoked pattern. The user can still see their old patterns at `/settings/learning` (sticks around for transparency) but nothing will filter their digests until new patterns mature from fresh evidence.

### Investigate why a pattern won't promote

`/admin/lup/status?key=...` shows the last-run reason strings. For more detail, query `learned_patterns` directly:

```sql
SELECT id, feature_type, feature_value, state, exposure_count,
       within_pattern_rate, baseline_dismiss_rate, positive_count,
       first_observed_at, reason
FROM learned_patterns
WHERE user_id = '<id>'
ORDER BY exposure_count DESC LIMIT 20;
```

The `reason` column has the plain-English block (e.g., "observed (exposure<8, within rate<50%)").

## Reading the constants

All in `lup_aggregator.py` near the top of the file. To change a threshold:

1. Edit the constant
2. Update any hardcoded user-facing copy that references the old number
3. Bump the cooldown comment in `digest_sender.py` activation footer if relevant
4. Commit + push — next nightly run uses new values

Constants and their last review:

```python
MIN_EXPOSURE_FLOOR = 8                  # locked 2026-05-16 panel review
MIN_RAW_RATE = 0.50                     # locked 2026-05-16 panel review
BASELINE_MULTIPLIER = 2.0               # locked 2026-05-16 panel review
COOLDOWN_DAYS_OBSERVED_TO_CANDIDATE = 3 # shortened 2026-05-17 (was 7)
COOLDOWN_DAYS_OBSERVED_TO_ACTIVE = 6    # shortened 2026-05-17 (was 14)
ACTIVE_RAW_RATE = 0.80
HYSTERESIS_RATE = 0.70
SPARSE_USER_DISMISS_FLOOR = 5      # lowered 2026-05-23 (was 10)
```

## Where each phase shipped (history)

- **Phase A** — `activity_type` parser-side taxonomy, taxonomy distribution endpoint.
- **Phase B** — `lup_aggregator.py` engine, state machine, paginated cron endpoint, `lup_aggregator_runs` table.
- **Phase C** — `engagement_events` table, dismiss logging, aggregator reads engagement rows.
- **Phase D** —
  - **D.1** math protections + filter pass in renderer + `filtered_items` snapshots
  - **D.2** `/settings/learning` page
  - **D.3** `/settings/learning/<id>/revoke` endpoint + buttons
  - **D.4** activation footer + `activation_footer_sent_at` column
- **Post-D (2026-05-17)** — allowlist activated for 4 friendlies, heads-up emails sent, taxonomy backfill, cooldowns shortened, `dailynest-lup-aggregator` cron provisioned.
- **2026-05-23 expansion** — wired `email_viewed` and `item_edited` as positive signals; lowered `SPARSE_USER_DISMISS_FLOOR` from 10 → 5; expanded allowlist from 5 hand-picked friendlies to 14 users (added 9 active dismissers from /admin Top Dismissers table); added a "Top Dismissers · Last 7 Days" table inline on `/admin` so ops can scan dismissers without expanding individual user cards.
- **2026-05-24 universal rollout** — gate function `_lup_user_in_allowlist` introduced returning True for all users. LUP_DIGEST_ALLOWLIST_INTENDED kept as dead-but-parked rollback per the CLAUDE.md convention. No advance announcement emails sent — activation footer is the in-product notice the first time filtering hits a user. Math protections, hysteresis, sparse-user floor (5), per-pattern revoke, and the LUP_FILTERING_ENABLED env-var kill switch all still apply.

## What's deferred (and why each one is acceptable)

| Item | Why deferred |
|---|---|
| Cron run-id resumability | Each cron invocation generates a fresh `run_id`. If the aggregator crashes mid-run, the next invocation starts over instead of resuming. Acceptable because cron retries the next night anyway; problem is mostly cost (re-running already-completed users). |
| `activity_type_source` audit column | One-time backfill marker. Currently can't distinguish parser-classified rows from `backfill_v1` rows. Acceptable since backfill is idempotent and a one-off. |
| Active-state exposure hysteresis | Engineer flagged: an Active pattern whose exposure dips below 8 instantly demotes. Could oscillate. Real but rare. |
| 60-day re-promote cooldown after revoke | PM flagged: currently revoke is terminal forever. Some users might want "we'll re-evaluate in 60 days". Acceptable for now — terminal is the safer default. |
| Activation footer re-fires after demote+repromote | Intentional UX choice (no nag). Documented above. |

## Out of scope (intentional)

- **`sender_domain` as a feature.** This is the architectural firewall — A1 used sender_domain and broke trust. `_validate_feature_type` in `learned_patterns.py` raises `ValueError` if any code path tries to register a sender_domain pattern. Keep this firewall in place.
- **Filtering without user-visible signal.** Every filtered item is logged to `filtered_items`. The audit page surfaces them. No silent filtering.
- **Cross-user learning.** Patterns are strictly per-user. No "users like Becky also dismiss X" — that's a different feature, doesn't exist here.

## Related memory files

For session-to-session context:

- `memory/lup_rate_based_promotion.md` — the design rationale for the rate-based math
- `memory/lup_allowlist_phase_d.md` — what the allowlist gates and what runs for everyone
- `memory/lup_phase_b_reentry_checkpoint.md` — taxonomy health check before any aggregator changes
- `memory/lup_phase_d_footer_tracking.md` — footer-sent column requirement

If you change anything in LUP, update this doc in the same commit.
