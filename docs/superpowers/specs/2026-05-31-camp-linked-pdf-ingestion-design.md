# Camp linked-PDF ingestion + per-batch reveal — Design

*2026-05-31 · branch `feature/summer-readiness` · supersedes the "attachments-only" assumption in `docs/SUMMER_READINESS.md` §(c)*

## Problem

Camp schedules — the single highest-value summer content — usually arrive as a **linked PDF, not an attachment.** Validated 2026-05-31 on a real email, "2025 Ramapo Parent Guide" (`office@ramapocamp.com`, sent via Constant Contact):

- The scanner **keeps** the email (Tier 4 keyword "day camp"; sender domain not marketing-flagged). No scanner change needed.
- The email body is a teaser — *"…from what to pack to theme days and more. View Guide Here"* — with **no attachments**. Every date is behind one link → a Constant Contact redirect → a 4.3 MB PDF.
- DailyNest **does not follow links**, so it never sees the guide → extracts ~0 events.
- But the guide is **clean text**: our existing `calendar_pdf_parser.extract_pdf_text()` pulled 14,651 chars (under the 30k cap), including the full session, 8 theme days, 3 special events, the July 4 closure, and packing lists.

**Conclusion:** the rest of the pipeline is ready. The one missing capability is **fetching the linked PDF**. After that, the existing parser does the rest (and the shipped B-31/B-32 fixes keep the multi-week session alive all summer).

See `memory/camp_schedule_linked_pdf_gap.md`.

## Goal & non-goals

**Goal:** when DailyNest keeps a camp-related email that has no usable attachment but links to a PDF, fetch that PDF safely, run it through the existing parser, group the resulting events as one source batch, and reveal that batch **once** in the digest with a one-tap "remove all" undo — then let the events surface as normal dated items.

**Ship together:** the fetch and the per-batch reveal ship as one push, sequenced to land **before the first big camp guide arrives** (target: this week). Shipping the fetch alone would miss the first-guide "moment" the reveal exists for.

**Non-goals (YAGNI):**
- No following links to non-PDF documents (no HTML scraping, no `.docx`/`.xlsx` *links* — attachments of those types are already handled by B-27–30).
- No inbound email-forward address (rejected in §c — new infra, re-introduces SMS-style friction).
- No per-event in-email editing (the Edit button is near-dead). Confirmation = batch keep-by-default + one-tap batch undo.
- No new dependencies (uses `pypdf` + stdlib `urllib`).

## The three gates (what we fetch)

Per the approved scope: camp-only, don't-lose-unpredictably-named guides, skip clearly off-topic links, and let "PDF-only" be the final filter.

