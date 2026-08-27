# Scorecard — from-scratch shadows

Live SHA after bounce: `1baeaf634661` (matches `curl https://dailynest.io/health`)
Switches on: don't-trust-a-robot-brief / junk-stays-gone: **yes / yes**
  (`ROUNDUP_NOT_A_SOURCE` and `JUNK_FLOOR_BEATS_STORE` both `effective: true`)
Graded: the HTML artifact (what Gmail would show). Not the text dump.
These never went to Resend. Preview ≠ a letter a parent got.

**Writer SHAs (the box bounced more than once):**
- Wave 1 (18:33–18:47 UTC): live commit was `23f28a52` (careful first-two-letters read)
- Wave 2 (19:09–19:25 UTC): live commit was `1baeaf63` (copy a hidden kid item back). Frances/Andrea first spawn died mid-run on that bounce; these files are the re-spawn.

**Login tokens:** sanitizer run on the ten HTML files. `tests/test_no_committed_login_tokens.py` green. `SECRET_KEY` was rotated in the same afternoon restart (value not in this PR).

## Wave 1

| Family | Artifact | Subject | Junk to-do? | CC-only date? | Notes |
|---|---|---|---|---|---|
| Alix | `letters/2026-08-27T183320_alixgrosbard.html` | Tomorrow: Future Stars Basketball Camp + 27 more | No Nordstrom-class junk as a to-do | Not proven from HTML. **Theme Day / Google Labs not in the letter** (the known robot-brief date case) | 28 rows. One thing: schedule back-to-school physicals. Receipt: 67 emails, 7 need you. Dunk-tank volunteer slot (Jack's dad) is a grown-up shift sitting as a family row. Gymnastics waitlist is a real watch, not marketing. |
| Jordan K | `letters/2026-08-27T183359_jpkafenbaum.html` | Coming up: Point O'Pines Reunion: charter bus Sun + 16 more | No | Not proven from HTML | 17 rows. Charter-bus headcount + quote are real parent work. Two "Family Camp … last day" / "… ends" twins (Michigan, Maryland). |
| Becky | `letters/2026-08-27T184108_beckykatzdavis.html` | Tomorrow: North Street Bridge Construction + 35 more | Adult rows look like kid items | Not proven from HTML. "Watch for August 14 email" is dated Mon Aug 31 — that date may be the visit, not the already-past email | 36 rows. **Congressman Himes internship**, **SAT Exam** (+ Sunday alt), **GHS Student Innovation Grant** all sit on Millie. Dup soccer (OGRCC + Temple Sholom copies). Bridge construction as tomorrow's lead is odd. "Setup steps" leftover for SMNS. |
| Meg | `letters/2026-08-27T184111_meg.murphy07.html` | Tomorrow: Saltaire Camp: All-Camp Beach Day + 22 more | No | Not proven from HTML | 23 rows. Handbook attestation twice (Charlie + Louie) — same form, two kids, maybe fair. "Tell Jillian to set up Senior League" is a message-to-a-person, not a parent to-do. |
| Betty | `letters/2026-08-27T184741_bettyojones.html` | Tomorrow: Delta DL 259: Dublin to Minneapolis + 27 more | **Yes — `Fwd: There's Still Time to Join Us This Summer` is a dated Coming Up row** | Not proven from HTML | 28 rows. Flight as a row. Health enrollment twice (John + Mary). Rain-date make-ups in One thing and again as a to-do. |

## Wave 2

| Family | Artifact | Subject | Junk to-do? | CC-only date? | Notes |
|---|---|---|---|---|---|
| Frances | `letters/2026-08-27T190918_francesmfontaine.html` | Today: Summer Camp Session 10 ends + 28 more | **Yes — "Sign up to be notified when a Steve & Kate's Camp location opens near you"** | Not proven from HTML. `NYC Return` is a calendar blob with no kid fact | 31 rows. Vague `NYC Return` on Anthony. Leftover "Show 21 more" is a dump. |
| Andrea | `letters/2026-08-27T190936_andrea.mana2.html` | 7 things need you today | **Yes — RSVP-confirmation dump as a to-do; library hold as a to-do** | Not proven from HTML | 16 rows. Dup "Setup steps" (Keza + Zoe). Dup science test + Destination America (today + ongoing). |
| Lauren | `letters/2026-08-27T191954_lcfreeman.html` | No camp today | **Camp CEO ages 13–18 on Isabelle (elementary)** | Not proven from HTML. Puzzle Palooza titled "Register … on August 26" but dated Fri Sep 4 | 35 rows. Civic/teen Camp CEO. Auction party for middle-school parents on Charlie. |
| Samantha | `letters/2026-08-27T191052_samanthasrappaport.html` | **FAILED** | n/a | n/a | 273-byte fail page: `No OAuth tokens found for user 3c11e1aa-…`. Keep as evidence. Not a letter. Gmail is disconnected. |
| Heather | `letters/2026-08-27T192557_carraway.heather.html` | Today: Spirit Night at Willy's Mexicana Grill + 11 more | **No Nordstrom** | Not proven from HTML | 11 rows. **Nordstrom is not in this letter.** Spirit Night twice (Today + Ongoing). Real school to-dos (census, lunch balance, F&R meals). Still on 1.0 in the fleet; this is a 2.0 preview copy. |

## Checker switch A/B (same brief, twice)

`rows_newly_acted`: **inconclusive — not run**
Safe to flip checker extras? **no — inconclusive is not a yes**
Do not flip them in this ship.

Skipped on purpose: `/admin/shadow-flag-ab` is synchronous on the one web worker. This afternoon already had a health-timeout deploy and a second bounce that killed two preview threads. An extra A/B was not worth another 502.

## Temperature=0 on grok-4.6

**could not reach the key** (no `XAI_API_KEY` in this session). Report only. Do not pin in this ship.
