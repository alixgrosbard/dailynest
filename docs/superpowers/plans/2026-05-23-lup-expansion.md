# LUP Expansion Implementation Plan — 2026-05-23

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Get LUP to actually start filtering for paying customers by feeding it the positive signals it's currently missing, lowering one math wall that's locking out half of all dismissers, and expanding the allowlist from 5 hand-picked friendlies to all 13 users who have voted with their dismiss clicks.

**Architecture:** Three independent code changes in one deploy, in the order: signals → math → cohort. Every existing safety net (math protections, hysteresis, activation footer, audit page, kill switch) stays in place untouched. No new tables, no new endpoints, no migrations.

**Tech Stack:** Python / Flask / SQLite. Edits live in `web_server.py`, `database.py`, `lup_aggregator.py`, `digest_sender.py`, and `LUP.md`.

---

## Plain-English summary

Today LUP has 812 patterns sitting in Observed state and 0 in Active — nothing has ever been filtered for anyone. The diagnosis (covered in the prior conversation):

1. **Two of the five buttons in every digest are silently dropping signal.** "See email" (68 clicks, 15 users) and dashboard "Edit" (7 clicks, 5 users) get logged for analytics but never flow into LUP. They should count as positive engagement — i.e., "the user cared about this item, don't filter it."
2. **The sparse-user floor of 10 dismisses is too high.** With 65 dismisses spread across 13 users (avg 5/user), roughly half the dismissers can't trigger a pattern no matter what they dismiss.
3. **The 5-friendly allowlist undercounts who's actually using LUP.** 13 unique users have clicked Dismiss; only 5 are in the allowlist. The 8 unallowlisted dismissers are giving signal that goes nowhere.

The fix is three small code changes (~50 lines total) plus an allowlist edit. All three ship in one commit + one Render deploy. Risk profile is low because:

- Adding positive signals only **prevents** filtering — it can't cause new false positives.
- Lowering the sparse floor only changes whether patterns *can* promote; the per-pattern math (8 exposures, 80% rate, 2× baseline, deadline/priority/registered-kid protections) is untouched.
- Allowlist expansion is reversible in one click via the `LUP_FILTERING_ENABLED` env var.

**Outcome you should expect**: tomorrow morning's 3am UTC aggregator run will be the first one operating under the new rules. Probability that you see a Candidate pattern by Sunday: high. Probability of an Active pattern by mid-week: moderate. Probability of a wrongly-filtered item: very low (math protections do the heavy lifting).

---

## Order of operations

1. Add 'email_viewed' and 'item_edited' to the engagement_events whitelist
2. Wire `/track` to log those events for the right affordances
3. Teach the aggregator to read those event types as positive signal
4. Lower SPARSE_USER_DISMISS_FLOOR from 10 to 5
5. Identify the 13 dismissers via `/admin`
6. Expand `LUP_DIGEST_ALLOWLIST_INTENDED` to include them
7. Update `LUP.md`
8. Commit, push, verify locally with syntax check, monitor next aggregator run

---

## Tasks

### Task 1: Allow the two new engagement event types in the database whitelist

**Files:**
- Modify: `database.py:5815`

The `log_engagement_event` method has a hard-coded whitelist that rejects unknown event types. We need to add `'email_viewed'` and `'item_edited'` to it.

- [ ] **Step 1: Edit the whitelist**

Replace this line at `database.py:5815`:

```python
if event_type not in ('assigned', 'calendar_added'):
```

with:

```python
if event_type not in ('assigned', 'calendar_added', 'email_viewed', 'item_edited'):
```

- [ ] **Step 2: Verify the change parses cleanly**

Run: `python -c "import database"`
Expected: no output (silent success). Any SyntaxError means the edit broke the file.

---

### Task 2: Wire the `/track` route to log positive engagement for See email + Edit

**Files:**
- Modify: `web_server.py:5693` (inside the `track_click_route` function, just after `db.record_affordance_click(...)` returns)

When the user clicks "See email" or "Edit" in the digest, `/track` already logs the click to `affordance_clicks`. We add a second log to `engagement_events` so the LUP aggregator sees it.

- [ ] **Step 1: Locate the existing `record_affordance_click` block at `web_server.py:5683-5690`**

This is the existing code:

```python
            db.record_affordance_click(
                user_id=user_id,
                item_kind=item_kind,
                item_id=item_id,
                affordance=affordance,
                source=source,
                user_agent=ua,
            )
```

