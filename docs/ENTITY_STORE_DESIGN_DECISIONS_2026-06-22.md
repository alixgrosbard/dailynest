# Entity-store — design decisions (founder, 2026-06-22)

The persistent resolve layer (step 2 of `DIGEST_QUALITY_ROOT_CAUSE_AND_SOLUTION_2026-06-21.md`) is **endorsed**. Build everything below against these locked decisions.

**Guiding principle (endorsed):** the conservative merge bias is correct. A persisted wrong-merge is **unrecoverable**; an under-merge is just status quo (two rows). When in doubt, do NOT merge.

## The 5 decisions

1. **Block keys / date-drift.** Keep **same-day blocking**. Do NOT widen to cross-day (Week 1 / Week 8 would weld together). Handle reschedules via an explicit **"moved to X" re-link signal**, not a looser block.

2. **Stricter-than-legacy merge bias.** Keep it. Expect the shadow to show **more rows than live** in some camp cases — that is the safe direction. Only loosen where the shadow shows a **genuine same-event split**.

3. **Attribution + date-provenance = entity properties (this is step 3).** The entity carries a **confidence-scored kid-set** and a **date-with-provenance**, both **updated as each new email links in**. Resolve once, attribute once, persist — not re-derived per render. This is the judgment pass.

4. **Backfill vs forward-only.** **Forward-only first.** Backfill only **after the resolver is proven**, and **dry-run first** — a bad merge in a bulk backfill is permanent.

5. **Per-kid rollup.** The entity stores a **set of (kid, confidence)**. Render = **one pill per confident kid, blank when none** (no "Family", no guessed kid). This is the founder's attribution rule exactly.

## Sequence (HOLD points)

1. **Shadow validates** on the founder's real inbox (dry-run comparison first; then forward-only shadow). The gate.
2. **Design review** of the shadow results. ← **HOLD here.**
3. **Step 3 — judgment pass as entity properties** (decision #3 + #5: confidence-scored kid-set + date-with-provenance). Only after the design review lands.
4. **Thin the renderer** to a faithful projection of the resolved/judged entity (delete the now-redundant render-time folds/guards).

Do not start step 3 until the design review lands.
