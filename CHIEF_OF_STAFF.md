# Chief of Staff Briefing

A short summary of the business, regenerated every hour and shown at the top of `/admin`.

## What it does

Every hour at :05 UTC, a Render cron job pings the web service and asks for a fresh briefing. The web service:

1. Counts signups today / this week / last week (using **New York local time** — "today" means today in NYC, regardless of where customers live).
2. Pulls **MRR** and active subscriber count from Stripe.
3. Counts digest sends and failures in the last 24 hours.
4. Counts customers whose most recent digest is broken or hasn't run in 3+ days.
5. Sends the numbers to Claude Opus 4.7 and asks for a one-sentence summary (max 15 words).
6. Saves a row to the `briefing_snapshots` table in SQLite.

The card at the top of `/admin` shows the most recent row. A red "N need attention" pill appears when something needs follow-up and links to `/admin/digest-errors`.

## The pieces

| File | Role |
|---|---|
| `briefing_generator.py` | The engine — collects metrics, calls Stripe + Claude, writes the row. |
| `cron_briefing.py` | Entry point that Render runs hourly. Hits the web service over HTTP. |
| `web_server.py` (`/admin/briefing/regenerate` route) | The endpoint the cron calls. Also called by the "Refresh" link in the dashboard. |
| `database.py` (`briefing_snapshots` table) | Where snapshots are stored. One row per run. |
| `templates/admin_dashboard.html` (briefing card section) | The visual card at the top of `/admin`. |
| `render.yaml` (cron block) | Documents the cron schedule. The actual service was created manually in the Render dashboard. |

## Regenerating a briefing manually

Three ways, in order of effort:

### 1. Click "Refresh" on the dashboard card
Open `/admin?key=...` and click the small "Refresh" link in the briefing card's bottom-right corner. Page reloads with a new briefing in ~3 seconds.

### 2. Visit the regenerate URL directly
```
https://dailynest.io/admin/briefing/regenerate?key=dailynest-admin-2026
```
Triggers a regeneration and redirects you back to `/admin`.

### 3. Run the script locally
From the project root:
```bash
python cron_briefing.py
```
This bypasses the web service and writes directly to your local SQLite DB. Useful for development. On Render this same command runs the HTTP path because of the `BRIEFING_TRIGGER_URL` env var.

## What to do if the cron stops running

### Symptom: dashboard timestamp is more than ~70 minutes old

1. **Check Render**: dashboard.render.com → click the `dailynest` cron service → look at the "Events" or "Logs" tab.
   - Red runs (exit code != 0) → click into the failing run, read the log, fix the cause.
   - No recent runs at all → the cron service is suspended or its schedule changed. Re-enable it.

2. **Common fixes by error message**:
   | Log says | Fix |
   |---|---|
   | `unauthorized` | The `ADMIN_KEY` env var on the cron service doesn't match the web service's. Re-paste it. |
   | `Could not resolve` or `Connection refused` | `BRIEFING_TRIGGER_URL` is wrong. Should be `https://dailynest.io/admin/briefing/regenerate`. |
   | `500 Internal Server Error` | Web service had an error. Check the web service's logs around the same timestamp. |
   | `Connection timed out` | Web service is slow or asleep. Hit `/admin` once in a browser to wake it, then trigger the cron again. |

3. **Manual fallback while you debug**: hit the regenerate URL from a browser (option 2 above). The dashboard will catch up and you'll buy yourself time to fix the cron.

### Symptom: dashboard shows a Stripe value of $0 but you have paying customers

The `STRIPE_SECRET_KEY` env var on the **web service** is missing or wrong. Set it in Render → web service → Environment.

### Symptom: dashboard summary sentence is mechanical-sounding (`"3 signup(s) today; $0 MRR; ..."`)