**Gate 1 — Email gate (is this camp?).** Only proceed if the kept email is camp-related:
- sender registrable root ∈ `_CAMP_PLATFORM_ROOTS` / `ACTIVITY_PLATFORM_DOMAINS` (the B-33 list), **or**
- camp signals in subject/body: "camp", "parent guide", "packing", "theme day(s)", "drop-off"/"pick-up" near "camp". (Optional/future: a camp name from the child's record once summer onboarding captures it — inert until then; not a dependency.)
  - *Ramapo passes via the keyword signal: subject "2025 Ramapo Parent Guide" + "camp" throughout the body. `ramapocamp.com` is not a platform domain, so keywords carry it.*
- Non-camp kept emails: never fetch. (Cohort-D travel etc. out of scope.)

**Gate 2 — Link gate (which links).** From the email's anchors, select candidates to follow:
- **Include** links whose anchor text *or* nearby context is guide-ish *or generic* — "guide", "schedule", "calendar", "packing", "parent", "view", "download", "here", "click", or a bare URL. (Deliberately broad so an unpredictably-named guide link isn't lost.)
- **Exclude** links whose anchor text/context is clearly off-topic: unsubscribe, update/manage profile, privacy/data notice, social icons (facebook/twitter/instagram/x), shop/store/merch, donate, careers, "corporate events", "register for next summer/year", "refer a friend"; and non-web schemes (`tel:`, `mailto:`) and image assets (`.png/.jpg/.gif/.svg`).
- **Cap:** follow at most **3** candidates per email, ranked most-guide-like first.

**Gate 3 — Fetch gate (the real safety net).** For each candidate:
- HTTPS only (refuse non-https; do not upgrade-then-trust).
- **SSRF block:** resolve the host; reject private/loopback/link-local/CGNAT ranges and cloud-metadata IPs (e.g. 169.254.169.254, 127.0.0.0/8, 10/8, 172.16/12, 192.168/16, ::1, fc00::/7). Re-check after the redirect hop.
- Follow at most **one** redirect hop (Constant Contact needs it).
- 10-second timeout; **15 MB** size cap (stop reading past it).
- **Keep only if final `Content-Type` is `application/pdf`** (sniff first bytes `%PDF-` as backup). Anything else (HTML marketing page, image) is discarded.

Net rule: *camp email → follow guide-ish/ambiguous links → keep only real PDFs → parse.* Ramapo passes; a "corporate events" teaser does not (off-topic context and/or not a PDF).

## Architecture

**New module `link_fetcher.py`** — small, pure where possible, fetch injected for testability:
- `select_candidate_links(html, sender, subject, max_links=3) -> list[str]` — pure. Gates 1 + 2.
- `is_safe_url(url, resolver=...) -> bool` — pure given a resolver. Gate 3 SSRF/scheme checks.
- `fetch_pdf(url, *, fetcher) -> bytes | None` — Gate 3 fetch/redirect/size/content-type; `fetcher` is an injected callable so tests pass a fake (no real network in tests).
- `fetch_linked_camp_pdfs(html, sender, subject, *, fetcher) -> list[(url, pdf_bytes)]` — orchestrates the three gates.

**Wiring:** call `fetch_linked_camp_pdfs` in `gmail_client` right beside the attachment extractors (`_get_email_details`, ~`:175-224`), gated behind env flag `CAMP_LINK_FETCH_ENABLED` (read at call time). For each kept PDF, run `calendar_pdf_parser.extract_pdf_text` and **append the text to `body`** with a marker `\n\n--- LINKED PDF (camp guide) ---\n\n`, exactly like the `.ics`/`.docx`/image extractors do. Everything downstream (parser, validators, attribution, dedup) is unchanged. Runs inside the existing async scan, so it never blocks the live digest. **Fail-open:** any fetch/parse error is swallowed (logged) and never drops the email.

**Source-batch tracking (`ingestion_sources`)** — so one guide's N events group + revoke as a unit. New table + nullable `source_id` columns on `pending_events`/`action_items`, following the inline-migration convention; CRUD `create_ingestion_source` / `get_events_by_source` / `revoke_source` (soft-delete via existing `dismissed_at`); `source_id` threaded through `add_pending_event`/`add_action_item`. NULL `source_id` = existing per-email path, byte-identical. Household-aware (carry `household_id`, scope reads by `user_id` as the rest of the schema does today). When a link-fetched guide is parsed, create one `ingestion_source` (label = camp/guide name, `source_type='linked_pdf'`) and tag its events/actions.

**Packing & basics extraction (camp-guide only).** Beyond the normal event/action parse, a camp-guide ingestion runs one small, camp-aware extraction over the same guide text that returns a structured `packing_basics` summary — `{first_day[], daily[], stays_at_camp[], label, clothing[]}`. This is stored on the `ingestion_source` row (e.g. a `summary_json` column) and rendered in the reveal; `first_day` also seeds the dated first-day reminder. **Cost is isolated:** this extra extraction runs once per guide (a rare, seasonal event), *not* on the ~13k-token per-digest prompt — so the per-email parse cost is untouched. If the camp-aware extraction fails, fall open: the dated events still flow through the normal parse; only the basics summary is skipped.

## Per-batch reveal behavior

- **Trigger:** a single source batch produces **≥ 4** dated items (theme days + special events + session). Smaller batches just become regular items (no callout). Threshold configurable.
- **When:** the callout renders **once**, on the next digest after ingestion, at the top of the body (its own `_v2_render_camp_batch_block`). It does **not** recur.
- **Per-batch, not per-household:** each *new* camp guide gets its own one-time callout (so Cohort B's weekly new camps each get a reveal). Tracked via `ingestion_sources`.
- **Net-new on re-sends:** if a camp re-sends a revised guide, dedup against the existing batch (title+date+kid) and the callout reports only genuinely new/changed dates — never re-announce dupes.
- **Undo:** the block ends with a signed-link `→ Not [camp], or not your camp? Remove all N` → `GET /source/<id>/revoke` (reuses the existing signed-link round-trip) → `revoke_source` soft-deletes the whole batch. After the callout, per-item dismiss is the path; the bulk link lives only on the one-time block.
- **After the reveal:** events surface on their real dates as normal items. The in-progress **session range** renders as a compact one-liner (`At camp: Ramapo · week 7 of 8`), never a full daily row — otherwise B-31/B-32 produce a fat row every morning.
- **Precision:** fires **only** on a real ingested batch, never a guess (a top-of-digest block was disabled 2026-05-30 for quality — this must not repeat).
- **Packing & basics (standing logistics).** Camp guides carry a third content type beyond dated events and one-time tasks: *recurring/standing* logistics — first-day bag, what comes home every day, what stays at camp, "label everything," daily clothing/dress code. Today's parser models only events (dated) + actions (deadline'd) + items_to_bring (date_needed), so it would **not** surface these naturally (they're undated standing reference). The guide ingestion therefore also extracts a small structured **packing & basics summary** (`first_day` / `daily` / `stays_at_camp` / `label` / `clothing`) and renders it **once, in the reveal** — reference shown comprehensively one time, never repeated daily.
- **First-day reminder (dated).** The `first_day` items additionally surface as a normal dated reminder on the eve of the camp start date ("First day tomorrow — pack the labeled bag: …"), since that's the one moment the standing list becomes time-sensitive. Everyday/stays/label/clothing are reference only (reveal), not daily repeats.

### Approved mockups

**Reveal (once, morning after fetch):**
```
Subject: We pulled Ramapo's whole summer into your briefing — 11 dates added
✦ JUST ADDED — from Ramapo's 2025 Parent Guide
  Camp runs Wed Jun 25 – Fri Aug 15 · Closed Fri Jul 4
  Theme days (Thursdays): Jun 26 Favorite Team Day · Jul 3 Red, White & Blue Day ·
    Jul 10 Wacky Day · Jul 17 Ramapo Spirit Day · Jul 24 Superhero Day ·
    Jul 31 Camouflage Day · Aug 7 Tie-Dye Day · Aug 14 Ramapo Green Out
  Special events: Jul 9 Water Day · Jul 23 Magic Show · Aug 6 Ramapo Carnival

  Packing & basics
    First day: LABEL everything, pack in a disposable bag — backpack,
      bathing suits, towels, water bottle, pool shoes, sunscreen,
      sweatshirt/pants, extra change of clothes (Nursery–1st grade).
    Comes home every day: backpack, bathing suits, towels, water bottle.
    Stays at camp: pool shoes, sunscreen, sweatshirt/pants, extra clothes.
    Daily: t-shirt + shorts; sneakers required (sandals/crocs only at the
      pool); send in a bathing suit under clothes for first swim (pack a
      2nd suit + underwear). Camp provides a labeled backpack — use it all summer.
  → Not Ramapo, or not your camp? Remove all 11
(normal briefing continues below)
```
**Normal day later (Wed Aug 6):**
```
At camp: Ramapo · week 7 of 8        ← compact one-liner, not a block
TODAY      World Famous Ramapo Carnival — Ramapo Country Day Camp
TOMORROW   Thu Aug 7 — Tie-Dye Day — Ramapo Country Day Camp
```
(All theme/event/date/packing values above are verbatim from the real guide PDF; child attribution and exact ingestion date are illustrative.)

## Error handling

Fail-open everywhere. A fetch timeout, oversize file, non-PDF, SSRF rejection, parse failure, or DB error in batch-tagging must (a) never drop the carrying email, (b) never break the digest, (c) log a single diagnostic line. The reveal block is wrapped in the existing `try/except` render fallback so a render error degrades to the normal digest.

## Testing (TDD, no real network)

Inject a fake `fetcher`; all gates pure or dependency-injected.
- **Email gate:** camp email proceeds; non-camp kept email does not.
- **Link selection:** keeps "here"/"View Guide"/bare-URL/oddly-named; skips unsubscribe/profile/privacy/social/shop/"corporate events"/`tel:`/`mailto:`/image; respects the 3-link cap and ranking.
- **SSRF:** rejects localhost, 127.0.0.1, 10/172.16/192.168, 169.254.169.254, ::1; allows a normal public host; re-checks after redirect.
- **Fetch gate:** one redirect hop followed; >1 hop refused; non-PDF content-type discarded; `%PDF-` sniff backup; size cap and timeout enforced.
- **End-to-end:** the saved Ramapo PDF fixture (`CampEmails/Ramapo_Parent_Guide.pdf`) → fetched text reaches the parser; events carry a `source_id`.
- **Batch DB:** `create/get_by_source/revoke_source`; `source_id` NULL default leaves existing path byte-identical; revoke is idempotent + user-scoped.
- **Reveal:** block fires at ≥4 items, not below; renders once; net-new on re-send; in-progress range renders as the compact line, not a row.
- **Packing & basics:** the camp-aware extraction returns the `{first_day, daily, stays_at_camp, label, clothing}` summary from a guide fixture; it renders once in the reveal; `first_day` also emits a dated eve-of-first-day reminder; everyday/stays/clothing do NOT repeat daily; extraction failure falls open (events still flow).
- Full-suite diff must show zero new failures (Wave-0 discipline).

## Rollback / kill switch

- `CAMP_LINK_FETCH_ENABLED` env flag, read at call time (mirrors `PROMOTIONS_HARD_SUPPRESS_ENABLED`) — off restores byte-identical current behavior, no redeploy.
- `source_id` is additive/nullable; a bad batch is revocable via `revoke_source`.
- The reveal block is a single builder; `return ''` parks it instantly (the repo's pause idiom).
- One commit per slice → clean `git revert`.

## Slice breakdown (continues the B-3x sequence; final numbering set in the plan)

1. **`link_fetcher.py`** (pure gates + injected fetch) + tests. No wiring yet.
2. **Wire into `gmail_client`** behind `CAMP_LINK_FETCH_ENABLED`, fail-open, append PDF text to body. Tests incl. the Ramapo fixture reaching the parser.
3. **`ingestion_sources`** table + `source_id` columns + CRUD + thread through writers + batch-tag link-fetched guides. Tests.
4. **Per-batch reveal block** + signed `GET /source/<id>/revoke` route + compact in-progress "at camp" line + net-new re-send dedup. Tests.

## Open decisions (resolved)

- Scope: camp-only, PDF-only, follow ambiguous-but-not-off-topic links. ✓
- Reveal unit: per source batch (not per household). ✓
- Sequencing: fetch + reveal ship together, before the first guide. ✓
- Threshold: ≥4 dated items triggers the reveal (configurable). ✓ (confirm value)
