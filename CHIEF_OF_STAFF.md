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

A second loop, layered on top of the briefing system. It thinks like a **head of growth**, not a queue processor: one parent moment worth saying this week, written fresh, with an Instagram carousel in the same email. Alix should not have to hunt Blog posts or Growth Decisions.

## End-to-end workflow

1. **Pipeline lives in a Notion database.** The `Blog posts` database (data source `308dc15b-bb54-4bfe-afd0-2800724e3c87`, embedded inside the DailyNest Blog Pipeline page) holds one row per blog topic. Typed properties: `Status`, `Layer`, `Priority`, `Target word count`, `Draft assigned date`, `Target publish date`, `Live URL`, `Notes`. Strategic guidance + drafts live in the row's page body. Status values: `Queued`, `Draft Next`, `Drafting`, `Ready for Review`, `Approved`, `Scheduled`, `Published`, `Blocked`. Growth Decisions (`dbda13a3f2e54c32bb54b435ae71bf5d`) is a scout log — the engine reads **fresh** Competitor/Press rows from the last 14 days as a signal, and never pastes an old scout body.

2. **Sunday 18:00 UTC — this week's post.** The `dailynest-blog-drafter` cron hits `/admin/blog/draft-next`. The web service runs `content_engine.run_weekly_engine()` (kill switch `CONTENT_ENGINE_ENABLED`, unset = on). **Alix's Blog board is the decision.** If a card is in **Draft this**, we write that row. If a card is in **Publish this**, we do not mint a new seasonal post. Only if she has not dragged Draft this, and we have not already handed her a post this week, we ask: what would a suburban mom of kids 5-12 screenshot, save, or search this week?
   1. Score in-season moments by peak-of-window + Instagram shareability. Skip anything already live on dailynest.io (`blog_posts.py`). Skip a moment we drafted in the last ~3 weeks so we do not nag the same unused draft.
   2. A Competitor or Press row surfaced in the last 14 days can win if it scores higher than the seasonal play. The draft is NEW.
   3. Write a fresh Blog posts row (Luckie voice + strategy docs) and stamp `content engine ({moment_id}). picked=YYYY-MM-DD`. Put it in **Needs my look**. Include a cream-tile Instagram carousel in the Notion body and in the founder email.
   4. If we already drafted this moment earlier this week, nudge that row instead of writing another.
   5. Quiet week only when nothing timely is left.
   - Unpublished Ready/Approved pile is **ignored** unless she dragged the card. Do not keep serving Blog 21.
   - Emails Alix `This week's post: "…"` with the Notion link, why this week, and the Instagram slides. Logs `this_weeks_pick` in `draft_events`.
   - Pass `&legacy=1` to run the old next-Queued-row drafter instead.
   - Never auto-publishes unless she dragged **Publish this**.

3. **Daily 12:00 UTC.** The `dailynest-publish-reminder` cron still emails dated Target-publish-date posts. It **always** runs the Blog board processor first: seed new timely **Ideas** (seasonal window or a fresh Competitor/Press signal; no Claude call), then one **Publish this** card (Approve if Ready for Review, then `blog_publisher.publish_post`), then one **Draft this** card. Stagger is still 3 days. Missing `GITHUB_TOKEN` emails her and leaves the card in Publish this. If no dated reminder fired, it may nudge the weekly pick again — but only if we have not sent `this_weeks_pick` in the last 3 days, and that nudge never drafts.

4. **The dashboard surface.** The `/admin` Content Pipeline card leads with **This week's post** (her drag, then the growth play, not the old pile), then status counts, ready-for-review, and Approved + Publish buttons. Board: Blog posts → tab **Blog board** (https://www.notion.so/524287e64eca44aea3e08dbc0ac2b3fd). Columns: Ideas → Draft this → Needs my look → Publish this → Live → Parked. Same drag handshake as Cursor Tasks.

5. **Publish is still a tap — or a drag.** `/admin/blog/publish` commits `blog_posts.py` via GitHub. Needs `GITHUB_TOKEN` on the web service. Dragging to **Publish this** is the same approval. A commit is not live until the next batched Render deploy. The engine never publishes on its own.

## Files

