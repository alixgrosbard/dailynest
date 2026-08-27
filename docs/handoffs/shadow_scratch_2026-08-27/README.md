# From-scratch 2.0 shadows — 2026-08-27

Copies only. `persist=False`. No send to the family. No customer-state
writes. Live login tokens stripped before anything is committed.

**When:** after the afternoon bounce. Live `/health` ended at SHA
`1baeaf634661`. Both afternoon switches were on
(`ROUNDUP_NOT_A_SOURCE`, `JUNK_FLOOR_BEATS_STORE`).

The box bounced more than once:
- Wave 1 HTML was written while live was `23f28a52`
- Wave 2 HTML was written while live was `1baeaf63` (Frances/Andrea
  first spawn died mid-run on that bounce; files here are the re-spawn)

**How:** `GET /admin/oneshot-preview?memory=1&bg=1&days=2&user=EMAIL`
on the live box. One or two at a time — this is the one web worker.
HTML lands on `/admin/oneshot-shadows`. Grade that HTML, never the
plain-text twin. These never went to Resend.

**Sanitize before git add:**

```
python3 docs/handoffs/shadow_scratch_2026-08-27/sanitize.py letters/*.html
python3 -m pytest tests/test_no_committed_login_tokens.py -q
```

If a file was already pushed with a live token, scrubbing is not
enough. Rotate `SECRET_KEY`.

## Wave 1 — five letters

1. alixgrosbard@gmail.com
2. jpkafenbaum@gmail.com
3. beckykatzdavis@gmail.com
4. meg.murphy07@gmail.com
5. bettyojones@gmail.com

## Wave 2 — five more (ten total)

6. francesmfontaine@gmail.com
7. andrea.mana2@gmail.com
8. lcfreeman@gmail.com
9. samanthasrappaport@gmail.com (failed — no Gmail tokens; keep the fail page)
10. carraway.heather@gmail.com (still on 1.0; Nordstrom check — **not in the letter**)

Checker A/B (`/admin/shadow-flag-ab`) was **not** run. The one web
worker already 502'd this afternoon. Scorecard marks
`rows_newly_acted` inconclusive. That is not a yes.

This PR is for Claude to grade. Do not treat a preview as what the
family got in Gmail. Do not merge this PR — results only.
