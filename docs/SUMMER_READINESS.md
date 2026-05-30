# DailyNest — Summer Readiness Plan

*Draft v1 · 2026-05-29 · branch `feature/summer-readiness` (off `main` @ `ffe71e9`)*

> **This is a draft to argue with, not a finished plan.** Every recommendation is grounded in the real code on this branch (file:line cited throughout), but the strategic calls are mine to defend and yours to change. Decisions I think are genuinely yours are flagged inline and collected at the bottom. Nothing here has shipped. Nothing is committed to `main`.

---

## 🧒 The whole thing, explained like you're 5

> School is ending, and the school emails that DailyNest is really good at reading are about to be replaced by **camp emails** — which are messy, come in weird shapes, and sometimes hide all the important dates inside a giant 40-page PDF.
>
> Here's the surprising good news: **we don't need parents to do anything new.** DailyNest already reads their whole inbox every morning, including camp PDFs, calendar files, spreadsheets, and even photos of schedules. The camp info is *already inside our machine the day it arrives.*
>
> But three things are broken for summer: **(1)** a camp that runs "June 25–Aug 14" *disappears* from the email the day after camp starts (a tiny date bug — the biggest and cheapest fix). **(2)** Some real camp emails get *silently thrown in the trash* before we ever read them, because they come from addresses that look like junk mail. **(3)** When the important stuff *is* found, it's buried in the middle of a long list instead of at the top.
>
> So the plan is: **fix the bugs, stop trashing camp emails, and put the camp stuff at the top of the morning email parents already read** — without building any new buttons or pages, because your own data says **parents read the email and almost never click anything or visit the website.**

---

## 0. State of play (read this first — it changes the brief)

Two findings reshaped this plan before a line of it was written:

**(a) The brief described `main`; the active checkout was a stale branch.** Your task brief listed `attribution_rules.py`, `ics_parser.py`, and a multi-format attachment pipeline as existing — they exist on **`main`**, but the session started on `feature/sms-capture`, which is **52 commits behind** and missing all of it (B-1 … B-30, the `.ics/.docx/.xlsx`/OCR extractors, the deps). This plan is written against the **real, up-to-date `main`** code, now isolated on `feature/summer-readiness`. The slice numbering picks up at **B-31** because B-1 … B-30 are already shipped.

**(b) Your own freshest doc says the digest is a read, not an app.** `docs/FEATURE_IDEAS_2026-05-29.md` (data-backed): **78% of digests opened, ~19 unique clickers all week, "+ Calendar" is the *least*-used feature (2 people/week), and 61% of customers have never visited the dashboard since signup.** Its rule: *"Anything that drives people to the dashboard — reject on sight."* This is the **governing constraint** for the whole summer plan, and it directly contradicts one line of the brief (more below).

**The biggest strategic pivot this forces:** the brief calls **"Slice A: camp schedule upload flow"** the biggest unlock. It isn't — because an upload page lives on the dashboard 61% never open. **The real unlock is that camp schedules are *already* ingested every morning by the Gmail scan** (PDF, `.ics`, `.docx`, `.xlsx`, and image-OCR all extract automatically — `gmail_client.py:175-224`). The camp doc is in our system the day it arrives. The summer job is therefore not "build a way to get camp docs in" — it's **fix what happens to them downstream and surface them inside the email.**

> 🧒 *Two surprises: we were looking at an old copy of the code, and the real lesson from your data is "parents read, they don't click." Both are now baked in.*

---

## The governing principle: build for the read

Every recommendation below obeys these rules, taken straight from your data doc:

1. **Deliver value *inside the email.*** No feature may depend on a dashboard visit, a button parents won't press, or a click-through to Gmail.
2. **The four read-first bets are the lens.** Everything summer maps onto: **#1 "Needs you"** (open decisions — deposits, forms, RSVPs, registration windows — surfaced at the top and carried forward so they never silently vanish); **#3 answer-in-row** (show the dollar amount / pickup window / link *in the row* so "See email" becomes unnecessary); **#4 lead-with-what-matters, never clip** (rank the rows that need a parent to the top, *then* truncate). Bet **#2 (keepsake)** is school-year-end, but resurfaces as an end-of-summer "Maya's summer at camp" recap for Cohort A.
3. **It's a *daily* email**, sent every morning in each user's timezone. Monday is just the busiest day to show off (camp week-transitions land Monday); the plan must also work on a quiet Wednesday.

---

## (a) The summer digest experience, per cohort

Design rules applied to every cohort (read-first):

