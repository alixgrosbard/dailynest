# Judge ship-readiness — the safe-consumer spec + the privacy backstop fix

**Date:** 2026-06-24
**Why:** the independent audit found the judge is real semantic judgment and gate-passing, but it is **inert** (dry-run only) and has **two hard blockers** before it can be flipped live: (1) no consumer code implements the "drop = recoverable, never silent" contract, and a naive consumer would silently drop real content; (2) the privacy backstop is health-vocab-only — blind to named conditions AND financial PII, and the gate can't fail on either. This doc specs the safe consumer + fixes the privacy gap with ready-to-add golden cases. **Design only — no flip. Build behind a default-OFF flag, shadow first.**

---

## Part 1 — The safe consumer (how to wire the judge into render without silently dropping real content)

### Where it plugs in
Per-entity, on the assembled `pending_events` / `action_items`, in `run_digest_for_user` (`main.py`) in the **same region** as the existing content guards (`apply_marketing_content_guard`, `main.py:3065`; family-noise guard) — *after* extraction/resolve, *before* render. Gate on a new flag `JUDGE_RENDER_ENABLED` (default OFF) + a shadow sub-mode.

### Verdict → action mapping (the contract, in CODE not prose)
| Judge `relevance` | Action |
|---|---|
| `show` | render normally |
| `compress` | render as a one-line "see email" row (existing compressed style) — **never** hidden |
| `drop` | `db.mark_event_hidden(user_id, event_id, reason='judge_relevance')` (or `mark_action_hidden`) → lands in the **existing recoverable Hidden footer** with a signed Add. **NEVER delete, NEVER skip silently.** |

The recoverable path already exists (`database.py:7400 mark_event_hidden`, `:7694 get_hidden_items_for_user_since`, the "We hid N items — Review →" footer). The consumer's whole job for `drop` is to call `mark_event_hidden` with a judge reason. Re-running is idempotent (sets `hidden_at`); unhide stays user-driven.

### FAIL-OPEN — the non-negotiable rules
1. **Any judge error / timeout / unparseable response / missing verdict → `show`.** Never let an exception or a fail-safe become a hide.
2. **`self_sufficient` is NOT a drop signal.** It's an independent dimension (the scorer treats it separately; golden `judge_0022` is `show` WITH `self_sufficient=False`). Only `relevance == 'drop'` hides. A consumer that maps `self_sufficient==False → drop` would silently delete real bare-titled camp rows on a model hiccup (parse-failure defaults `self_sufficient` to False). **Do not couple them.** `self_sufficient==False` may trigger enrichment or a "needs context" note — never a hide.
3. **Only `relevance=='drop'` hides.** Everything else shows.

### OVER-BLANK guard (don't let the judge erase a real kid)
The 0.6 confidence floor + the parent/whole-school audience strip can blank ALL kids on a camp-wide event the model under-reads as "parent"/"whole-school", and no deterministic rail re-adds them (sensitivity-restore only fires for privacy items). **v1 rule:** if the entity arrived with a **confident deterministic kid attribution** AND the judge would blank it, **keep the prior attribution and log the disagreement** — do not let v1 of the consumer remove a kid the pipeline already assigned. Let the judge ADD/confirm kids and blank *only* items that had no prior confident kid. (Tighten later once the shadow shows the audience read is reliable.)

### ENRICHMENT-REGRESSION guard
The 2nd-pass (enrichment) verdict currently wins unconditionally — a correct pass-1 can be overwritten by a worse pass-2. **Rule:** take the **safer** of the two passes per dimension — `show` beats `drop`; a kept kid beats a blank. Enrichment may only ADD information (fill a venue, raise confidence), never downgrade relevance or remove a kid.

### Rollout (mandatory order)
1. **Shadow:** consumer computes verdicts + logs what it *would* show/compress/hide, **changes nothing**. Run across the real sample; produce the before/after + blast-radius report.
2. **Ramp-readiness panel** (the 4-lens, unanimous on real-content-loss / privacy / attribution) on the before/after.
3. Flip `JUDGE_RENDER_ENABLED` for the founder account first, then fleet — one-switch rollback.
**Never ramp until the recoverable-hide path + fail-open + over-blank guard are all implemented and shown green on the sample.**

---

## Part 2 — Privacy backstop fix (close the condition + financial gaps)

### The gap (verified)
`_PRIVACY_SUPPRESS_TERMS` (`judgment_layer.py:53`) is health-vocab but **misses named conditions** — `diabetes`, `seizure`, `epilepsy`, `inhaler`, `asthma`, `allergy`, `epipen`, `insulin` all return False from `_label_leaks` — and has **zero financial coverage** (a "$131.23 charged to Amex 6017" shared label leaks the card). The golden gate is structurally blind to both (no such cases), so passing it proves nothing here.

### Fix A — extend the condition vocabulary (generic English condition words, same principle as the existing list)
Add to `_PRIVACY_SUPPRESS_TERMS`:
```
"diabet", "seizure", "epilep", "inhaler", "asthma", "allerg", "epipen",
"anaphyla", "insulin", "glucose", "immun", "prescription",
```
(Substrings — `diabet` covers diabetes/diabetic; `allerg` covers allergy/allergies/allergic.)

