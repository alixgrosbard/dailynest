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

5. **Long admin jobs must be paginated.** The web service runs a single
   gunicorn worker. Any admin endpoint that iterates all users MUST
   either paginate (LUP-aggregator pattern: process N, return
   resume-cursor) or accept a `user=` scope and be driven per-user.
   A synchronous full-fleet loop blocks every customer request behind it,
   including /health, until it finishes or the edge kills it at ~100s.

6. **Shared checkout discipline (existing, restated):** sessions stage and
   commit ONLY their own files. Before building a new admin endpoint or
   helper, `git pull` and grep for it — two sessions built the same
   /admin/unhide-item within hours of each other today.

7. **CI is a gate, not a suggestion.** After every push, confirm the run's
   conclusion with `gh run view --json conclusion` (never a piped watch).
   If your push turned main red, fixing it outranks your next task.
