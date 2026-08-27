# From-scratch 2.0 shadows — 2026-08-27

Copies only. `persist=False`. No send to the family. No customer-state
writes. Live login tokens stripped before anything is committed.

**When:** after the 2pm ET bounce (`/health` SHA `037903c7b67f`, both
afternoon switches on).

**How:** `GET /admin/oneshot-preview?memory=1&bg=1&days=2&user=EMAIL`
on the live box. One or two at a time — this is the one web worker.
HTML lands on `/admin/oneshot-shadows`. Grade that HTML, never the
plain-text twin.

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
9. samanthasrappaport@gmail.com
10. carraway.heather@gmail.com (still on 1.0; Nordstrom check)

Also run `/admin/shadow-flag-ab` (checker extras off vs on, same
brief, sends nothing). That is extra, not a substitute for the ten
full letters.

This PR is for Claude to grade. Do not treat a preview as what the
family got in Gmail.
