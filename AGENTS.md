# DailyNest — standing rules for every Cursor session

Read this first. Then skim `CLAUDE.md` for product context.

## How to talk to Alix (outranks everything below)

**Be succinct. Minimal back and forth. Only write to her with a CONCLUSION, never a play-by-play.** Lead with the answer, in plain words a five-year-old could follow. No narrating your steps, no tool-call recaps, no "I'm going to...". Don't ask a question you can answer yourself — make the sensible call and report the result in a sentence. Times in Eastern. Code and PRs stay precise; the message to her does not. Rule file: `.cursor/rules/voice.mdc`. Same box at the top of `CLAUDE.md`.

## Must-do (do not skip)

1. **New work starts as a Cursor Tasks card.** Before you write code, open or create a card in the **Cursor Tasks** Notion board (`collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`). Name it in words Alix would say. Put a short plan on the card. Set Lane. If you are already building, Column `In progress`. If she has not asked you to start yet, leave it on **Waiting on you**. Put the PR link on the card when one exists. Update the card as you go (column, Please do, Where it is, Link).

2. **When it merges or goes live, write a Production Log row the same day.** Do not wait until the end of the session. Do not skip because the first commits were “WIP.” The row goes in the DailyNest Production Log (`collection://1d889967-162c-40b5-9aec-e5140265dda3`).

3. **Write that row in plain English.** Title and AI Summary are words you’d say to a friend. No flag names. No file paths as the title. Say what a parent would notice, and what is still not done.

4. **Update the Roadmap too** if this was a named to-do. Tick Done only when the work is actually finished.

5. **Grade the letter she actually got.** That is the **HTML** Resend sent (what Gmail shows). Never the plain-text twin in the same payload, never a stored snapshot, never a local preview. If you cannot pull Resend HTML, say so — do not grade the text dump and call it the letter. Standing rule: `.cursor/rules/grade-shipped-letters.mdc`. Keep this line in sync with `CLAUDE.md`.

Hand the writes to the **board-writer** subagent (`.cursor/agents/board-writer.md`). It writes the row when the thing happens. It does not email a list.

## How Alix starts work

She stays on the **Board** tab and drags a card to **Build please**, **Test please**, **Merge please**, or **Ship please**. That is the doorbell. Do not treat **Ready for agent** as a start. Do not start a new project from a blank chat without a card.

## What does not need a Production Log row

- Docs-only / rename-only / whitespace
- Memory files
- A feature-branch draft that has **not** merged and is **not** live

The moment it merges to `main` or is deployed, the row is required.

Full field list and Theme values live under “Notion logging protocol” in `CLAUDE.md`.
