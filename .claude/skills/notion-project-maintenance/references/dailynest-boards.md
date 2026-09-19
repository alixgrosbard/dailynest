# DailyNest board map: Notion links, IDs and field mappings

This is the DailyNest reference for the `notion-project-maintenance` skill (`../SKILL.md`). The Verbatim repository carries the same skill with its own `references/verbatim-boards.md`.

Project: **DailyNest** (this repository, `alixgrosbard/dailynest`). Do not use these IDs for Verbatim.
Verified against the live schemas on 2026-09-19. Fetch the data source before writing if anything looks off; never invent option values.

## Pages to read first

- Shared rules: **How agents work in this workspace** https://app.notion.com/p/3bc4f2f99ec581249e3bc3f16d2f9597
- Main project page: **DailyNest** https://app.notion.com/p/34a4f2f99ec5818a8cffec7e8e8fc44b (brief current summary at the top, updated in place; history under "Earlier work updates from the main page")
- One-page live overview: **What's happening now — start here** https://app.notion.com/p/3d64f2f99ec581a1b799c52836d7e65d
- Project pages live under the DailyNest page in "Project pages and reference material". Each Cursor Tasks card links its project page.

## Boards (three; never add a fourth)

### Cursor Tasks: the work record (holds work from every tool, not just Cursor)
- Database `3bd4f2f9-9ec5-80d9-aa98-e9b886d68761`, data source `collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`
- Title `Name` (plain English sentence)
- `Column`: `Waiting on you` / `Build` / `Test` / `Review` / `Merge` / `Ship` / `In progress` / `Done` / `Parked` (Alix drags cards between these)
- `Status` (status type): `Not started` / `In progress` / `Done`
- `Where it is`: `Not merged — not tested` / `Not merged — tested` / `Merged — waiting to ship` / `On the site` / `On hold` / `Practice / how-to`
- `Who's on it`: `Cursor` / `Codex` / `Claude — main account` / `Claude — second account` / `Alix herself` / `Nobody right now`. Claim on start; set to `Nobody right now` with the exact next step when stopping unfinished. Never take a card another tool holds without Alix's say-so.
- `Lane`: `Digest 2.0` / `CRM` / `Cleanup` / `Site` / `How to use`
- `Link`: PR URL

### Production Log: one row per change merged to main
- Database `48bcff01-715c-4a9e-a511-b1b083b98561`, data source `collection://1d889967-162c-40b5-9aec-e5140265dda3`
- Title `What`: the change and its practical purpose, in everyday words
- `date:Date:start` = merge date `YYYY-MM-DD`, `date:Date:is_datetime` = 0
- `Type`: `Fix shipped` (fixes and features) / `Discovery` (closed finding, nothing left to do) / `Data cleanup` / `Revert` / `Diagnosis`
- `Status` (merged vs live, keep them apart):
  - `Shipped` = merged to main, not confirmed live. `AI Summary` starts "Merged, not live."
  - `Verifying` = deployed to dailynest.io, checks still running
  - `Verified` = live and checked
  - `Reverted` / `Insight` (closed diagnosis)
- `Commit`: merge SHA(s), joined with ` + `
- `Theme` (multi-select): `Discovery mechanism` / `Classification` / `Routing` / `Data model` / `Scheduler` / `Onboarding` / `Admin tools` / `Methodology` / `Dedup`
- `AI Summary`: one or two plain sentences; what a parent would notice; what is still not done
- `Needs verification`: `__YES__` / `__NO__`
- `Recurrence check` (optional): read-only SQL that returns 0 when healthy

### Roadmap: the project list, one row per project
- Database `4a884b33-897a-4a45-8532-1654d2658198`, data source `collection://b9c83210-b7a4-4ecb-972e-e8d127fd81ec` (the DailyNest page embeds it as https://app.notion.com/p/3554f2f99ec58064bf5cd602338f4bf6)
- Title `Task`: short recognisable project name (a sentence naming the outcome is fine)
- `What this means`: the practical benefit in plain words (this is the description field)
- `Status`: `Backlog` / `This Week` / `In progress` / `Building` / `Testing in Cowork` / `Shipped` / `Killed`
- `Priority`: `Urgent` / `P0` / `P1` / `P2` (Alix's call; do not change while editing wording)
- `Done`: `__YES__` only when the whole project is finished (her active view filters on this)
- `Source page`: URL of the project page; `Notes`: blocker or next step
- Other: `Phase`, `Effort`, `Type`, `date:Date Started:start`, `date:Date Shipped:start`

## What "live" means here
Merges to main do not deploy. Deploys are batched and started by Alix. Live means `curl https://dailynest.io/health` returns a commit that matches the merged SHA. Never deploy inside a send window (11:00–12:00 or 23:00–00:00 UTC). Full rules: `CLAUDE.md` → "How deploys work" and "Notion logging protocol".
