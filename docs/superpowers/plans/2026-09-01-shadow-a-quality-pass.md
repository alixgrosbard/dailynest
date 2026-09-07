# Shadow A quality pass

**Goal:** Make the next private shadow for Nora, Felicia, and Becky earn an A
without adding customer-specific rules, another reader, or a downstream
deletion pass.

**Boundary:** Code and local tests only. Do not merge, deploy, restart, change
production configuration, build or release a production snapshot, or send
mail.

## Acceptance contract

1. Nora: an explicit primary email and every explicit event on a trusted
   published school calendar reach the permanent ledger once, including first
   day, Field Day, MEA, and picture retake.
2. Felicia: a completed source read with no due facts produces an explicit
   neutral empty explanation; a source failure cannot create or park a blank
   letter.
3. Becky: repeated delivery attempts release each recipient once, and repeated
   source statements update or corroborate one stable fact rather than minting
   a second customer-visible row when source identity proves sameness.
4. All three: actual rendered bytes conserve every due ledger id, stay in one
   chronological list, retain original source links, and exclude machine-made
   summary mail.

## Architecture work

1. Preserve explicit event records from structured HTML calendars as source
   facts. Parse stated date, title, occurrence id, and link without editorially
   filtering the page to closure categories.
2. Store a structured HTML calendar as an active source only when the page
   itself exposes deterministic event records. Keep prose and PDF extraction
   in the existing preview-only boundary.
3. Keep the writer as the sole interpreter of primary mail. Add source identity
   to evidence so the writer can corroborate an existing fact by id and a
   deterministic validator can refuse only a provable duplicate assertion.
4. Re-run the focused source, ledger, renderer, advance-build, release, and
   blank-letter tests, then the repository-required suite before claiming the
   PR ready for a new private shadow.

