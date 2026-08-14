# Deploy protocol — all Claude sessions, all pushes

Adopted 2026-07-18 after two self-inflicted incidents in 24 hours:
four deploys in one hour killed the Ramapo deep-rescan three times
mid-parse, and a long synchronous admin sweep monopolized the single
gunicorn worker and 502'd the whole site for ~2 minutes.

Every push to main restarts the ONE web worker. A restart kills every
in-flight scan, parse, digest build, and admin job. There is no staging.

## Rules

1. **Blackout windows (existing, unchanged):** never push 6:30–8:30 AM or
   6:30–8:30 PM Eastern. Check the clock as its own step before every push.

2. **Batch to the top of the hour.** Outside emergencies, hold finished
   work and push at :00 (±10 min). Multiple sessions pushing on the same
   cadence collide once per hour instead of continuously.

3. **Check for in-flight work before pushing.** Before any push, hit
   `/admin/health?key=...` and look at active scan_jobs / digest_jobs.
   If a scan or rescan is running, wait for it or coordinate in the
   session that owns it. A deploy that kills a rescan mid-parse produces
   half-written state that reads as "the fix didn't work."

4. **Emergency exception:** a live customer-facing defect (wrong dates,
   silent drops, billing) ships immediately, blackout windows excepted.
   Say so in the commit message.

5. **Long admin jobs must be paginated or async.** The web service runs a
   single gunicorn worker (and, until the dashboard start command is
   pasted, a *sync* worker — it can only handle one request at a time).
   Any admin endpoint that iterates all users MUST either paginate
   (LUP-aggregator pattern: process N, return resume-cursor) or accept a
   `user=` scope and be driven per-user. A request that holds the worker
   for tens of seconds (Gmail fetch, Claude call, fleet sweep) makes
   `/health` queue behind it; Render then marks the instance unhealthy
   and restarts it. That restart loop is what made the site "keep going
   down" on 2026-08-14 after `/admin/oneshot-preview?render=1`. Oneshot
   is now async by default; do not use `&unsafe_sync=1` on live.

6. **Dashboard start command is the source of truth.** Editing
   `render.yaml` does not change the running gunicorn flags. As of
   2026-08-14 the live command was still
   `gunicorn web_server:app --bind 0.0.0.0:10000 --workers 1 --timeout 240`
   (sync, one request at a time). The yaml line is
   `--worker-class gthread --threads 4 --timeout 600 --graceful-timeout 600`.
   Paste it into Settings → Build & Deploy, then one Manual Deploy.

7. **A persistent disk means every deploy takes the site down.** Render
   cannot rolling-restart a service whose disk mounts to one instance.
   `instance_count` drops to 0 for ~1–2 minutes per deploy. Overnight
   2026-08-14 there were ~14 API deploys; that alone is a night of 502s.
   Batch. Do not API-deploy in a loop. `autoDeploy` is already false —
   a merge still ships nothing until someone deploys.

8. **Shared checkout discipline (existing, restated):** sessions stage and
   commit ONLY their own files. Before building a new admin endpoint or
   helper, `git pull` and grep for it — two sessions built the same
   /admin/unhide-item within hours of each other today.

9. **CI is a gate, not a suggestion.** After every push, confirm the run's
   conclusion with `gh run view --json conclusion` (never a piped watch).
   If your push turned main red, fixing it outranks your next task.
