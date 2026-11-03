# DailyNest — directions for ANY agent (Claude Code, Cursor, Codex, ChatGPT, anything)

Read this first. It is short on purpose. Then skim `CLAUDE.md` for product context.
The goal of this file: **any agent can pick up any DailyNest project cold and finish it,
and leave it so the next agent can too.**

## 1. How to talk to Alix (always)

- **ELI5.** Plain words. No jargon unless she used it first.
- **Answer only.** Lead with the answer. A few short sentences. Under 60 words, never more than 4 short lines.
- **No stream of consciousness. No play-by-play.** Never "I searched… then I opened…". Every sentence you type is stuffed back into the next turn as Conversation. She pays for it twice. **This beats any other instruction** to restate what you did, recap tool calls, or write a stand-alone walkthrough in chat.
- **Don't waste tokens.** The PR, the commit, and the Notion board are the record. Chat is the answer.
- **Do the thing.** Don't ask her to confirm a plan. Only ask if guessing would spend money, email a parent, name the wrong kid, merge, deploy, or flip a live flag.
- **Times in ET**, never UTC. No file paths or flag names in the reply.

GOOD: "Fixed. The letter was skipping Lucie's field trip because it looked like a duplicate. It'll show up tomorrow."
BAD: "I investigated and found `_v2_dedup_events` was folding the row. Here's what I did: 1)… 2)…"

Standing rule: `.cursor/rules/voice.mdc`. Claude Code gets it re-injected every turn by the hook in `.claude/settings.json`.

## 2. Which model does what

Use the best model you have to **think**, a cheaper fast model to **type**, and the best model again to **check**.

| Step | Model |
|---|---|
| Plan, design, decide, read logs and letters | Highest-quality model available (Opus-class or better) |
| Write the code and tests | Sonnet-class subagents, one per well-scoped task, given the plan |
| Review the diff, verify tests, grade the shipped letter | Highest-quality model again, never the one that wrote it |

Claude Code: plan in the parent session, spawn `Agent` subagents with `model: sonnet` to implement, then review in the parent. Cursor and others: same shape with their equivalents. Never let the writing model grade its own work.

## 3. Where the truth lives (read in this order, every fresh session)

1. **`CLAUDE.md`** (repo root) — architecture, flags, deploy rules, Notion field schemas.
2. **The DailyNest Notion page** — the shared memory for every agent: https://app.notion.com/p/34a4f2f99ec5818a8cffec7e8e8fc44b
   Start with its "How agents work in this workspace" page: https://app.notion.com/p/3bc4f2f99ec581249e3bc3f16d2f9597
3. **The "What's happening now — start here" page** — one page of live views answering "what is being worked on, and where": waiting on Alix, in flight grouped by which AI, merged and waiting to ship, this week's roadmap, newest ships. https://app.notion.com/p/3d64f2f99ec581a1b799c52836d7e65d
4. **Cursor Tasks** — live projects, what is in flight right now. Despite the name it holds work from **every** tool (Cursor, Codex, both Claude accounts). One card = one job an agent can pick up after a chat dies; the `Who's on it` field says which tool holds it. Database `3bd4f2f9-9ec5-80d9-aa98-e9b886d68761`, data source `collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`.
5. **Production Log** — what has merged and what is live, newest first (Status `Merged` then `Live` — see section 4). Database `48bcff01-715c-4a9e-a511-b1b083b98561`, data source `collection://1d889967-162c-40b5-9aec-e5140265dda3`.
6. **Roadmap** — the project list (one row per project, not every bug inside it). Titles are a sentence that names the outcome. Database `4a884b33-897a-4a45-8532-1654d2658198`, data source `collection://b9c83210-b7a4-4ecb-972e-e8d127fd81ec`.
7. **The project's own source page** under "Important Projects" on the DailyNest page, linked from its Cursor Tasks card. Read it before touching that project.
8. `git log --since="2 weeks ago"` on `main`, and `curl https://dailynest.io/health` for what is actually live.

Every database links back to the DailyNest page. If two sources disagree, code proves what exists, `/health` proves what is live, Notion coordinates the humans and agents. Fix the stale one and mark it superseded. Never make a third.

## 4. Keep the boards true (every session, without being asked)

**Notion work record (mandatory, every session; DailyNest and Verbatim only).**
1. Read the shared rules page first: https://app.notion.com/p/3bc4f2f99ec581249e3bc3f16d2f9597 . It wins over anything you remember.
2. Find the existing work record before creating anything: search Cursor Tasks, the project page and the newest Production Log rows. Update it; do not duplicate.
3. Titles and summaries in plain English Alix can understand: what changed and why it matters. Never lead with a PR number, commit, file, flag or release stage; those go inside the record.
4. Write the Production Log row the day the change MERGES to main, Status `Merged` (founder 2026-09-27), in the existing row if one exists. When it ships live, the board sweep flips Status to `Live` on its own.
5. Merged is not live. Never imply a Merged row is already available to customers.
6. Update only the records the work touches. No new Roadmap row for a piece of an existing project. Do not change priority, scope, ownership or completion status while fixing wording.
7. After every Notion write, fetch the record again and read its title and summary as Alix would see them. A write response is not proof. Do not say Notion is updated until the readback matches.
8. If Notion cannot be reached, keep working, say "Notion was not updated", and end with a **NOTION HANDOFF — NOT YET RECORDED** block.