That's the fallback summary, used when the Claude call fails. Either:
- `ANTHROPIC_API_KEY` env var on the **web service** is missing/expired → re-set in Render.
- The model name in `briefing_generator.py` (`BRIEFING_MODEL`) was changed to something invalid → revert.

## Configuration knobs

All in `briefing_generator.py` at the top:

- `BRIEFING_MODEL` — the Claude model to use. Currently `claude-opus-4-7`. Swap to a smaller model (`claude-sonnet-4-6`, `claude-haiku-4-5-20251001`) to cut cost.
- `BRIEFING_TZ` — the timezone for "today / this week / last week" boundaries. Currently `America/New_York`. Change if you move.
- `ATTENTION_STALE_DAYS` — how many days without a successful digest before a customer counts as "needs attention." Currently `3`.

## Schedule

`5 * * * *` (UTC) — every hour at minute 5. Set in `render.yaml` and on the cron service in the Render dashboard. The `:05` offset avoids collisions with any top-of-hour jobs the web service might run.

## Cost

- **Render cron:** ~5 seconds of compute per hour × 24 = 2 minutes/day. Effectively free on the Starter tier.
- **Claude API:** one short prompt + ~120 tokens out per hour = pennies per month at Opus 4.7 prices.
- **Stripe API:** read-only calls, no cost.

## Future / not done

The `ADMIN_KEY` is currently the hardcoded default `dailynest-admin-2026` and is visible in the public GitHub repo. Tracked as a to-do in the DailyNest Notion page under Roadmap → Next Up.

---

# Content Production

A second loop, layered on top of the briefing system. It drafts blog posts on a schedule, surfaces them in Notion for Alix to review, and pings Alix on key events (new draft ready, post publishing today).

## End-to-end workflow

1. **Pipeline lives in Notion.** The DailyNest Blog Pipeline page (id `34d4f2f99ec58123a56bee1ed30d2a10`) has 11 child pages, one per blog topic. Each child page has strategic guidance in the body and a `**Status:**` line under "## Status tracking". Status values: `Queued`, `Drafting`, `Ready for Review`, `Approved`, `Scheduled`, `Published`, `Blocked`.

2. **Weekly draft (Sunday 18:00 UTC).** The `dailynest-blog-drafter` cron hits `/admin/blog/draft-next`. The web service:
   - Calls `get_next_queued_post()` — returns the first child whose Status starts with "Queued", in display order. Skips Blocked.
   - If nothing queued, returns `{status: nothing_to_draft}`. No email, no event.
   - If found: pulls the voice doc + strategy doc + topic guidance, calls Claude Opus 4.7 to write the draft, appends `## Current Draft (YYYY-MM-DD)` + body to the Notion page, flips Status to "Ready for Review", stamps Draft assigned date.
   - Logs a `drafted` event in `draft_events`.
   - Sends Alix an email (`send_draft_ready_email`) with subject `New draft ready: "<title>"`.

3. **Daily publish reminder (12:00 UTC).** The `dailynest-publish-reminder` cron hits `/admin/blog/publish-reminders`. The web service:
   - Pulls every blog page, finds those whose `Target publish date` is today (NYC time) AND Status is Approved or Scheduled.
   - For each, checks `draft_events` for an existing `publish_reminder_sent` event today (UTC date). If found, skips. Otherwise, sends `send_publish_reminder_email` and logs the event.
   - Idempotent: triggering manually after the daily run won't double-send.

4. **The dashboard surface.** The `/admin` page reads the live pipeline (status counts, up to 3 ready-for-review drafts, anything publishing today) every load via the Notion API. The briefing card mentions pipeline counts only when a draft is ready for review or a post is publishing today.

## Files

