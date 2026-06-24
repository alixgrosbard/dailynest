# Camp-readiness — condensed findings across 4 real digests (2026-06-23)

**Source:** Real digests + format-dumps for Ramapo (founder), Heather, Neha, Allison.
**Bottom line:** The extraction/render machinery WORKS (Neha proves it). The failures are **input** (the real camp not ingested) and **relevance** (marketing leaking in) — not format. Plus one cheap, deterministic win: **always name the program**.

---

## The spectrum (why the same product produces great and terrible digests)

- **Neha = great.** Both real camps ingested + rich (Camp Walden travel/flight/bus/nut-free/med drop-off; Southampton orientation; Magnus forms; "First Day of Camp Jun 29" ×3). The real content dominates; marketing can't compete.
- **Allison = mixed.** Real camps ingested (Green School forms, Hampton Country Day bus dry-run/door-knocker/orientation/theme-day "The Big 2-5-0") — those parts are excellent — **but Art Farm marketing leaks in** alongside.
- **Heather = trash.** Real camp (Spring Lake) NOT ingested (scan-window) → **marketing fills the vacuum** (Theory, Dick's, FreshDirect receipt, MyGym, NYC Elite, Art Farm). The digest is ~80% junk.

**Insight:** missing the real camp doesn't just lose a camp — it *degrades the whole digest*, because with no real content, marketing IS the digest. Ingesting the real camp is the single biggest quality lever.

---

## The findings (condensed)

1. **Biggest lever — is the real camp ingested?** Neha (yes) vs Heather (no) is the whole difference. Front A scan-window fix (`docs/CAMP_SCANWINDOW_GAP_2026-06-23.md`) is top priority.

2. **Art Farm (+ MyGym, NYC Elite, Kidville) marketing leaks fleet-wide.** The *identical* items "Week 1 Start, Theme: Time Machine" / "Week 2: Stars, Stripes & Smiles" / "Week 3: Green Machines" appear in **both Heather's and Allison's** digests — one mass marketing email extracted for everyone. **Root cause:** the Tier 1.5 camp force-include (never-drop-a-camp-email) also force-includes camp-*shaped marketing* — it looks like camp. The safety net that protects real camps protects spam too.

3. **ALWAYS NAME THE PROGRAM (founder rule, 2026-06-23).** Every digest item should lead with its camp/program name. Why, straight from the data:
   - **Irrelevant → at least knowable:** "Week 1 Start, Theme: Time Machine" (which camp??) is unjudgeable; "Art Farm NYC Summer Camp" or "Hampton Country Day: The Big 2-5-0" lets the parent instantly recognize and dismiss.
   - **Multi-program families → disambiguation:** Allison has Green School + Hampton Country Day + Art Farm noise; the name is the only way to tell them apart.
   - This is **deterministic** — it ships independent of the judge and helps immediately. Named items already read well ("Hampton Country Day …", "The Green School …"); the bad ones are the *unnamed* "Week N Start, Theme: X".

4. **Attribution wobbles (kid pill sometimes wrong).** Neha: "Bodie's inhaler form" tagged **Lyla**; Southampton orientation (Lyla's camp) tagged **Bodie**. The text names the right kid; the pill doesn't. Judge-attribution territory.

5. **Privacy / sensitive surfaced.** Medical (diabetes/seizure/inhaler/allergy action plans), financial (a grocery receipt with card digits; a $6,060 tuition auto-debit). The judge's privacy dimension is built for exactly this.

6. **What's genuinely GOOD when ingested:** rich camp logistics (Walden flight/bus/nut-free; Green School waivers + OCFS medical form + Sawyer allergies; HCD bus dry-run/door-knocker/orientation; real tuition invoices), multi-kid tagging ("Chloe Daniel"), theme days ("The Big 2-5-0"), first-day-of-camp. The product is strong here.

7. **Theme days + first day of camp DO render.** The machinery is fine; the problems are source (marketing) and naming — not rendering.

---

## Priority stack (evidence-backed, reordered from format-first)

1. **Scan-window (Front A)** — ingest the real camp. Turns a Heather into a Neha. Highest leverage.
2. **Stop the camp-marketing leak** — Tier 1.5 force-include pulls in Art Farm/MyGym/NYC Elite spam. Either tighten the force-include (enrolled/known camp vs marketing) or let the judge's relevance gate catch it.
3. **Always name the program** (deterministic title rule) — ships now, independent of the judge; directly serves the dismiss + multi-program cases.
4. **The judge** (relevance + attribution + privacy) — the holistic fix for #2, #4, #5. Built, gate-passing, currently OFF (not render-wired). Gated, founder-authorized flip.
5. **Camp-format table fix** (`CAMP_GUIDE_V2`) — polish for camps already shown correctly.

The camp-format mechanics we built (dump/sweep/V2) remain useful, but the evidence says **input + relevance + naming beat format** for real-world digest quality.