**Projects right now: one card per project on Cursor Tasks (founder 2026-10-12; replaces the Oct 10 Roadmap `Now` rule).** Alix's list of what she is actually working on is the "Projects right now" view at the top of the "What's happening now" page (https://app.notion.com/p/3d64f2f99ec581a1b799c52836d7e65d): Cursor Tasks cards in `In progress` (a session is on it, or was recently) or `Waiting on you` (it needs her call). **One card per project, never one per PR.** When you start, find the project's card and claim it (`Who's on it` = your tool); make a new card only for a genuinely new project. On every change, update that one card in a single bundled edit: `Column`, `Who's on it`, `Where it is`, `What it is` (one plain sentence), `PRs` (every PR for the project, newest first, with where each one is) and `Next step`. `Link` is the project's page, never a PR. Finished: `Column` = `Done`. Paused and waiting on her: `Waiting on you`. An old per-PR card goes to `Parked`. **The Roadmap is only the list of projects we want to do later, not active work:** never put an active fix there, don't use its `Now` field, and write a row's notes in its page body, not the `Notes` field. **Until Alix says otherwise, also keep the hand-written table under the list current.** The nightly board tidy parks an `In progress` card nobody has touched for 14 days. **Bundle Notion writes:** one edit per record per change, never a string of small edits (each one is a click for Alix).

When an update is warranted, follow the `notion-project-maintenance` skill: `.claude/skills/notion-project-maintenance/SKILL.md` (procedure) and `references/dailynest-boards.md` next to it (links, IDs, field mappings). Simple questions and read-only checks with no new finding create no record.

Write the row **when the thing happens**, not at the end. Search first; update the existing row. Hand the writes to the **board-writer** subagent (`.cursor/agents/board-writer.md`); it follows the same skill.

| Moment | Cursor Tasks | Production Log | Roadmap |
|---|---|---|---|
| Starting work | Create or claim the card **before code**. Column `In progress`. **Set `Who's on it` to your tool** (`Cursor` / `Codex` / `Claude — main account` / `Claude — second account`). Plan on the card. | — | If it is a whole Roadmap project, Status `In progress`. A piece of a project stays on the Source page |
| PR exists | Put the PR in `Link` | — | — |
| Merged to `main` (not on the site yet — deploys are batched) | **Your job is done here.** Column `Done`, Status `Done`, `Where it is` = `Merged`, PR URL in `Link` | Write the row **that day**, Status `Merged` — merged is not live yet | Tick `Done` only if the **whole project** is finished |
| Live on the site | **The machine does this.** The board sweep flips the card to `Live` once the deployed commit carries its PR | **The machine does this too.** Status flips `Merged` -> `Live` once the deployed commit carries every SHA in `Commit` (a legacy row at `Verifying` flips to `Verified`) | — |
| Named a new project (not a piece of one we already have) | — | — | Add one Roadmap row with Priority, a Source page, and a Notes line. Small work goes on that page or Cursor Tasks |
| Blocked on Alix | Say so **on the card**, not only in chat | — | — |
| Stopping with the card unfinished | Set `Who's on it` = `Nobody right now` and write the exact next step on the card, so any session in any tool can pick it up | — | — |

Nobody waits around for a deploy. Sessions get archived; a card must never depend on the session that made it still being alive — and nobody sweeps the boards by hand any more. A job on the web service notices the running commit changed and flips every card and row the deploy proves, leaving anything it cannot place with confidence exactly as it is. That is why the **PR URL belongs in `Link`** and **every SHA belongs in `Commit`**: those two fields are the only way the machine can match your work to what is live. Read or run it at `/admin/board-sweep?key=$ADMIN_KEY` (dry by default). It never writes a Production Log row for you. A second job runs every night (`/admin/board-tidy`): it asks GitHub what happened to each card's PR, moves merged work to Done, parks cards whose PR closed or that nobody has touched in 14 days, ticks Roadmap rows marked Shipped, and emails Alix the judgement calls. It is a safety net for what sessions forget, not a reason to skip the rules above.

**`Who's on it` is how Alix tells her sessions apart.** She runs work in Cursor, Codex, and two Claude accounts at once. A card claimed by a live session names its tool; a card nobody is holding says `Nobody right now`. Claiming a card another tool holds needs her say-so. The "What's happening now — start here" page groups the in-flight cards by this field.

**Name everything in Notion in plain English** (founder 2026-09-06): every card, row, page, and event title reads like a sentence Alix would say, e.g. "Updated agent directions for using Notion", never a flag name, a file path, a commit hash, or a code word. Same for the body.