| File | Role |
|---|---|
| `content_engine.py` | Weekly growth picker + Alix's Blog board. Seasonal calendar + Instagram pack + fresh competitor signal. `run_weekly_engine()`, `process_blog_board()`, `maybe_midweek_nudge()`, `choose_pick()`. |
| `notion_api.py` | Wrapper around the official `notion-client` package. Reads pages as markdown, writes blocks back, queries databases via `query_database_pages()`, updates typed properties via `set_db_property()`, creates rows via `create_database_page()`. |
| `blog_drafter.py` | Drafter + cron façade. `run_blog_cron()` (engine by default), `draft_next_post()` (legacy), `send_publish_reminders()`, `get_pipeline_summary()`, `draft_blog_post(post_dict)`. |
| `notifications.py` | Email senders via Resend. Plain text, no marketing voice. Recipient defaults to `alixgrosbard@gmail.com`, override via `NOTIFY_EMAIL` env. |
| `cron_blog_drafter.py` | Render cron entry point. HTTP trigger on Render, direct call locally. |
| `cron_publish_reminder.py` | Same pattern, daily. |
| `database.py` | `draft_events` table + `insert_draft_event` / `has_event_today` helpers. |

## Manually triggering things

All admin endpoints require the `ADMIN_KEY` env var (set in Render). The hardcoded fallback was retired in commit `4deb2e8`. Don't paste the key into chat with any AI tool — pasting puts the secret in transcripts.

### Force this week's post right now (no waiting for Sunday)
From a terminal that has `ADMIN_KEY` set in its env:
```bash
curl "https://dailynest.io/admin/blog/draft-next?key=$ADMIN_KEY"
```
Add `&legacy=1` to run the old next-Queued-row drafter instead.
Or click "Trigger Run" on the `dailynest-blog-drafter` cron service in Render — its env var is already wired up. Watch the cron logs for the resulting JSON.

### Force the publish reminder check
```bash
curl "https://dailynest.io/admin/blog/publish-reminders?key=$ADMIN_KEY"
```
Or "Trigger Run" on `dailynest-publish-reminder`.

### Run from your laptop (against the live Notion workspace)
```bash
NOTION_API_KEY=ntn_... python cron_blog_drafter.py
NOTION_API_KEY=ntn_... python cron_publish_reminder.py
```
Without `BLOG_DRAFTER_TRIGGER_URL` or `PUBLISH_REMINDER_TRIGGER_URL` set, the scripts call the function directly. Useful for testing prompt changes without redeploying.

## How to add a new blog post to the pipeline

The pipeline cap is 20 pieces. Add new entries directly to the `Blog posts` Notion database (data source `308dc15b-bb54-4bfe-afd0-2800724e3c87`). Use the **Blog board** tab (same drag as Cursor Tasks).

**Columns (left to right):** Ideas → Draft this → Needs my look → Publish this → Publish on schedule → Live → Parked.

- **Ideas** — sitting. At most four cards, the ones closest to this week. We add timely ones when a season opens or a competitor moves. Only the screenshot-worthy lines (a sister would send it in the group text). Quiet logistics stay off this column; Sunday can still use them in a dead week. Drag one to Draft this to write it. Park one and a new one can fill the slot.
- **Draft this** — we write that row (does not wait for Sunday).
- **Needs my look** — draft is waiting for you.
- **Publish this** — on the site within minutes (GitHub commit plus a disk overlay, so we do not wait for a full restart). The board card gets the live URL only after it is actually up.
- **Publish on schedule** — Sunday / midweek nudge only. Nothing goes live until you drag it to Publish this.
- Instructional cards named "How this board works" or "Drop a card here" are skipped.

**Add a row:**
1. Click `+ New` in the database
2. Set: Title with leading number (e.g. `13. Why DailyNest beats Cozi`), Status (`Queued` to sit, `Draft Next` to push to the front), Layer, Priority, Target word count
3. Optional but recommended: open the row, add `## Strategic role`, `## What to include`, `## What to avoid` sections in the body. The drafter reads these to shape the post.

**Trigger drafting on demand** — see "Force a draft right now" above. The drafter picks any `Draft Next` row first, otherwise the lowest-numbered `Queued`.

**Notes for AI agents (Cowork, Code, etc.):**
- Don't bypass this workflow by calling Notion API to draft directly. The production drafter is the source of truth and uses the right voice/strategy context.
- Don't ask Alix for the `ADMIN_KEY` in chat. Ask her to run the curl from her terminal where `ADMIN_KEY` is in her local env.