| File | Role |
|---|---|
| `notion_api.py` | Wrapper around the official `notion-client` package. Reads pages as markdown, writes blocks back, handles the `**Property:** value` pattern used throughout DailyNest pipeline pages. |
| `blog_drafter.py` | The brain. `draft_next_post()`, `send_publish_reminders()`, `get_pipeline_summary()` (for the dashboard), `draft_blog_post(page_id)` (lower-level). |
| `notifications.py` | Email senders via Resend. Plain text, no marketing voice. Recipient defaults to `alixgrosbard@gmail.com`, override via `NOTIFY_EMAIL` env. |
| `cron_blog_drafter.py` | Render cron entry point. HTTP trigger on Render, direct call locally. |
| `cron_publish_reminder.py` | Same pattern, daily. |
| `database.py` | `draft_events` table + `insert_draft_event` / `has_event_today` helpers. |

## Manually triggering things

### Force a draft right now (no waiting for Sunday)
Visit:
```
https://dailynest.io/admin/blog/draft-next?key=dailynest-admin-2026
```
Or click "Trigger Run" on the `dailynest-blog-drafter` cron service in Render. Watch the cron logs for the resulting JSON.

### Force the publish reminder check
```
https://dailynest.io/admin/blog/publish-reminders?key=dailynest-admin-2026
```
Or "Trigger Run" on `dailynest-publish-reminder`.

### Run from your laptop (against the live Notion workspace)
```bash
NOTION_API_KEY=ntn_... python cron_blog_drafter.py
NOTION_API_KEY=ntn_... python cron_publish_reminder.py
```
Without `BLOG_DRAFTER_TRIGGER_URL` or `PUBLISH_REMINDER_TRIGGER_URL` set, the scripts call the function directly. Useful for testing prompt changes without redeploying.

## How to skip a post

Open the post in Notion, change its `**Status:**` line from `Queued` to `Blocked`. Optionally add a `Block reason` line under it. The drafter will skip it on the next Sunday run and pick the next-in-line Queued post.

To unskip later, change Status back to `Queued`.

## What happens after Alix approves a post

1. Alix opens the Notion page, reads the draft, makes edits if needed.
2. When ready: Alix sets `**Status:**` to `Approved` and adds a `**Target publish date:**` line in `YYYY-MM-DD` format.
3. The morning of that date (12:00 UTC ≈ 8 AM ET in summer), the publish reminder cron emails Alix with the post title and a Notion deeplink.
4. Alix manually publishes the post (auto-publish is a future build), changes Status to `Published`, fills in `Live URL`.

## Render services for content production

Both run as standalone Render cron services, **without** persistent disks (same trick as `dailynest-briefing`). They call the web service over HTTP.

| Service | Schedule | Purpose |
|---|---|---|
| `dailynest-blog-drafter` | `0 18 * * 0` (Sunday 18:00 UTC) | Draft next Queued post |
| `dailynest-publish-reminder` | `0 12 * * *` (daily 12:00 UTC) | Email reminder for posts publishing today |

Each cron service needs `ADMIN_KEY` and a `*_TRIGGER_URL` env var — same pattern as the briefing cron. The web service holds `NOTION_API_KEY`.

## Configuration knobs

In `blog_drafter.py`:
- `BLOG_PIPELINE_PARENT_ID`, `VOICE_DOC_ID`, `STRATEGY_DOC_ID` — the three Notion page IDs. Update if pages move.
- `BLOG_DRAFTING_MODEL` — currently `claude-opus-4-7`. Swap to a smaller model for cost savings.
- `DASHBOARD_TZ` — `America/New_York`. The "today" boundary for publishing-today detection.

In `notifications.py`:
- `DEFAULT_NOTIFY_EMAIL` — fallback recipient if `NOTIFY_EMAIL` env isn't set.

## Cost

- **Claude API:** one Opus 4.7 draft per week, ~5K input + ~2K output tokens = a few cents per post.
- **Notion API:** free up to a generous rate limit. ~30 reads per dashboard load (cached at the page level), ~5 writes per draft.
- **Render cron:** Starter tier, ~30 seconds compute per week (drafter) + ~5 seconds per day (reminder).
- **Resend:** within the existing $20/mo plan.
