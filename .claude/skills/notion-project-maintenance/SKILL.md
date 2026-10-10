---
name: notion-project-maintenance
description: Keep DailyNest and Verbatim Notion records current after meaningful work. Use automatically whenever coding, review, product decisions, investigations, planning, merges, deploys, or handoffs produce a real project update. Do not wait for a slash command. Do not use for unrelated projects, or for a simple question with no new finding.
---

# Keep DailyNest and Verbatim Notion current

This is the detailed procedure. The standing project rule requires you to follow it when an update is warranted. Alix should not have to invoke this skill.

This skill does not apply to Charlie Health, WonderLine, or other projects.

## Identify the project

Use the repository and the named product. Do not guess.

| If you are in | Project |
| --- | --- |
| `alixgrosbard/verbatim` or work about tryverbatim.com | Verbatim |
| `alixgrosbard/dailynest` or work about dailynest.io | DailyNest |

Load that project's board map from `references/` in this skill folder. Fetch live schemas before writing. Do not reuse the other project's database IDs.

## Session start

1. Confirm Notion read and write access with a real fetch of the shared instructions page. If that fails, say so immediately.
2. Read the current shared instructions for this project. Use the live page, not a remembered copy.
3. Locate the existing task, source page, or project record for this work. Search first.
4. Respect existing ownership. Do not take a card another tool holds without Alix's say-so.
5. Do not reread the entire workspace.

## When to update

Update when there is a meaningful change:

- A decision that changes the plan
- A confirmed finding
- A blocker
- A completed implementation or review
- A merge to main
- A deployment
- A verification result
- A handoff to another session

Do not create an update for every tool call, test run, or minor retry. A simple question or read-only check with no new finding should not create a record.

## How to write

Write for a busy founder who does not understand engineering shorthand. Use everyday words and short explanations. Say what changed, why it matters, and what remains. Do not use jargon, vague labels, or em dashes. Do not invent facts, dates, sources, or completion claims. Preserve links, historical evidence, and other people's work. Never put credentials, tokens, passwords, recovery codes, or private customer information in Notion.

### Production Log

- Add an entry the day a change merges to main, with Status `Merged`. When the change is live for customers, its Status becomes `Live` (on DailyNest the board sweep flips this automatically once the deployed commit carries the change).
- Update the same entry when deployment or verification progresses. Do not create a second row for the same change.
- The title describes the actual change and its practical purpose.
- Do not lead with a PR number, commit ID, internal component name, or release stage.
- Put technical identifiers, test evidence, and release details inside the record.
- Never imply that a merged change is already available to customers.
- Keep merge status and live-release status as separate, clearly labeled facts.

Bad title: `PR 458 merged, pending deployment: retained upload sources`

Good title: `Open the original uploaded calendar from its briefing item`

The good title explains the change. A separate status or clearly labeled line says whether it is merged, live, or awaiting verification.

### Roadmap

- Use a short project name Alix can recognize.
- Explain the practical benefit in the existing description field. For DailyNest that field is **What this means**. For Verbatim that field is **Notes**.
- Keep implementation details and running work diaries inside the record or the linked project page.
- Do not create a separate Roadmap row for every small coding task.
- Do not silently change priorities, scope, ownership, or completion status while improving wording.

### Main project page

- Keep the current overview brief and easy to scan.
- Update the existing summary in place.
- Do not append another long technical progress report at the bottom.
- Preserve earlier updates under clearly labeled history.
- Keep detailed evidence on the existing task or project page.

## Projects right now (DailyNest)

**Projects right now: Alix's one list of active projects (founder 2026-10-10).** It is the Roadmap's `Now` field, shown as a filtered view at the top of the "What's happening now" page (https://app.notion.com/p/3d64f2f99ec581a1b799c52836d7e65d). Only projects she is actually working on carry a `Now` value; everything else on the Roadmap stays off the list. Each project has ONE main page, its Roadmap `Source page`, which holds the running history and every PR number so any app can pick it up; every Cursor Tasks card points at its project through the card's `Project` field. **When you start, change, or finish a project, update its Roadmap row in the same bundled edit:** `Now` (`In progress` / `Merged` / `Live` / `On hold` / `Needs Alix`), `Short name` (1 to 3 words), `What it is` (one plain sentence), `Who's on it`, `PRs`, `Next step`, and `Live since` = today when it goes `Live`. Add a dated line with the PRs to the Source page. A new project with no row gets one (with a Source page). Never clear `On hold`; clear `Now` only when Alix says the project is off her list (a `Live` project drops off the view by itself after a week). **Until Alix says otherwise, also keep the hand-written table under it on that page current.** The nightly board tidy backs this up: it puts back any project an AI is working on, moves `Now` to `Merged` / `Live` from the cards, and emails Alix a card that belongs to no project. **Bundle Notion writes:** one edit per record per change, never a string of small edits (each one is a click for Alix).

## Which record to touch

Update only the records that belong to this change.

- **Task / work card / source page:** the running story, next action, evidence, and handoff.
- **Production Log:** a change merging (Status `Merged`), a change going live (Status `Live`), a revert, or a closed discovery. Nothing for a draft that has not merged.
- **Roadmap:** only when the underlying project itself changes state.
- **Main project page:** only the short current summary.

Search before creating. If two pages disagree, verify against code or the live system, correct Notion, and mark the stale page superseded. Do not create a third version.

Discover the live schema before writing any database row. Property names, status options, and relations differ by project and can change.

## After saving (required)

A successful write response is not proof of a correct update.

1. Fetch the exact record again.
2. Confirm the intended changes saved.
3. Read the title and visible summary as Alix would see them. They must explain the work without requiring engineering knowledge.
4. Confirm links, ownership, and status are correct.
5. Confirm unrelated content was preserved.
6. Return the direct link.

If the readback is wrong, fix it and fetch again.

## If Notion access fails

- Continue useful work that does not depend on Notion.
- Say plainly that Notion was not updated.
- Preserve the exact pending handoff for later recording.
- Never claim the project records are current when they are not.

Handoff block to leave when Notion could not be written:

```text
NOTION HANDOFF — NOT YET RECORDED
Project:
Record to update (existing URL if known):
What changed, in ordinary language:
Why it matters:
What remains / next action:
Merged to main? (yes/no, and never treat yes as live)
Live for customers? (yes/no/unverified)
Verified how:
Links, PR, commit (inside the record, not in the title):
Do not put secrets here.
```

## Before finishing

- Leave one clear current status.
- Record the next action or blocker, if any.
- Separate what is built, merged, live, and actually verified.
- Ensure another agent can continue without reconstructing the chat.
- If nothing changed that belongs in Notion, do not manufacture an update.