## How to skip a post

Open the row in the `Blog posts` Notion database, change Status from `Queued` to `Blocked` via the dropdown. Optionally add a sentence under Notes explaining why. The drafter will skip it on the next Sunday run and pick the next-in-line Queued post.

To unskip later, change Status back to `Queued`.

## How to jump the line on a specific post

Open the row in `Blog posts`, change Status to `Draft Next`. The next time the drafter runs (Sunday at 18:00 UTC, or anytime via "Trigger Run" on `dailynest-blog-drafter`), it will pick that row first regardless of which numbered position it's in. After drafting, Status auto-flips to `Ready for Review`.

If multiple rows are `Draft Next`, the lowest-numbered one wins (the rest stay flagged for next run).

## What happens after Alix approves a post

1. Alix opens the row in the database, reads the `## Current Draft` section in the page body, edits inline.
2. When ready: change Status dropdown to `Approved` and pick a date in the `Target publish date` field.
3. The morning of that date (12:00 UTC ≈ 8 AM ET in summer), the publish reminder cron emails Alix with the post title and a Notion deeplink.
4. Alix manually publishes the post (auto-publish is a future build), changes Status to `Published`, pastes the live URL into `Live URL`.

## Render services for content production

Both run as standalone Render cron services, **without** persistent disks (same trick as `dailynest-briefing`). They call the web service over HTTP.

| Service | Schedule | Purpose |
|---|---|---|
| `dailynest-blog-drafter` | `0 18 * * 0` (Sunday 18:00 UTC) | This week's post (content engine) |
| `dailynest-publish-reminder` | `0 12 * * *` (daily 12:00 UTC) | Dated publish reminder, plus a midweek nudge if she has not moved the weekly pick |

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

---

# Email Drips

A Notion-based mirror of all the automated emails DailyNest sends users (excluding the daily digest itself). Lets Alix read and edit copy from one place, with edits flowing back to production through Claude.

The actual production emails live in code (`drip_emails.py` for the 4 trial drips, `email_service.py` for the 2 conditional nudges). Notion is the editorial surface.

## The 6 emails

| # | Title | Type | When |
|---|---|---|---|
| 1 | First digest follow-up | Drip | ~2 hours after first digest sends |
| 2 | 3-day check-in | Drip | 3 days after signup |
| 3 | One-week recap | Drip | 7 days after signup |
| 4 | Co-parent + sender tip | Drip | 10 days after signup |
| 5 | Co-parent reminder | Conditional Nudge | 5+ days after signup, only if user has 0 digest recipients |
| 6 | Customization nudge | Conditional Nudge | 3+ days after signup, only if user hasn't added kids/priorities |

## Where it lives

- Notion database: `Email drips` (data source `4cb17bc4-08a7-4195-9422-66e2db625b30`), placed under the top-level DailyNest workspace page.
- Open URL: https://www.notion.so/e7e0fefef90c4fdd929e2f3cc745999d

## How edits flow back to production

1. **Edit in Notion.** Open a row, change Subject Line and/or Body. The Body field is plain-text — keep `{placeholders}` intact (e.g. `{greeting}`, `{emails_processed}`, `{display_name}`); the system substitutes real values at send time.
2. **Flag it.** Flip Sync Status from `Synced` to `Edited - needs sync`.
3. **Ask Claude to sync.** In the Claude Code session: "sync the email drips."
4. **Claude pulls from Notion** via the Notion API, updates the matching string literals in `drip_emails.py` or `email_service.py`, pushes the change to GitHub, Render redeploys.
5. **Sync Status flips back to `Synced`** automatically.

## Caveats

- The HTML versions of these emails have brand styling baked into the code (colors, logo, button shapes, layouts). Claude's sync only updates the **plain-text body** and **subject** in code, then mirrors those into the existing HTML structure. Structural HTML changes require a separate code edit.
- Drips 2 and 3 include user-specific stats (`{emails_processed}`, `{events_found}`, etc.). If a placeholder is deleted, the email will still send but the stats sentence will read weird. Claude warns when it sees a placeholder removed.
- `Disabled` rows are skipped at send time — but only after a code change to honor the flag (not yet wired up; the rows currently send regardless).
- Notion is the editing surface only, not the runtime source. The web service does not query Notion at email-send time. This keeps the send path simple and avoids a runtime dependency on Notion's API.