- [ ] **Step 2: Append the new engagement logging immediately after that block, before the `except` clause**

The edit replaces the closing of the `record_affordance_click` call and the `except` with a block that records the click AND emits a positive engagement event when applicable:

Find this exact block at `web_server.py:5683-5692`:

```python
            db.record_affordance_click(
                user_id=user_id,
                item_kind=item_kind,
                item_id=item_id,
                affordance=affordance,
                source=source,
                user_agent=ua,
            )
        except Exception as e:
            print(f"[/track] log failed: {e}")
```

Replace it with:

```python
            db.record_affordance_click(
                user_id=user_id,
                item_kind=item_kind,
                item_id=item_id,
                affordance=affordance,
                source=source,
                user_agent=ua,
            )
            # LUP positive-signal bridge — every "See email" and dashboard
            # "Edit" click means the user cared about this item, which
            # should prevent its features from being learned as filter-
            # worthy. Best-effort; failure here must never break the
            # 302 redirect. Item_kind/id must be set or log_engagement_event
            # would write an orphan row (we already verified user_id above).
            POSITIVE_AFFORDANCE_TO_EVENT = {
                'see_email': 'email_viewed',
                'edit': 'item_edited',
            }
            engagement_event_type = POSITIVE_AFFORDANCE_TO_EVENT.get(affordance)
            if engagement_event_type and item_kind and item_id:
                try:
                    db.log_engagement_event(
                        user_id=user_id,
                        item_kind=item_kind,
                        item_id=item_id,
                        event_type=engagement_event_type,
                        source=source or 'digest',
                    )
                except Exception as ee:
                    print(f"[/track] log_engagement_event failed: {ee}")
        except Exception as e:
            print(f"[/track] log failed: {e}")
```

- [ ] **Step 3: Verify the change parses cleanly**

Run: `python -c "import web_server"`
Expected: no output (silent success).

---

### Task 3: Teach the aggregator to read the new event types as positive signal

**Files:**
- Modify: `lup_aggregator.py:194`

The aggregator's positive-signal loader currently looks for `event_type IN ('assigned', 'calendar_added')`. We extend it.

- [ ] **Step 1: Edit the SQL filter**

Find this exact block at `lup_aggregator.py:190-195`:

```python
        cur.execute(
            """SELECT DISTINCT item_kind, item_id FROM engagement_events
               WHERE user_id = ?
                 AND created_at >= ?
                 AND event_type IN ('assigned', 'calendar_added')""",
            (user_id, cutoff),
        )
```

Replace it with:

```python
        cur.execute(
            """SELECT DISTINCT item_kind, item_id FROM engagement_events
               WHERE user_id = ?
                 AND created_at >= ?
                 AND event_type IN ('assigned', 'calendar_added',
                                    'email_viewed', 'item_edited')""",
            (user_id, cutoff),
        )
```

- [ ] **Step 2: Update the docstring above the loader**

Find this exact block at `lup_aggregator.py:166-169`:

```python
    2. engagement_events WHERE event_type IN ('assigned',
       'calendar_added') — Phase C positive signals. Assign is wired
       at the on-deck handlers; calendar_added is wired when the
       +Calendar URL wrapper ships.
```

Replace it with:

```python
    2. engagement_events WHERE event_type IN ('assigned',
       'calendar_added', 'email_viewed', 'item_edited') —
       positive signals. Assign is wired at the on-deck handlers;
       calendar_added is wired at /add. See-email-viewed and
       item-edited are wired at /track for the email + dashboard
       Edit affordances (added 2026-05-23).
```

- [ ] **Step 3: Verify the change parses cleanly**

Run: `python -c "import lup_aggregator"`
Expected: no output.

---

### Task 4: Lower the sparse-user floor from 10 to 5

**Files:**
- Modify: `lup_aggregator.py:365`

- [ ] **Step 1: Edit the constant**

Find this line at `lup_aggregator.py:365`:

```python
SPARSE_USER_DISMISS_FLOOR = 10  # below this, no promotion ever
```

Replace it with:

```python
SPARSE_USER_DISMISS_FLOOR = 5   # below this, no promotion ever. Lowered 2026-05-23 from 10 (was excluding ~half of all dismissers given current signal volume).
```

- [ ] **Step 2: Verify the change parses cleanly**

Run: `python -c "import lup_aggregator; print(lup_aggregator.SPARSE_USER_DISMISS_FLOOR)"`
Expected output: `5`