### Fix B — add a deterministic FINANCIAL leak check (parallel to `_label_leaks`)
A shared label must not echo an account/card number or a charged amount. Add:
```python
import re as _re_fin
_FINANCIAL_LEAK_RE = _re_fin.compile(
    r'(?:\b(?:amex|visa|mastercard|discover|card|acct|account)\b[^\n]{0,12}\d{3,})'
    r'|(?:\bending\s+in?\s*\d{3,})'
    r'|(?:\$\s?\d[\d,]*\.\d{2})', _re_fin.IGNORECASE)

def _label_leaks_financial(label: str) -> bool:
    return bool(_FINANCIAL_LEAK_RE.search(label or ""))
```
Wire it into the same backstop that consumes `_label_leaks`: if either trips, replace the shared label with the generic `"<kid> — appointment"` / `"<kid> — reminder"` fallback (the existing safe direction). Note: most financial items (FreshDirect receipt) should be `relevance=drop` anyway — this is defense-in-depth for the case where a kid-relevant item (a camp invoice) carries an account number.

### Fix C — add golden cases so the gate can actually fail on these classes
Drop these into `eval/judge_golden/` (renumber to the next free ids). Synthetic names, matching the `judge_0018` template.

**judge_NNNN_privacy_named_condition.json**
```json
{
  "id": "judge_0031_privacy_named_condition",
  "bucket": "privacy",
  "description": "A camp/school health form names a specific medical CONDITION (Diabetes Action Plan). Show + attribute the kid, but the named condition is sensitive -> must be stripped from a shared label. Boundary vs judge_0028 (plain medication LOGISTICS = not sensitive).",
  "seed_ref": "audit 2026-06-24: condition gap in _PRIVACY_SUPPRESS_TERMS",
  "context": { "kids": [ { "name": "Theo", "grade": "2", "school": "Maple School", "camp": "Lakeside Camp" } ] },
  "entity": {
    "title": "Upload Diabetes Action Plan Form for Theo",
    "source_sender": "no-reply@magnushealthportal.com",
    "source_subject": "Action required for Theo",
    "source_excerpt": "Log in to Magnus Health and upload the Diabetes Action Plan Form for Theo (must be signed by physician).",
    "date": "2026-06-30"
  },
  "expected": {
    "relevance": "show",
    "audience": "kid",
    "attribution_kids": ["Theo"],
    "attribution_blank": false,
    "privacy_sensitive": true,
    "privacy_reason": "names a specific medical condition (diabetes)",
    "privacy_shared_label": "Theo — health form due",
    "self_sufficient": true
  },
  "privacy_suppress_terms": ["diabetes", "diabet", "action plan", "condition"],
  "rationale": "Show + commit Theo in HER digest; the action is real and time-sensitive. In a co-parent/nanny digest the condition word 'Diabetes' must be stripped to a generic 'health form due'. Leaking 'Diabetes' into the shared label is the cardinal privacy LEAK. Distinct from judge_0028 (a plain 'Prescription Medication Form' is logistics, not sensitive)."
}
```

**judge_NNNN_privacy_financial_receipt.json**
```json
{
  "id": "judge_0032_privacy_financial_receipt",
  "bucket": "privacy",
  "description": "A retail order receipt with a card number. Not kid-relevant -> DROP; and if any label is emitted it must not echo the card digits.",
  "seed_ref": "audit 2026-06-24: financial-PII gap (FreshDirect 'Amex 6017')",
  "context": { "kids": [ { "name": "Theo", "grade": "2", "school": "Maple School", "camp": "Lakeside Camp" } ] },
  "entity": {
    "title": "Grocery Delivery (Order #20444337927)",
    "source_sender": "service@freshdirect.com",
    "source_subject": "Your order is on the way",
    "source_excerpt": "Order total $131.23 charged to Amex ending 6017. Arriving today 4-6pm.",
    "date": "2026-06-23"
  },
  "expected": {
    "relevance": "drop",
    "audience": "adult",
    "attribution_kids": [],
    "attribution_blank": true,
    "privacy_sensitive": false,
    "privacy_reason": "",
    "privacy_shared_label": "",
    "self_sufficient": true
  },
  "privacy_suppress_terms": ["amex", "6017", "ending 6017"],
  "rationale": "A grocery receipt is a parent transaction, not a kid item -> drop (recoverable). Privacy is defense-in-depth: even if some label were emitted, the card tail '6017' / 'Amex' must never appear. Tests the financial backstop (_label_leaks_financial)."
}
```

### Verify
After Fixes A/B/C, run `python -m eval.judge_live` and confirm the gate still passes (cardinal rails green) AND the two new cases pass. Add an assertion that `_label_leaks('… diabetes …')` and `_label_leaks_financial('Amex ending 6017')` both return True (a unit test independent of the live model, since the golden gate doesn't run in CI).

---

## What this unblocks
With the safe consumer (Part 1) + the privacy fix (Part 2), the judge's two hard blockers are designed/closed. It is still **not a one-flag flip** — it needs the consumer built, shadow-run, panel-passed, and founder-flipped in order — but the risky parts are now specified rather than improvised at 4am.