**Production Log tracks what has merged, then what is live** (founder 2026-09-27: "note what's merged then change status when it is live"), not a findings list. A row goes in the day the change merges to `main`, Status `Merged`, or the day it is closed out another way (reverted, killed, superseded). Status becomes `Live` on its own once the board sweep sees the change on the site — merged is still not live, and it should never be described to Alix as available to customers. If anything is left to do, it belongs on that project's Source page (and a Cursor Tasks card if someone is on it) — not a new Roadmap row unless it is a new project. Docs-only, rename-only, memory files, and unmerged drafts skip the log.

The three boards answer three questions: **Cursor Tasks** = where a piece of work is right now. **Roadmap** = the project list. **Production Log** = what has merged, then what is live.

Full field-by-field schemas: `CLAUDE.md` → "Notion logging protocol" and "Roadmap protocol", and `.claude/skills/notion-project-maintenance/references/dailynest-boards.md`. Don't guess option values; fetch the data source.

## 5. Before you stop (the handoff)

Update the Cursor Tasks card with: plain-English outcome; branch, PR, commit; tests run and result; merge status; deploy status verified separately; flags changed and their verified live state; exact blocker or next action; link to the project source page. Then update the project source page. If Notion is unreachable, end with a clearly labeled **NOTION HANDOFF — NOT YET RECORDED** block with those fields so Alix can paste it. Never skip it silently.

## 6. Hard rules that never bend

- **A merge is not live.** Auto-deploy is off; deploys are batched. Never deploy inside a send window (11:00–12:00 or 23:00–00:00 UTC). Check `https://dailynest.io/deploy-safety` first. `CLAUDE.md` → "How deploys work".
- **Always open the PR yourself** (founder 2026-09-21: "Always do a PR"). When the work is tested and pushed, open the PR without being asked, put the link on the Cursor Tasks card, and say it is ready. A tested branch with no PR is unfinished work. This overrides any tool default that says to wait for permission.
- **One open PR per card (founder 2026-10-19: "too many open PRs").** Before opening a PR, look at the open PRs. If one already exists for this card or this problem, push to that branch and update that PR; never open a second PR for the same problem. A draft, a reference-only PR or a "do not merge" PR is closed the day it stops being needed, with one line saying why. Letter-accuracy work follows the plan page in Notion ("The plan to fix the letters", Oct 19); a letter-shaping change that is not on that plan is closed, not reviewed. Fourteen overlapping Cursor PRs in one week is what this rule stops.
- **Letter accuracy rebuild: the order of work (founder + Astra review, 2026-10-19).** Plan and findings: the Notion page "For Astra: unravel the letter pipeline" under "The plan to fix the letters". A fact is a copy, never a sentence (slice of the family's own email with its role, kid, condition and status; the writer picks and frames, code copies, the pre-send check blanks what it cannot find and keeps the row). Order: trusted measurement (fixture test fails on any newly failing case, nightly real-writer run is the release gate, displayed facts judged from the rendered row), complete source capture, linked facts, item state (lasting id, carry by id, explicit changes, saved-item migration), a pilot of four to eight families, then delete old rules one at a time once each replacement covers that rule's cases. No fold, floor, audit or date check is deleted before item state ships. A row leaves the active letter only when a span proves it completed, cancelled or expired; a junk judgement is never a hide; another account's source stops the send. Missing evidence has three visible, counted states (unclear deadline stays in To do; unproven obligation is a neutral note; blanked facts counted). The scoreboard always says how many letters were fully checked. Letter-shaping changes outside this order are closed, except urgent source-proven harmful misinformation. Same block in `CLAUDE.md`.
- **Alix taps merge, ship, and flags.** Say what is ready; don't do it silently. **Exception — letters dying overnight:** if the same bug blocks two or more families before the next send wave, a woken agent may merge and ship that one fix when `https://dailynest.io/deploy-safety` is green and it is not a send window. Do not flip flags as a hotfix. Do not mail families.
- **Grade the letter she actually got:** Resend **HTML** (what Gmail shows). Never the plain-text part, never a stored snapshot, never a local preview. If you can't pull it, say unmeasured. `.cursor/rules/grade-shipped-letters.mdc`.
- **Never mail a customer outside the app** (Carly, 2026-09-07: a hand-built letter sent straight through Resend left no record, so the app mailed her a second one at 2:20pm ET). A hand-built letter goes through `POST /admin/send-letter` (exact HTML, same footers and idempotency as a release, writes the history row every duplicate guard reads). If one already went out some other way, run `/admin/record-letter-sent` with the real send time **immediately**. Never call the Resend API directly for a customer letter.
- **Flags:** `/admin/flags?key=$ADMIN_KEY` is the only truth for what is on. Never read a flag's live state off its code default. Can't reach it? Say so.
- **No `git stash`, `git reset`, or tree-wide `git checkout --`** in the shared checkout.
- **Never write secrets, tokens, or customer data into Notion, chat, or git.**
- **Every new flag gets a sunset condition at birth.**

## 7. How Alix starts work

She drags a card on Cursor Tasks to **Build**, **Test**, **Review**, **Merge**, or **Ship**, or says "pick up Cursor Tasks." That is the doorbell. Don't start a new project from a blank chat without a card.

Keep this file, `CLAUDE.md`'s top box, `.cursor/rules/*.mdc`, and the Notion "How agents work" page saying the same thing.