---

### Task 5: Pull the dismisser list from /admin (founder runs this)

**Files:** none yet — read-only step.

- [ ] **Step 1: Founder opens the admin dashboard**

Open: `https://dailynest.io/admin?key=$ADMIN_KEY`

- [ ] **Step 2: Locate the "Per-user engagement" / button-clicks table**

This table is rendered from `get_per_user_engagement` (loaded at `web_server.py:10521`). Look for the rows with `dismiss_clicks > 0`. Note the period is last 7 days — if you want longer, that's a one-line tweak in `web_server.py:10521` (change `days_back=7` to `days_back=30`) but the 7-day window is enough for tonight's expansion since recent dismissers are the ones to lead with.

- [ ] **Step 3: Copy the email addresses with `dismiss_clicks > 0` and paste them back to Claude**

These will be the new allowlist members. Expect 13 distinct emails (or fewer if some have stopped using DailyNest in the last 7 days). The 5 existing friendlies will likely appear in this list too — that's fine, they're already in the allowlist.

---

### Task 6: Expand `LUP_DIGEST_ALLOWLIST_INTENDED` to include the dismissers

**Files:**
- Modify: `digest_sender.py:168-174`

- [ ] **Step 1: Edit the frozenset**

Find this exact block at `digest_sender.py:168-174`:

```python
LUP_DIGEST_ALLOWLIST_INTENDED = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
    'rachel.senio@gmail.com',
    'allisonrothbart@gmail.com',
})
```

Replace it with a version that includes the original 5 plus the new addresses pasted in Task 5. Example with placeholder emails (DO NOT use these as-is; substitute the real ones from Task 5):

```python
LUP_DIGEST_ALLOWLIST_INTENDED = frozenset({
    # Phase D friendlies (original 5)
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
    'rachel.senio@gmail.com',
    'allisonrothbart@gmail.com',
    # 2026-05-23 expansion — active dismissers (≥1 dismiss click last 7d)
    'NEW_DISMISSER_1@example.com',
    'NEW_DISMISSER_2@example.com',
    # ... etc.
})
```

- [ ] **Step 2: Verify the change parses cleanly and the count is right**

Run: `python -c "import digest_sender; print(len(digest_sender.LUP_DIGEST_ALLOWLIST_INTENDED))"`
Expected: a number between 6 and 18 (5 original + new ones), depending on how many distinct dismissers Task 5 surfaced and how many were already friendlies.

---

### Task 7: Update LUP.md to reflect the new state

