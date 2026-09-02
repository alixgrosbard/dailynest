---
name: handoff
description: End-of-session wrap-up for DailyNest. Writes the session handoff doc, updates Alix's three Notion boards, and reports back in her one-line voice. Use when the user says "wrap up", "end of session", "handoff", "log this", "update the boards", or invokes /handoff.
---

# Handoff

Run this before ending a DailyNest session that touched code or shipped anything.

## 1. Push the work to a Sonnet subagent

Delegate file edits, doc writes, and board writes to a subagent (Agent tool, `model: sonnet`). Keep the main thread for decisions and Alix's one-line report, not the work itself — that's what keeps her session cheap. Do this on every task, not just at handoff time.

## 2. Write the handoff doc

File: `docs/handoffs/SESSION_HANDOFF_<YYYY-MM-DD>.md`, or `SESSION_HANDOFF_<YYYY-MM-DD>_<SHORT_TOPIC>.md` if the day already has one or the topic is worth naming (e.g. `_LETTER_LEDGER_W3`). This is the file `CLAUDE.md` points people to as "the real end-of-session record" — match the shape of the existing files in `docs/handoffs/`: what shipped, what's still open, files/commits touched, what Alix needs to know next. Plain English, not a code diff.

## 3. Update the three Notion boards

Spawn a subagent and tell it to read `.cursor/agents/board-writer.md` and follow it exactly — that file is the single source of truth for Cursor Tasks, Production Log, and Roadmap (data source IDs, required fields, when each board gets a row). Don't re-derive the logic here; just point the subagent at that file.

## 4. Report to Alix

One line, ELI5, per `.cursor/rules/voice.mdc`: what shipped and whether it's live on dailynest.io yet (check `/health` SHA). No play-by-play, no file paths, no flag names, no tool recap.
