# Held 7am letters — Thursday 2026-08-27

Do not send these. Do not email Alix. Do not email families. Do not merge this as a product change. Do not deploy this branch.

A sibling set `DIGESTS_PAUSED` on live at 2:11am ET after Ben's letter. Claude's `KEEP 7AM` for Ben was already on this PR. After Courtney's preview saved we set the pause back to off (same live commit, env-only restart). Confirm `/admin/flags` before calling 7am clear.

Alix asked us to build tonight's 7am letters from **live** code, hold them, grade them ourselves, and put the letters plus the results here so Claude Code can read them.

Live commit when these were built: `8c4418f8` (`curl https://dailynest.io/health`). Checker-sees-the-sender's-words is **on**. Quote-verify and uncertain-class are **off**.

## What this folder is

| File | What it is |
|---|---|
| `letters/*.html` | The held preview HTML (admin key stripped, See-email login tokens stripped). What a parent would have seen. |
| `GRADE.md` | Per-family mechanical grade + parent read + log notes |
| `REPORT.txt` | A/B-shaped report even though `/admin/shadow-flag-ab` is **not on live** |

How each letter was built: `GET /admin/oneshot-preview?user=EMAIL&days=2&memory=1&bg=1` on live. `persist=false`, `send=false`. One family at a time. Never `/admin/oneshot-shadows/run?execute=1` (that emails Alix).

**Never commit live See-email links.** The HTML from `/admin/oneshot-shadows/view` includes signed `/email/<id>?u=&t=` URLs. Those tokens are treated as login and do not expire. Before `git add`, run:

`python3 scripts/sanitize_held_letter.py docs/handoffs/shadow_7am_2026-08-27/letters/*.html`

That replaces those hrefs with `#`. Dashboard and calendar links stay. `tests/test_sanitize_held_letter.py` fails if a letter in this folder still has a token.

## Do not send

These files are a rehearsal. Nothing was emailed to families or to Alix. A sibling paused 7am on live; Claude said keep the wave. Pause is set back to off.

## A/B spec (honor this; the endpoint is not live)

A "no differences" result can mean the switch is safe **or** evidence never reached the checker. Those look identical.

Every family must report how many rows carried `source_excerpt`. If that's zero on a letter that has rows, `_source_email_for` abstained and the test proved nothing — fail the gate, not a false pass.

Off-side must genuinely **unset** all three flags (`CHECK_ROW_EVIDENCE` is already 1 on the box, so "don't set the flag" is still ON). Brief with `check=False`. Fetch the email window once, same list both sides. Same roster as dress rehearsal (`oneshot_qa.live_roster_emails` / `oneshot_cutover.live_emails`).

Record **per family**, never netted:

- Rows that would newly disappear (hide/fold/relabel/undate) with title, class, reason — the gate number
- Rows the switch would stop removing
- Rows whose treatment changed
- Rows carrying `source_excerpt` (the null-result check)
- Any `[check-evidence]` excerpt-cap line

Safe to flip only if **all**: zero newly disappear, every family conclusive (errors are fail, not no-change), **and** excerpts actually landed.

The A/B code with excerpt-counting lives on this branch (`shadow_flag_ab.py`). It is **not deployed**. Live letters were graded from HTML + Render logs instead.

Live `[check-evidence]` only prints when the 40-row excerpt cap is hit. Silence is **not** a count of excerpts.

## 7am roster (digest_time 07:00)

Allowlist: alixgrosbard, andrea.mana2, bettyojones, meg.murphy07.

Promoted, also 7am: allison.hamilton33, ashleykrusso, ashleywdeitch, bfzaretsky, blairfrosenberg, courtney.glickman, danielehoffman97, danielle.alexandra.aaron, emily.silnicki, emilyschiller27, erica.s.cohn, heather.n.soffer, jenna.p.wood, mark.anfang, zrousou (all gmail).

Order: founder first, then the two Ashleys, then the rest. Sequential. Cap so this finishes before 10:30 UTC.

**Roster is done.** All 19 letters are in `letters/`. Last file: `2026-08-27T073452_zrousou.html`. Do not start another preview. Nothing was emailed. Pause is off — 7am at 11:00 UTC will send unless someone else pauses. Do not merge this as a product change. Do not deploy this branch.
