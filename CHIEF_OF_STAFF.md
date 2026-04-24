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