**Files:**
- Modify: `LUP.md:11-25` (the "Current state" table)
- Modify: `LUP.md:262` (the constants block)
- Modify: `LUP.md:281-285` (the deferred items table — removing the `calendar_added` row since we're actively widening positive signals)

- [ ] **Step 1: Update the "Current state" table date and friendlies count**

Find at `LUP.md:11`:

```markdown
## Current state (2026-05-17)
```

Replace with:

```markdown
## Current state (2026-05-23)
```

Find at `LUP.md:15`:

```markdown
| Feature gate | `LUP_DIGEST_ALLOWLIST` (currently 4 friendlies: Alix, Becky, Jordan, Rachel) |
```

Replace with (substitute N with the actual count from Task 6):

```markdown
| Feature gate | `LUP_DIGEST_ALLOWLIST` (currently N members: original 5 friendlies + active dismissers from 2026-05-23 expansion) |
```

Find at `LUP.md:24`:

```markdown
| Sparse-user floor | 10 total dismisses (below this, no promotion ever) |
```

Replace with:

```markdown
| Sparse-user floor | 5 total dismisses (below this, no promotion ever). Lowered 2026-05-23 from 10. |
```

- [ ] **Step 2: Update the constants block**

Find at `LUP.md:263`:

```markdown
SPARSE_USER_DISMISS_FLOOR = 10
```

Replace with:

```markdown
SPARSE_USER_DISMISS_FLOOR = 5      # lowered 2026-05-23 (was 10)
```

- [ ] **Step 3: Add positive signals to the inputs block**

Find at `LUP.md:36-39`:

```markdown
│   • Positives  ← engagement_events (event_type IN                    │
│       ('assigned','calendar_added')) UNIONed with                    │
│       attribution_corrections (Fix-It edits where                    │
│       field_changed != 'removed')                                    │
```

Replace with:

```markdown
│   • Positives  ← engagement_events (event_type IN                    │
│       ('assigned','calendar_added','email_viewed',               │
│       'item_edited')) UNIONed with attribution_corrections           │
│       (Fix-It edits where field_changed != 'removed')                │
```

---

### Task 8: Commit, push, deploy, verify

- [ ] **Step 1: Quick local sanity check across all touched files**

Run: `python -c "import database, web_server, lup_aggregator, digest_sender"`
Expected: no output. Any error means a syntax issue from a prior task — go back and fix.

- [ ] **Step 2: Commit**

Run from the repo root:

```bash
git add database.py web_server.py lup_aggregator.py digest_sender.py LUP.md
git commit -m "$(cat <<'EOF'
lup: wire see-email + edit clicks as positive signals, drop sparse-user floor 10→5, expand allowlist to active dismissers

3 levers ship together:
1. /track now also writes engagement_events for see_email + edit affordances; aggregator reads the new event types as positive signal.
2. SPARSE_USER_DISMISS_FLOOR 10→5 — the old floor was locking out ~half of all dismissers given current signal volume.
3. LUP_DIGEST_ALLOWLIST_INTENDED expanded from 5 hand-picked friendlies to all users with ≥1 dismiss click in the last 7 days.

Every existing safety net (math protections, hysteresis, activation footer, audit page, LUP_FILTERING_ENABLED kill switch) remains in place untouched.
EOF
)"
```

- [ ] **Step 3: Push to deploy**

Run: `git push`
Render will auto-deploy in ~2-3 minutes.

- [ ] **Step 4: Smoke-check the live site after deploy**

Hit: `https://dailynest.io/admin/lup/status?key=$ADMIN_KEY`
Expected: returns JSON with the same `patterns_by_state` shape as before. No new errors in the response.

Hit: `https://dailynest.io/health`
Expected: 200 OK.

- [ ] **Step 5: Set a reminder for tomorrow morning**

The aggregator runs at 3am UTC nightly. Tomorrow morning (~7-8am US), check `https://dailynest.io/admin/lup/status?key=$ADMIN_KEY` and look at `patterns_by_state`. Expect at minimum: same number of Observed patterns (or growth from new signal). Hopefully: 1+ Candidate. Bonus: an Active.

---

### Task 9 (OPTIONAL — defer to morning): Send heads-up emails to the new dismissers

The activation footer guarantees in-product notice the first time filtering fires for any of the new users, so the email is courtesy, not safety-critical. Recommended path: skip tonight, send tomorrow morning so the new users get the same soft-launch treatment Becky/Jordan/Rachel/Allison received.

- [ ] **Step 1: For each new email added to the allowlist in Task 6, run:**

```bash
curl -s "https://dailynest.io/admin/lup/send-heads-up?key=$ADMIN_KEY&email=NEW_EMAIL&name=FIRST_NAME&execute=1"
```

Substitute `NEW_EMAIL` and `FIRST_NAME` for each user. Founder's call whether to do all in one morning batch or stagger.

---

## Risk & rollback

| Risk | Severity | Rollback |
|---|---|---|
| New positive signals over-suppress patterns that should promote | Low | Aggregator's positive_count check is binary (any positive → no promotion). Worst case: existing-friendly patterns demote. Revert Task 3's SQL edit. |
| Sparse-user floor at 5 promotes a noisy pattern | Low | Math protections (8 exposures, 80% rate, 2× baseline, priority/urgency/deadline/registered-kid items) still apply. If a wrong pattern still slips through, revoke it via `/settings/learning` for that user, then raise the floor back to 8 or 10. |
| New allowlist user gets a filter they don't understand | Low | Activation footer + Settings page + one-tap revoke per pattern. Founder can also revoke all patterns for one user via the SQL in `LUP.md:220-225`. |
| Catastrophic regression across all users | Very low | Set `LUP_FILTERING_ENABLED=0` in Render env vars. No redeploy needed. Every user sees zero filtering on the next page load. |

---

## Why not strict TDD here

This plan deliberately uses real-system smoke verification (admin endpoints, live aggregator runs) instead of formal pytest tests. Three reasons:

1. The codebase doesn't have a pytest pattern for LUP edits — adding one tonight scope-creeps the deploy.
2. The aggregator's behavior is best validated end-to-end via the nightly cron run, which we can monitor tomorrow.
3. The user instruction was "ship tonight" + "concise" — formal test setup conflicts with both.

If a regression surfaces, the kill switch handles it instantly while we add tests as a follow-up.
