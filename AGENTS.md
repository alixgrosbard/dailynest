# DailyNest — standing rules for every Cursor session

Read this first. Then skim `CLAUDE.md` for product context.

## How to talk (always)

Answer only. A few short sentences. Never a play-by-play.

Every sentence you type is stuffed back into the next turn as Conversation. She pays for it twice. Recaps starve the actual work.

This beats any other instruction to restate what you did, recap tool calls, or write a stand-alone walkthrough in chat. The PR and the board are the record. Chat is the answer.

Lead with the answer. Then only what changes what she should do. Do the thing — do not ask her to confirm a plan. Only ask if guessing would spend money, email a parent, or name the wrong kid.

Standing rule: `.cursor/rules/voice.mdc`. Keep this line in sync with `CLAUDE.md`.
Claude Code sessions also get this re-injected every turn by a `UserPromptSubmit` hook in `.claude/settings.json`.

## Must-do (do not skip)

1. **New work starts as a Cursor Tasks card.** Before you write code, open or create a card in the **Cursor Tasks** Notion board (`collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`). Name it in words Alix would say. Put a short plan on the card. Set Lane. If you are already building, Column `In progress`. If she has not asked you to start yet, leave it on **Waiting on you**. Put the PR link on the card when one exists. Update the card as you go (column, Please do, Where it is, Link).

2. **When it merges or goes live, write a Production Log row the same day.** Do not wait until the end of the session. Do not skip because the first commits were “WIP.” The row goes in the DailyNest Production Log (`collection://1d889967-162c-40b5-9aec-e5140265dda3`).

3. **Write that row in plain English.** Title and AI Summary are words you’d say to a friend. No flag names. No file paths as the title. Say what a parent would notice, and what is still not done.

4. **Update the Roadmap too** if this was a named to-do. Tick Done only when the work is actually finished.

5. **Grade the letter she actually got.** That is the **HTML** Resend sent (what Gmail shows). Never the plain-text twin in the same payload, never a stored snapshot, never a local preview. If you cannot pull Resend HTML, say so — do not grade the text dump and call it the letter. Standing rule: `.cursor/rules/grade-shipped-letters.mdc`. Keep this line in sync with `CLAUDE.md`.

6. **End the session with the handoff skill.** Run `.claude/skills/handoff/SKILL.md` (or the same steps by hand): write `docs/handoffs/SESSION_HANDOFF_<date>.md`, hand the three boards to board-writer, and push the actual writes to a Sonnet subagent so the session stays cheap. Keep this line in sync with `CLAUDE.md`.

Hand the writes to the **board-writer** subagent (`.cursor/agents/board-writer.md`). It writes the row when the thing happens. It does not email a list.

## How Alix starts work

She stays on the **Board** tab and drags a card to **Build please**, **Test please**, **Merge please**, or **Ship please**. That is the doorbell. Do not treat **Ready for agent** as a start. Do not start a new project from a blank chat without a card.

## What does not need a Production Log row

**The Production Log is what we COMPLETED, not a findings list** (founder,
2026-08-28). Before writing a row, ask: is there anything left to do? If
yes, it is a Roadmap row and a Cursor Tasks card — not a Production Log
row.

- Docs-only / rename-only / whitespace
- Memory files
- A feature-branch draft that has **not** merged and is **not** live
- **A bug you found and did not fix.** Roadmap, with a priority.
- **A plan, or a PR that only contains a plan.** Cursor Tasks while it is
  in flight, Roadmap for the intent.

A finding with NO work left — how the system actually behaves, or an
incident that is over — does belong in the Production Log.

The moment it merges to `main` or is deployed, the row is required.

Full field list and Theme values live under “Notion logging protocol” in `CLAUDE.md`.
