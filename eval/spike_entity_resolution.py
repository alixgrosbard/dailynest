"""Entity-resolution spike (Rung-1 of the redesign): can a DETERMINISTIC key
resolve real-world entities reliably and cheaply?

The whole redesign rests on this. If a deterministic key hits ~95% on real
dup/cross-kid cases without false-merging distinct events, the fix is a cheap
upsert. If not, the architecture needs an LLM merge step (which already exists,
founder-gated, as semantic_reconciliation.py).

Run offline on REAL cases pulled from the shipped digests (no prod load):
    python -m eval.spike_entity_resolution

Each case: a list of "mentions" (rows the pipeline produced) + the GOLD grouping
(which mentions are the same real-world entity). We run the deterministic key and
compare its grouping to gold.
"""

from __future__ import annotations
import re

_GENERIC = {"the","a","an","for","to","of","and","on","in","with","class","session",
            "party","sports","sport","day","last","final","event","update","reminder",
            "sign","contract","rental","agreement"}
_WORD = re.compile(r"[a-z0-9]+")


def toks(title):
    return {t for t in _WORD.findall((title or "").lower()) if len(t) > 2 and t not in _GENERIC}


def sim(a, b):
    ta, tb = toks(a), toks(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def kid_overlap(k1, k2):
    k1, k2 = (k1 or "").lower(), (k2 or "").lower()
    if k1 == k2:
        return True
    if "family" in (k1, k2):   # Family is a superset
        return True
    # multi-kid label e.g. "maya & theo" overlaps a single kid it names
    return any(p.strip() in k2 for p in re.split(r"[&,]", k1) if p.strip()) or \
           any(p.strip() in k1 for p in re.split(r"[&,]", k2) if p.strip())


def same_entity(x, y):
    """Deterministic pairwise merge rule.
    A) same source email + similar task  -> one (handles cross-kid: one email, two kids)
    B) same date + same time + kid-overlap + NOT distinctively different title
       (handles orthodontist / same-slot dup; distinctive-token guard blocks
        merging two different same-day same-time parties)
    """
    # Rule A — same source email
    if x["src"] and x["src"] == y["src"] and sim(x["title"], y["title"]) >= 0.2:
        return True
    # Rule B — same slot, overlapping kid, not distinctively different
    if x["date"] and x["date"] == y["date"] and x.get("time") and x.get("time") == y.get("time"):
        if kid_overlap(x["kid"], y["kid"]) and (sim(x["title"], y["title"]) >= 0.2 or not (toks(x["title"]) and toks(y["title"]))):
            return True
    return False


def resolve(rows):
    """Union-find grouping under same_entity."""
    parent = list(range(len(rows)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if same_entity(rows[i], rows[j]):
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)
    return [sorted(g) for g in groups.values()]


# --- Structural cases drawn from real shipped digests (scrubbed/synthetic) ----
CASES = [
    {"name": "Cross-kid: ONE obligation from ONE email naming two kids",
     "rows": [
        {"kid": "Ava", "title": "Sign the Contract/Rental Agreement for the venue party", "date": None, "time": None, "src": "E1"},
        {"kid": "Nia", "title": "Sign venue party rental contract for September 20 party", "date": None, "time": None, "src": "E1"}],
     "gold": [[0, 1]]},
    {"name": "Same kid+date+time, lexically similar (appointment thread)",
     "rows": [
        {"kid": "Theo", "title": "Orthodontist appointment", "date": "2026-06-18", "time": "3:30 PM", "src": "E2a"},
        {"kid": "Theo", "title": "Orthodontist appt", "date": "2026-06-18", "time": "3:30 PM", "src": "E2b"},
        {"kid": "Theo", "title": "Orthodontist", "date": "2026-06-18", "time": "3:30 PM", "src": "E2c"}],
     "gold": [[0, 1, 2]]},
    {"name": "ONE event, 3 emails, lexically DIFFERENT titles (the hard case)",
     "rows": [
        {"kid": "Sam", "title": "Coach R Sports Class (Last Class of Season)", "date": "2026-06-12", "time": None, "src": "E3"},
        {"kid": "Sam", "title": "Multi-Sport Class (the Pod) Final Session with Award Ceremony", "date": "2026-06-12", "time": "1:00 PM", "src": "E4"},
        {"kid": "Family", "title": "Last Class with Special Award Ceremony", "date": "2026-06-12", "time": "1:00 PM", "src": "E5"}],
     "gold": [[0, 1, 2]]},
    {"name": "Two distinct same-day parties (must NOT merge — different times)",
     "rows": [
        {"kid": "Maya", "title": "Leo's birthday party", "date": "2026-06-13", "time": "2:00 PM", "src": "E6"},
        {"kid": "Maya", "title": "Sofia's birthday party", "date": "2026-06-13", "time": "3:30 PM", "src": "E7"}],
     "gold": [[0], [1]]},
    {"name": "Sibling soccer (must NOT merge — different kids, different teams)",
     "rows": [
        {"kid": "Maya", "title": "Soccer Practice", "date": "2026-06-15", "time": "4:00 PM", "src": "E8"},
        {"kid": "Leo", "title": "Soccer Practice", "date": "2026-06-15", "time": "4:00 PM", "src": "E9"}],
     "gold": [[0], [1]]},
    {"name": "Two distinct Family parties same day, NO time (recall finding 9 — must NOT merge)",
     "rows": [
        {"kid": "Family", "title": "Mia's birthday party", "date": "2026-06-07", "time": None, "src": "E10"},
        {"kid": "Family", "title": "Leo's birthday party", "date": "2026-06-07", "time": None, "src": "E11"}],
     "gold": [[0], [1]]},
]


def grouping_key(groups):
    return sorted(tuple(g) for g in groups)


def main():
    correct = 0
    print("\nEntity-resolution spike — deterministic key on real cases\n")
    for c in CASES:
        got = resolve(c["rows"])
        ok = grouping_key(got) == grouping_key(c["gold"])
        correct += ok
        print(f"  [{'PASS' if ok else 'FAIL'}] {c['name']}")
        if not ok:
            print(f"           gold groups: {grouping_key(c['gold'])}")
            print(f"           key  groups: {grouping_key(got)}")
    n = len(CASES)
    print(f"\n  deterministic key: {correct}/{n} correct ({round(100*correct/n)}%)\n")
    print("  Decision rule (plan 9.6): >=95% pure upsert | 80-95% key + LLM tiebreak | <80% LLM-primary\n")


if __name__ == "__main__":
    main()
