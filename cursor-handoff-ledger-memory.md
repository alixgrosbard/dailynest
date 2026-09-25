You're taking over the Ledger Memory project, both halves, from Claude. Claude took it from Codex on 09.24.26 and has now handed it to you.

Read all of this first:
- Card 1: https://app.notion.com/p/Fix-Ledger-source-intake-so-the-writer-can-run-3d64f2f99ec5819ebabdd0d2d758c3cb ("Fix Ledger source intake so the writer can run")
- Card 2: https://app.notion.com/p/Half-2-make-DailyNest-actually-keep-track,-not-just-summarize-3c94f2f99ec5812798e8d0da3a68c988 ("Half 2: make DailyNest actually keep track, not just summarize")
- Roadmap page: https://app.notion.com/p/3d34f2f99ec5818e8fa8d5ef664316d7 ("Help DailyNest remember earlier emails")
- PR #412 (open draft; keep working on this branch, `codex/current-engine-memory-adapter`, and don't start a new PR): https://github.com/alixgrosbard/dailynest/pull/412
- Handoff notes in the repo: `docs/handoffs/CURRENT_ENGINE_MEMORY_STORAGE.md`. Read the "Claude takeover, 2026-09-24" section first.
- Shared rules you must follow: https://app.notion.com/p/How-every-bot-updates-Notion-3e44f2f99ec5811f9785ce76efee30f3
- Bot Work row for this job (update this row, don't make a new one): https://app.notion.com/p/3e54f2f99ec581719424cd0836ce4e0f

Where it stands (09.24.26):
- PR head `3d2aabe9` includes current main. CI on it: Ruff passes. pytest shows 17,377 passed and 10 failed, and all 10 also fail on unchanged main. None of the failures belong to this PR.
- Done by Claude: fixed the two stale tests that were this PR's only CI failures. Long-email intake now shares the fixed text budget by need. Short emails keep all their text and pass unused room to long school notices. The total never grows, and no email gets less than before. Also added an offline grader (`memory_rubric_score.py`) that scores a saved comparison run and names where each missed fact got lost.
- Last real grade: baseline D, memory C-. The gate is B+.
- **Alix has already approved ONE paid, no-send Grok comparison on this head.** Claude couldn't run it. That session had no xAI key, no private five-email test kit, and no private grading rubric.

Your job, in order:
1. Find the private test kit Codex used, all kept outside git. That's the five frozen first-party emails (corrected fixture hash `14c9c34c776d82cf5f0c1f04fc5d923a011171fc38dd3a47e66b05cf1b66856f`), the protected runner packet ("final4b"), and the expected-facts rubric. If you can't find them, stop and ask Alix before building new ones. A rebuilt kit gives a new baseline, not a match to the old C-.
2. Rebuild and re-hash the runner packet for the exact PR head.
3. Run the ONE approved no-send comparison. It sends no email, writes no customer data and changes no flag. Record wire attempts, tokens and cost exactly.
4. Turn the rubric into the grader's JSON format (shape is in the grader's docstring) and score both arms. Before trusting its letter grade, check its scale against runs a person already graded (earlier D / C-). Then have someone who didn't build it grade the output independently.
5. If it's below B+, fix the cause the grader points to, re-run CI on the exact head, and ask Alix before any further paid run.

Opus's test-improvement ideas (Claude built #1, #2 and #4):
1. An automatic scorer.
2. A stage-by-stage trace of where each fact got lost.
3. Replay recorded responses so you can iterate for free.
4. Keep "the test broke" separate from "the product got it wrong."
5. Output budget counts reserved tokens, not used ones. Check this, but note the Sep 23 run reported more used than reserved.
6. Harder day-2 cases (a date change, a cancellation, a repeat reminder) plus a second test family.
7. Run 3-5 times before calling B+.
8. A memory-only mode that reuses a recorded baseline.

Standing project rules:
- Keep going until quality improves. The gate is B+.
- The Ledger feature stays off and Alix-only until it passes.
- Order: repair source intake, check CI on the exact head, run one protected no-send comparison, get an independent grade.

Notion and PR upkeep (non-negotiable):
- First thing: set "Who's on it" to Cursor on BOTH cards.
- Keep both cards' Status, Column, "Where it is" and "Who's on it" current as the work moves. Add a dated note at the top of each card whenever something real changes. Move cards yourself. Never leave them stale.
- Keep the Roadmap page's AI Summary and Commit fields current.
- Bot Work: update the existing row above. Set Bot and Started by to Cursor (add the option if it's missing).
- Keep PR #412 current: update the PR body's status section on every push, and post a short PR comment for each CI result or comparison result.
- Production Log: one row per merged change. Mark it Merged when it merges, and Live only after you've confirmed it working in production. Merged is not live.
- Never write secrets, API keys or customer data in Notion or on the PR. Never paste a key into chat.

Guardrails: no merges without Alix's explicit approval. No deploys, no production writes, no sending anything. Comparisons are no-send only, and only the one already approved until Alix says yes again. Talk to Alix in plain, short words, and give times in ET.