- A **"Needs you"** block renders at the very top, above the hero. It's fed by a *new persistent read* of still-open decisions — not just today's parse — so an open deposit or form **carries forward day to day** and only leaves when paid/submitted/dismissed. (Today there is no such read — `get_week_ahead_events` returns only dated future events; an undated open RSVP silently stops appearing. This is the §(f) bet-#1 fix.)
- **Every row answers its own question inline** (amount, what-to-bring, time *window*, the actual link) — never a bare title + "See email."
- Rows are sorted **priority-first, then by date, *before* the cap cuts** — so a deposit four weeks out survives truncation and a low-value newsletter event gets cut. Never clip a dated kid item.
- **No dashboard-push surfaces** in the summer body (no "Open Dashboard," no "+N more on your timeline →" `/history` link, no "Add your kids / Share the load" tip callouts).

### Cohort A — one sleepaway camp all summer
- **Surfaces:** a pinned "At camp" anchor line (which camp, which session, the next two fixed anchors — Visiting Day, pickup); the **photo-feed link inline** whenever the camp posts (the daily emotional hook); care-package/mail cutoffs, deposits, and forms in "Needs you" with amount + date; special-event days (Visiting Day, Color War, banquet) surfaced as dated anchors as they approach.
- **Stays quiet:** mid-summer, most days there's genuinely nothing to do — the email should *say so plainly* rather than manufacture rows. Camp store/alumni/photo-package promo suppressed.
- **Cadence:** heavy late-May/early-June (logistics surge), quiet mid-summer (photos + the occasional deadline), heavy again in August (pickup, transport).

### Cohort B — day-camp shuffle
- **Surfaces:** week transitions, loudest on changeover day — last day here, next week's camp, the new **drop-off window** (a window, not a point), new address, pack list — all inline; per-week open forms and payments stacked in "Needs you" and carried forward.
- **Stays quiet:** repetitive daily camp-portal "today's schedule" emails when nothing changed.
- **Cadence:** spiky — dense Friday (week ending) and Monday (week starting), lighter mid-week. **Highest clip risk of any cohort** → this is the cohort that justifies never-clip ranking.

### Cohort C — mostly home
- **Surfaces:** parent-to-parent `gmail.com` playdate threads (who/when/where inline); library/museum **program registration windows** (close-date + sign-up link in the row).
- **Stays quiet:** almost everything most days — often a 2–3 line email. Resist padding.
- **Cadence:** flat and light. A "Needs you" registration window is often the only reason a row appears.

### Cohort D — travel-heavy
- **Surfaces:** flight/hotel/rental **confirmations** with the record locator + time inline; friends'-visit and household logistics.
- **Stays quiet:** airline/hotel *promo* blasts (suppress) vs. *confirmations* (surface) — the precision split matters most here.
- **Honest caveat:** the product-as-built actively *suppresses* hotel confirmations today (Hilton/Marriott/Orbitz/Kayak are on the marketing denylist — `attribution_rules.py:221-225`), while airlines pass. Cohort D needs a scanner change to work at all; it's the weakest fit and a candidate to explicitly scope **out** of this phase.

> 🧒 *Cohort A = one camp all summer (mostly quiet, photos + a few big dates). B = a different camp every week (busy, lots of "don't forget" stuff). C = home (playdates, library sign-ups). D = traveling (plane/hotel stuff). Each gets a differently-shaped morning email.*

### Worked mocks (what the actual email looks like)

**Mock 1 — Cohort A · Monday July 14 (mid-camp, a busier day)** — kid: Maya Rosen, Camp Walden 2nd session.

```
Subject: Care package cutoff is Thursday, and Maya's Visiting Day is set
Preheader: New photos are up. One thing needs you this week.
──────────────────────────────────────
   DailyNest        MONDAY · JULY 14
──────────────────────────────────────
NEEDS YOU
 ● Care package cutoff — Thu Jul 17
   Walden mails packages Thursday. Send to:
   Maya Rosen, Bunk 7, Camp Walden, 14 Lake Rd,
   Diamond Point NY 12824. No food (bunk rule).
 ● Visiting Day RSVP — by Jul 25
   Sun Aug 3, arrival 10:00–11:00 AM. One car per
   family. RSVP: waldencamp.com/visit/rosen

Hi — Maya's on day 9 of her 2nd session. Quiet
week ahead at camp, and the big date's now set.

AT CAMP
Camp Walden · 2nd session · June 29–Aug 8
Next: Visiting Day Sun Aug 3 · Pickup Fri Aug 8 (10 AM)

📷 New photos this morning — 42 in Bunk 7's album.
   bunk1.com/walden/rosen

COMING UP
Aug 3  Visiting Day · arrive 10–11 AM
Aug 8  Pickup day · 10:00 AM, main lot
──────────────────────────────────────
Settings · Unsubscribe
We'll never make you log in to read this.
```

**Mock 2 — Cohort A · Wednesday July 16 (a genuinely quiet day)** — proves the *daily* cadence on an empty day.

```
Subject: All quiet at Walden — new photos are up
Preheader: Nothing needs you today. Just a peek at Maya's week.
──────────────────────────────────────
   DailyNest        WEDNESDAY · JULY 16
──────────────────────────────────────
Hi — quiet day at camp, which is exactly what a
good camp week looks like. Maya's on day 11.
No news is the news.

AT CAMP
Camp Walden · 2nd session · June 29–Aug 8
Next: Visiting Day Sun Aug 3 · Pickup Fri Aug 8 (10 AM)

📷 6 new photos since yesterday — she's at the lake.
   bunk1.com/walden/rosen

Still ahead (nothing due yet):
Aug 3  Visiting Day   ·   Aug 8  Pickup day
──────────────────────────────────────
Settings · Unsubscribe
```

> The "Needs you" block **self-suppresses** when nothing's open. ~6 lines of body. This is the proof the daily earns its slot even on empty days.

**Mock 3 — Cohort B · Monday July 14 (last day of week-3 camp; week 4 starts tomorrow)** — kids: Leo & Nina Castellano. Visibly denser.

```
Subject: Week 4 starts tomorrow at Asphalt Green — new drop-off + pack list inside
Preheader: 3 things need you, plus tomorrow's new address and window.
──────────────────────────────────────
   DailyNest    MONDAY · JULY 14 · WEEK AHEAD
──────────────────────────────────────
NEEDS YOU
 ● Week 6 balance due — Fri Jul 18
   Asphalt Green, $485 for Leo (Jul 28–Aug 1).
   Pay: asphaltgreen.org/pay/castellano
 ● Health form — due before Jul 28
   Nina's form still open for the Aug session.
   asphaltgreen.org/forms/nina
 ● Early-bird week 8 — closes Jul 20
   $50/wk off if booked by Sunday. 2 spots left.
   asphaltgreen.org/book

Morning — today's the last day at Steve & Kate's,
and tomorrow everything moves. Here's the switch.

TODAY · Mon Jul 14
8:00–9:00 AM  Drop-off, Steve & Kate's (last day)
3:30–4:00 PM  Pickup — bring home the tie-dye + bottle

TOMORROW · Tue Jul 15 — NEW CAMP
Asphalt Green Sports Camp · week 4
📍 555 E 90th St (NOT the W 65th site)
Drop-off WINDOW 8:45–9:00 AM · Pickup 3:45–4:15 PM
Pack: swimsuit + towel (pool daily), labeled water
bottle, sneakers, sunscreen on already, nut-free lunch.

COMING UP THIS WEEK
Wed Jul 16  Pizza Wed — $5 cash, send with Nina
Fri Jul 18  Week 4 ends · early 3:00 PM pickup

LOOKING AHEAD
Jul 21  Week 5 · Brooklyn Robot Foundry, 9 AM
Jul 28  Week 6 · Asphalt Green
──────────────────────────────────────
We'll never make you log in to read this.
```

> The priority-sort guarantees the week-6 balance and the early-bird window (both dated weeks out) survive even if the day's row count pushes toward Gmail's clip threshold.

---

## (b) Customer-facing summer pre-flight

### 1. Send an email blast to all active users now? **Yes — this week.**
Camp confirmations, balance-due notices, pack lists, and form deadlines surge **in May** — the window where DailyNest's parsing either wins a parent's trust for the whole summer or quietly misses the one $485 deadline. A short heads-up does three things: sets the expectation that camp mail is now in scope, tells parents the one thing that actually helps coverage, and **asks for zero dashboard labor.**

**Subject:** Camp emails are starting. We've got them.

**Body (draft — do not send without your sign-off):**
> Hi {first_name},
>
> Camp season's kicking off, which means your inbox is about to fill up with confirmations, balance-due notices, pack lists, and forms with deadlines buried three paragraphs down.
>
> Here's the good news: *DailyNest already reads those.* Drop-off windows, the deposit amount, what to pack, the form due date — they'll show up right in your morning email, in plain language, so you don't have to dig.
>
> One thing that helps us catch everything: when a camp asks which email to use, give them the same inbox DailyNest watches — the one this email landed in. If a camp's already emailed a different address, just forward that confirmation to yourself here and we'll pick it up on the next read.
>
> That's it. No setup, nothing to log into. Your summer mornings just got a little quieter.
>
> — The DailyNest team

Voice check: contractions throughout, no corporate phrasing, no emojis, brand emphasis on *DailyNest already reads those.* The CTA is **"forward to yourself / point your camp at the right inbox"** — zero new infrastructure, rides the existing Gmail scan, **no dashboard link.**

> ⚠️ **Timing dependency:** the blast's promise ("we catch the deadline, the amount, what to pack") is only *true* once **B-31** (in-progress range survival) and **B-33** (stop trashing camp emails) are live. Ship those first, then send.

### 2. How do we get a camp schedule *in*, without the dead dashboard?
**We mostly already have it.** DailyNest reads the parent's Gmail every morning and auto-extracts all five formats. So the headline answer is: **nothing to do — point the camp at the watched inbox.** For the rare camp that emails a different address, the CTA is **"forward it to yourself."** A dashboard upload stays alive only as a once-a-summer escape hatch for the camp whose email is *just a portal link with no attachment* (see §c). Inbound email-forwarding to a DailyNest address is **rejected** — it's new infrastructure (no inbound mechanism exists today) and re-introduces the exact "ask a button-averse parent to actively send" friction that killed SMS.

### 3. One-time "tell us about your summer" cohort capture
Placed at **signup** (a new one-time `/onboard/summer` step between `onboard()` and `onboard_children()`), persisted to a new `users.summer_cohort` column and fed into the per-user parser context. For **existing** customers mid-summer, the same questions ride **inside a digest row** as one-tap signed links (reusing the existing signed-link pattern that powers "+ Calendar"). **Never a dashboard interstitial.**

| Q | Options | Routes to |
|---|---|---|
| **Q1. What's the shape of your kids' summer?** | Sleepaway camp · Day camp · Mostly home · Lots of travel · *A mix → Q1b "which is biggest?"* | the cohort |
| **Q2. If there's a camp, does it change week to week?** | Same camp all summer · Different camp most weeks · No camp | A vs. B vs. C/D |
| **Q3. Who else should see the summer plan?** | Just me · Add a co-parent/nanny (inline field) | recipients (no cohort effect) |
| **Q4. How loud do you want summer mornings?** | Everything dated · Only what needs me + the big anchors | cadence/quietness dial |

Mapping (abridged): *Sleepaway + same camp → **A*** (pin "At camp" line, photo links inline, allow truly-empty days). *Day camp + different weeks → **B*** (loud on Fri/Mon, windows + addresses + pack lists inline, stack forms in "Needs you," most aggressive priority-rank). *Mostly home → **C*** (minimal; "Needs you" reserved for registration windows). *Travel → **D*** (whitelist confirmations, suppress promos). *Q4 "only what needs me"* → tighten caps to "Needs you" + dated anchors only.

> 🧒 *We'll send one calm email now ("camp mail's coming, we've got it — just point your camp at this inbox"), and ask 4 quick questions once so each family's summer email is shaped right. No new website to visit.*

---

## (c) The camp-schedule ingestion play

**The framing conflict, resolved:** the brief calls a dashboard upload the biggest unlock; the read-first thesis says reject anything dashboard-bound. The deciding fact settles it — **DailyNest already extracts PDF / `.ics` / `.docx` / `.xlsx` / image-OCR from Gmail attachments automatically, every morning, with zero user action** (`gmail_client.py:175-224`). The camp doc is already in the system. So the play is **not a new front door — it's fixing what happens downstream and grouping/surfacing it.**

### The three paths, assessed against real code

| Path | Verdict | Why |
|---|---|---|
| **1. Email-forward to an inbound address** | ❌ **Reject** | No inbound mechanism exists (`web_server.py:4193` is the only `/webhooks/` route — Resend *outbound* telemetry). Building it = new MX + new provider (Resend has no inbound product) + a spoofing/abuse surface + recurring cost. And it re-introduces the SMS "ask them to actively send" friction — to ingest a doc *we already received.* |
| **2. Dashboard `/upload`** | ⚠️ **Keep as rare fallback** | The route exists and works (`web_server.py:17374+`, two-step review→confirm) but is **PDF-only**, `@onboarding_required`, on a page 61% never open. Worth keeping *only* for the portal-link-only camp — reframed as a digest-row escape hatch, and broadened to all five formats for consistency. |
| **3. Lean on better parsing (the already-scanned email)** | ✅ **Primary** | Highest leverage, best read-first fit, asks the parent to do **nothing.** The camp doc is already ingested; the gaps are all downstream (below) and most fixes are zero-cost. |

### The design (primary path)

**Parser path:** route camp docs through the **existing email parser** (`claude_parser.parse_emails`), *not* the thinner `calendar_pdf_parser`. The email path gives camp events the full validator stack for free — child attribution, grade-mismatch (B-9), urgency (B-6), dedup, and the verifier pass — which the upload parser lacks. (The byte-level PDF cores are identical, so there's no quality reason to keep the second path for the email case.)

**The downstream fixes (this is the actual work):**

1. **In-progress range survival — the headline, zero-cost fix.** A "June 25–Aug 14" session *is* extracted correctly as one event with the end stored in `pending_events.end_time` (B-5/B-22). But **every past-date filter keys only on the *start* date** — `claude_parser.py:592-595`, `digest_sender.py:4377-4391`, and the DB reads `get_week_ahead_events`/`get_unconfirmed_events` (`database.py:4296`). A `grep` of the whole tree confirms **there is no `end_date >= today` survival clause anywhere.** So the session **silently disappears the day after camp starts** and stays gone the entire time the kid is at camp. Fix: OR an `end_date/end_time >= today` clause into the two Python filters and the two DB reads. **Zero tokens, zero cost, ~4 small edits, highest value in the whole plan.**

2. **40-page-PDF middle pages dropped.** The body is truncated at `max_body_length=12000` (40% head / 60% tail — `claude_parser.py:2144-2151`), and the newsletter date-sweep is head-only `body[:12000]` (`:783-784`). A Color-War date on page 18 lands in the discarded middle. Fix (code, not prompt): widen the newsletter second-pass to fire on attachment-bearing emails and run over the **full untruncated** PDF text in windowed chunks. Cost is isolated to seasonal PDF-bearing emails (~+$0.005 each) — *not* a global `max_body_length` increase (the code comment already documents why 25k was rejected: the 240s gunicorn ceiling).

3. **Batch grouping + one-tap revoke.** Today there's no record that one 40-page PDF produced N events, so you can't undo it as a unit. Add one table + one nullable column, following the inline-migration convention:

```python
# One row per ingested doc, so a single source's N events/actions
# can be revoked as a batch. NULL source_id = existing per-email path,
# byte-identical to today.
CREATE TABLE IF NOT EXISTS ingestion_sources (
    source_id TEXT PRIMARY KEY,
    user_id TEXT, household_id TEXT,          -- household_id = forward-compat
    source_type TEXT NOT NULL,                -- attachment|email|upload|ics
    source_ref TEXT, label TEXT,
    event_count INTEGER DEFAULT 0, action_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    revoked_at TIMESTAMP                       -- NULL = live; set = batch revoked
)
# + nullable source_id column on pending_events / action_items / child_history
```
New CRUD: `create_ingestion_source(...)`, `get_events_by_source(source_id)`, `revoke_source(user_id, source_id)` (sets `revoked_at`, soft-deletes children via the existing `dismissed_at` idiom, idempotent, user-scoped).

**Confirmation, read-first:** camp events go **live immediately** (no review queue — the cost of a wrong-but-silent add is a dismiss, and your data says parents dismiss readily). The *next morning's digest* leads with a grouped, in-email block — **"From Camp Walden's schedule — 6 dates added"** with the dates listed inline — ending in a single signed link **"Not ours? Remove all 6 →"** (`GET /source/<id>/revoke`, reusing the existing signed-link round-trip). **No per-event in-email editing** (the Edit button is near-dead). The `/upload` fallback keeps its existing per-event review screen for the rare deliberate visit.

> 🧒 *We don't need a new "upload your camp schedule" page — the camp's PDF is already in DailyNest the morning it arrives. We just have to (1) stop the camp from vanishing the day after it starts, (2) read the middle pages of giant PDFs, and (3) show the parent "here are the 6 dates we found — tap once if these aren't yours."*

---

## (d) Smart-scanner adjustments (Slice B)

**Already solved — don't re-touch:** `iclasspro/campminder/campbrain/campdoc/jackrabbitclass` are in `AUTO_INCLUDE_KEYWORDS` (Tier 4); `jackrabbitclass.com/jackrabbittech.com/hisawyer.com` are in the activity-platform allowlist (Tier 2.5); B-13 already declawed Mailchimp footer boilerplate; the AI classifier already treats camp as kid-relevant. **A camp email that *reaches* the AI is reliably included.** The gap is purely the **pre-AI hard-skip.**

**The load-bearing bug:** the cascade is first-match-wins, and **Tier 2.1 marketing-sender** (`smart_scanner.py:1116-1137`, calling `attribution_rules.is_marketing_sender`) runs **above** the school-token, kid-name, and keyword rescue tiers. `is_marketing_sender` flags any domain starting with `mail.` / `email.` / `news.` / `updates.` / `members.` etc. **unless it ends `.org`/`.edu`** (`attribution_rules.py:151-181`, `:256-259`). Camps are commercial `.com` and routinely send logistics from exactly those subdomains. So **`confirmations@email.iclasspro.com`, `news.ultracamp.com`, `mail.campX.com` are silently dropped before any rescue tier — and the 40-page PDF inside is never even fetched.** This is the single biggest camp correctness hazard.

**The fix (one function, both call sites, zero tokens):** mirror the existing `.org/.edu` exemption with a small explicit camp-platform set in `is_marketing_sender`:
```python
_CAMP_PLATFORM_ROOTS = frozenset({
  'campspot.com','ultracamp.com','campminder.com','campbrain.com','campdoc.com',
  'iclasspro.com','activenetwork.com','active.com','jackrabbitclass.com',
  'jackrabbittech.com','hisawyer.com','sawyer.com'})
# after the .org/.edu continue:
root = '.'.join(domain.split('.')[-2:])
if root in _CAMP_PLATFORM_ROOTS: continue   # logistics ride mail./email./news.
```
Why it doesn't open the floodgates: it carves a hole on the **domain** only. The platform's *promotional* blast is still caught on its **content** downstream — Tier 6/6.5 (subject promo regex: `% off`, `last/final day`, `BOGO`) and the AI classifier's promo-skip. So *"Your camper's cabin assignment + packing list"* survives while *"Last day — 30% off 2027 early-bird"* still dies. (Also add the six missing roots to the Tier 2.5 allowlist as belt-and-suspenders.) **Named platforms only — never "any `.com`."**

**The highest-leverage free idea:** Tier 3 auto-includes any sender whose domain contains a registered child's compressed **school** string (`smart_scanner.py:1207-1214`, fed from `children.school` via `_load_user_context`). **If Slice C writes the family's camp name/domain into the child record, every email from that camp auto-includes at Tier 3 with zero tokens and zero new scanner code.** "Camp Walt Whitman" from `walt-whitman.campminder.com` → compressed `waltwhitman` is a substring of the canonical domain → Tier 3 hit. The family tells us their camp once; no global registry needed.

**⚠️ CLAUDE.md correction:** it claims `_user_in_promotions_allowlist` returns `True` for everyone. **It does not** — `smart_scanner.py:915` is a literal membership test against the 14-email `LUP_DIGEST_ALLOWLIST_INTENDED`, AND Tier 6/6.5 is gated behind the off-by-default `PROMOTIONS_HARD_SUPPRESS_ENABLED`. So promotions hard-suppress is **dormant for all but 14 users** today. Good news for camp (low blast radius); but if you ever flip the flag and widen the allowlist, the subject regex would start eating "Last day to register" camp urgency — flag, don't fix.

> 🧒 *Some real camp emails get thrown out as "junk" before we read them, just because their address starts with "mail." or "news." We'll teach the junk-filter to recognize the big camp companies and let their emails through — while still tossing their actual "buy our merch" ads.*

---

## (e) Parser-prompt tightening (Slice D)

Baseline: the prompt literal is **≈12,510 tokens** (`claude_parser.py:952-1810`), ~13k at runtime. Sonnet input ≈ $3/M. **Lean hard on tightening; add no new schema fields.** B-5/B-22 already handle date ranges and cross-month correctly, so the focus is the *remaining* gaps.

| Gap | Current behavior | Fix | Type | Cost |
|---|---|---|---|---|
| **0. In-progress range vanishes** | Extracted right, then deleted by start-date-only filters | OR `end_date/end_time >= today` into 2 filters + 2 DB reads | **CODE** | **0 tokens, $0** — *the dominant win* |
| **1. Drop-off/pickup time windows** | "8:00–9:00 am" → keeps one time, loses the window | One line under rule 2e: window start → `date`, full window → `description` | TIGHTEN | ~+35 tok (~$0.0001/batch) |
| **2. Theme days buried in long PDFs** | Middle of a 40-page PDF truncated out | Broaden newsletter second-pass on `has_pdf`; sweep full PDF in chunks | **CODE** | ~+$0.005 per PDF-email only (isolated) |
| **3. Recurring weekly day-camp** | Rule 4 collapses a 6-week shuffle to one event | Carve-out: distinct weekly camp sessions are each their own range event | TIGHTEN | ~+50 tok (~$0.00015/batch) |
| **4. Dates stated months ahead** | **Already works** (rules 2/2a/2d/5) | none | — | — |

**Per-batch prompt growth from tightening ≈ +85 tokens ≈ 0.7% over baseline ≈ +$0.0003/batch. Acceptable.** No new schema, no new deps, no global `max_body_length` increase. The biggest win (Gap 0) costs nothing. Note one deferred sibling: `ics_parser` does **not** expand `RRULE` (`ics_parser.py:229-230`), so a camp shipping "every Mon–Fri" as one recurring calendar event under-counts; discrete per-session `.ics` files are fine. Defer unless a real camp ships RRULE.

> 🧒 *The date-reader is already good. We just teach it three small camp things — pickup "windows," reading the middle of huge PDFs, and treating "a different camp each week" as separate weeks — and the most important fix (camp not disappearing) is free.*

---

## (f) Digest layout for summer — mapped to the four read-first bets

All render-layer (zero parser-token cost). The assembly happens in `_generate_html_v2` (`digest_sender.py:6738-7466`); the section-order f-string at `:7414-7431` is the single insertion surface.

- **Bet #4 — never clip (ship to all cohorts, Cohort B is the beneficiary).** Truncation today is **date-ascending only**; the parser emits a `priority` flag and main.py persists it, but **the renderer never reads it** in the sort path. So a priority deposit and a filler newsletter sort identically and the *latest* item (often the deadline weeks out) gets cut. Fix: sort `(priority desc, date asc)` in `_v2_render_sorted_rows` (`:2451`) *before* the `[:N]` caps (`:6795-6797`); treat dated kid items as never-clippable. Optional: a real `len(html)` guard before send (there's a clip *comment* at `:6784` but no actual byte measurement).
- **Bet #3 — answer-in-row.** Rows never render `description` today (it's passed only into the calendar URL — `:3394`). Render it as a one-line inline detail under the title in `_v2_render_event_row` (~`:3475`): the pickup window, the address, and the registration link as a real inline link (reuse the CTA pattern from the paused announcements block).
- **Bet #1 — "Needs you" carry-forward.** Doesn't exist today. Add `_v2_render_needs_you_block` (model on the paused `_v2_render_notable_announcements_block`, `:6081`) at the very top of the body. Its data source is a **new persistent reader** `get_open_action_items(user_id)` = `WHERE done=0 AND dismissed_at IS NULL AND hidden_at IS NULL AND (deadline IS NULL OR deadline >= date('now'))` — *union*ed with today's freshly-parsed actions, so an open deposit/form carries forward until paid/dismissed. Zero tokens (DB + render). Reuse existing `priority`/`deadline`/`urgency` — **don't** add a parser field this phase.
- **Bet #2 echo + Cohort A "This week at camp."** A calm prose block (not action rows) — the active session, this week's sub-events (visiting day, color war), the next mail-drop window, photos-posted note. New `_v2_render_camp_week_block` (model on `_v2_render_recap_block`, `:5925`), slotted after the narrative. **Hard dependency on Gap 0** — without the `end_date` fix it renders empty all mid-summer.
- **Lookahead depth — cohort-aware, not global.** The horizon is already 60 days at the DB layer; the bottleneck is two caps (`main.py:1120` `[:10]`, `COMING_UP_CAP=8`). Raise them **for Cohort A only** (deeper camp planning); leave C/D at 10/8 so they stay calm. A blunt global 30-day window would clutter C/D and worsen clip risk.
- **Cut for summer:** the TIPS block ("Add your kids / Share the load" — dashboard-bound, Edit near-dead), the new-names heads-up (would fire constantly on camp-vendor senders and routes to the dashboard), the `/history` overflow link and footer "Open Dashboard." Gate off, don't delete (so re-enabling is one line).

> 🧒 *Put the stuff that needs a parent at the very top and keep it there until they handle it; show the answer right in the line; never let the important thing get cut off the bottom; and for one-camp families, add a little "here's how camp's going this week" paragraph.*

---

## (g) Risks + rollback

### Per-cohort, what could break for a real customer
- **Cohort A (highest risk):** ship the "This week at camp" block *without* the Gap 0 fix → camp vanishes mid-summer and the block renders empty for 6+ weeks — the exact reassurance window the parent wants. Also: a camp blast from `news.campX.com` is hard-skipped at Tier 2.1 → visiting-day/emergency emails never arrive.
- **Cohort B (clip cohort):** high volume on transition Mondays; without priority truncation the deposit deadline weeks out is exactly what gets cut.
- **Cohort C:** generic-subject `gmail.com` playdate emails with no kid name lean entirely on the AI classifier; a global lookahead widen would clutter C's quiet inbox.
- **Cohort D:** hotel confirmations are *suppressed by design* today — a Cohort-D surface would show nothing without a scanner change. **Recommend scoping D out of this phase** (it's at the edge of the "no features for un-named cohorts" rule, and the fix is a scanner change, not digest-quality).

### Silent-failure modes (item disappears with no trace — the dangerous ones)
1. **Camp email hard-skipped at Tier 2.1** (commercial `.com` on a `mail./news.` subdomain) — fixed by §d. *No log surfaces this to the customer.*
2. **In-progress range deleted** by start-date-only filters (§c/§e Gap 0) — fixed by B-31.
3. **Theme day truncated** out of a 40-page PDF — fixed by B-34.
4. **Promo-backstop drop:** `_enforce_promo_backstop` drops any item whose sender domain is in `EXCLUDE_SENDER_DOMAINS`. **Hard rule: never add a camp/booking domain to that denylist** — it would kill camp at both scanner and parser layers.
5. **Dedup collapsing drop-off vs. pickup:** dedup keys on `(title, kid, date)` — *not time* — so two same-day camp events with near-identical titles can collapse, losing the pickup window. A date-tightening slice must not worsen this (regression-lock it).
6. **Digest clipped by Gmail:** no `len(html)` guard; date-ascending truncation means the clipped tail is the latest = the deadline. Fixed by §f bet #4.

### Rollback path per slice (tied to the repo's real patterns)
- **Scanner / ingestion slices:** gate behind a call-time env flag (`CAMP_AUTO_INCLUDE_ENABLED`, `CAMP_INGESTION_ENABLED`) mirroring `PROMOTIONS_HARD_SUPPRESS_ENABLED` — a Render flip reverts with no redeploy. The new `source_id` column is NULL-by-default, so the existing path is byte-identical when off; a bad camp batch is revocable via `revoke_source`.
- **Parser slices:** `git revert` the one commit (the prompt is a single literal; next scan uses the reverted text, no redeploy of state). **Gap 0 is the safe exception** — a 4-line pure-Python backout. Keep the canary `tests/test_integration_digest_pipeline.py` green.
- **Layout slices:** `_generate_html_v2` is already wrapped in `try/except` with a v1 fallback, so a render bug in any new block degrades to the old layout rather than failing the send. Each new block is one builder — set it to `return ''` (the repo's own pause idiom) for an instant kill.
- **Customer email:** copy lives in string literals (no DB state); revert the commit, or gate sends behind a recipient allowlist during ramp.

> 🧒 *The scary failures are the silent ones — a camp email getting thrown out or a date disappearing with no error. We've listed every way that can happen and made sure each fix has an "off switch" (a flag you flip, or a one-line undo) so nothing can quietly break a real family's summer.*

---

## Phase 3 — the slice plan (one commit each: code + regression test + Production Log entry)

De-conflicted into a single sequence. Letters map to the brief's slice themes (A=ingestion, B=scanner, C=email/onboarding, D=parser, E=layout).

**Wave 0 — foundation (zero-cost, unblocks everything, ship immediately):**
| # | Slice | What | Cost | Kill switch |
|---|---|---|---|---|
| **B-31** | D | `end_date/end_time >= today` survival in 2 parser/digest filters | 0 | 4-line revert |
| **B-32** | A/D | same `OR end_time >= now` in `get_week_ahead_events` / `get_unconfirmed_events` | 0 | revert |
| **B-33** | B | `_CAMP_PLATFORM_ROOTS` exemption in `is_marketing_sender` + activity-platform list | 0 | env flag / delete domains |

**Wave 1 — parser quality + ingestion plumbing:**
| # | Slice | What | Cost |
|---|---|---|---|
| **B-34** | D | big-PDF middle-page survival (windowed full-PDF second-pass) | ~$0.005/PDF-email |
| **B-35** | D | prompt tighten: pickup-window line + weekly-camp carve-out | ~+85 tok/batch |
| **B-36** | A | `ingestion_sources` table + `source_id` columns + CRUD | 0 |
| **B-37** | A | email-path batch tagging (camp attachment → one source) | 0 |

**Wave 2 — read-first layout (the visible payoff):**
| # | Slice | What | Depends on |
|---|---|---|---|
| **B-38** | C | summer cohort capture (signup column + `/onboard/summer` + in-email for existing) | — *(supplies the cohort signal)* |
| **B-39** | E | priority-ranked truncation (never-clip) | — |
| **B-40** | E | answer-in-row inline detail | B-35 (richer) |
| **B-41** | E | "Needs you" carry-forward + `get_open_action_items` | — |
| **B-42** | E | "This week at camp" block (Cohort A) | **B-31**, B-38 |
| **B-43** | E | cohort-aware lookahead depth | B-38 |
| **B-44** | E | cut/gate school-year surfaces + remove dashboard-push links | B-38 |
| **B-45** | A | read-first camp-batch block + one-tap `GET /source/<id>/revoke` | B-36, B-37, B-41 |

**Wave 3 — customer-facing + optional fallback:**
| # | Slice | What | Note |
|---|---|---|---|
| **B-46** | C | the May pre-flight email blast | **needs your explicit "send"**; ship after B-31/B-33 |
| **B-47** | A | (optional) broaden `/upload` to 5 formats + `source_id` | only if a portal-link-only camp actually appears |

> 🧒 *Do the free bug-fixes first (Wave 0), then make the email read better (Waves 1–2), then send the customer email last (Wave 3) once everything behind it actually works.*

---

## Decisions needed (consolidated — these are yours)

1. **Confirm the strategic pivot:** ingestion = "lean on the already-scanned email" (primary) + `/upload` as a rare fallback; **reject** inbound email-forward. (This rewrites the brief's "Slice A = upload flow.")
2. **Ship Wave 0 first?** B-31/B-32 (in-progress range survival) is the single highest-value, zero-cost fix and unblocks the camp block. Confirm it leads.
3. **Cohort signal:** how do we resolve A/B/C/D? Recommended: the `/onboard/summer` question (B-38) + in-email for existing users, persisted to `users.summer_cohort`. Several layout slices gate on it.
4. **"Needs you" carry-forward** requires a new `get_open_action_items` DB read (no parser field) — approve, and confirm we don't touch the 13k prompt for it.
5. **Camp-platform exemption list** (the 12 domains in B-33) — approve / add / remove. Hard rule: named platforms only.
6. **The May blast** — approve sending to all active users, with the forward-to-self CTA (no dashboard link), *after* B-31/B-33 are live.
7. **Cohort D** — scope **out** this phase (hotel confirmations are suppressed by design; the fix is a scanner change), or fold in a travel-confirmation exemption?
8. **`/upload` fallback (B-47)** — build the 5-format broadening now, or defer until a portal-link-only camp actually appears?
9. **CLAUDE.md correction** — the promotions-allowlist claim is wrong on this branch; want it corrected, and do you want Tier 6/6.5 promo-suppression actually *on* for the broader base this summer, or is leaning on Gmail's Promotions tab + the AI classifier fine?

---

*Verified against `feature/summer-readiness` @ `ffe71e9`: the Gap 0 filter bug, the Tier 2.1 marketing gate + `.org/.edu`-only exemption, the 14-email promotions allowlist, the layout caps (`coming_up[:10]`, `COMING_UP_CAP=8`), and the paused notable-announcements block all confirmed by direct read. Mocks use invented names; no customer data appears in this doc.*
