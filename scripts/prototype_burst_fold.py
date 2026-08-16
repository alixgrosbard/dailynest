#!/usr/bin/env python3
"""Reference implementation for the BURST FOLD proposed in
docs/SPEC_FRAGMENT_EXPLOSION_2026-08-16.md. NOT wired into the pipeline.

Run:  python3 scripts/prototype_burst_fold.py

The rule: group >=3 to-do rows that share the same kid, the same leading
verb class, and >=3 common distinctive tokens. Display grouping only --
in the real implementation every member survives as a full-text sub-line
with its own Edit/Dismiss, exactly like _v2_fold_camp_prep.

Every title below is verbatim from a digest DELIVERED on 2026-08-15. The
NEGATIVE CONTROLS are the point of this file: they are rows that share a
kid and a verb class but are genuinely different chores, and they must
never merge. Keep them in the real test suite as the over-merge tripwire.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from duplicate_collapse import leading_verb_class      # noqa: E402
from logistics_grouping import title_distinctive_tokens  # noqa: E402

MIN_GROUP = 3
MIN_STEM = 3

# (kid, title) -- verbatim from the Aug 15 send wave.
ROWS = [
    # --- andrea.mana2: Chromebook app burst (must fold) ---
    ("Keza", "Review 'Skincare Time: Makeover ASMR' app installed on Keza's "
             "Chromebook and set usage limits or block if needed"),
    ("Keza", "Review Black Color Paint By Number app installed on Keza's "
             "Chromebook"),
    ("Keza", "Review Phone Case DIY app installed on Keza's Chromebook"),
    ("Keza", "Review Jelly Master: Mukbang ASMR app installed on Keza's "
             "Chromebook"),
    ("Keza", "Review Car Games for Kids & Toddlers app installed on Keza's "
             "Chromebook"),
    ("Keza", "Review Makeup ASMR: Makeover Story app installed on Keza's "
             "Chromebook"),
    ("Keza", "Review Left or Right: Magic Dress Up app installed on Keza's "
             "Chromebook"),
    ("Keza", "Review Beauty Story: Makeup Makeover and Makeup Beauty - "
             "Makeup Game apps installed on Keza's Chromebook"),

    # --- NEGATIVE CONTROLS: same kid, verb class 'review', must NOT fold ---
    ("Keza", "Review Keza's TCAP report brought home in her Home Folder and "
             "keep it at home"),
    ("Keza", "Review Keza's health insurance EOB (Claim #LP96R19) on "
             "meritain.com"),
    ("Keza", "Log in to Keza's My Health at Vanderbilt account to read a new "
             "message"),
    ("Keza", "Complete the patient satisfaction survey for Keza's visit to "
             "Monroe Carell Jr. Children's Hospital"),

    # --- NEGATIVE CONTROLS: different kid, similar shape ---
    ("Zoe", "Review and return forms sent home with Zoe"),
    ("Zoe", "Check Zoe's Take Home Folder daily for important information"),

    # --- bettyojones: Fusion uniform fragments (must fold) ---
    ("Mary", "Purchase required Adidas uniform kit for Mary's Fusion Soccer "
             "Club competitive team"),
    ("Mary", "Order Fusion Soccer Club Adidas uniform kit for Mary via "
             "soccer.com invite email"),
    ("Mary", "Order new Fusion Soccer Adidas uniforms via soccer.com for U10 "
             "Girls team"),

    # --- NEGATIVE CONTROLS: same kid, verb class 'pay', three real chores
    #     with three different amounts. THE tripwire. ---
    ("Mary", "Pay remaining balance of $1,950 to Fusion Soccer Club for "
             "Mary's 2026-2027 Competitive Teams"),
    ("Mary", "Pay remaining $364.60 balance for Mary Fox's KSD 2026 Sept-Dec "
             "Orono skating program"),
    ("Mary", "Pay remaining balance of $352.50 to Karn Skating Dynamics for "
             "Mary's KSD Fall session"),
]


def stem_of(titles):
    """Distinctive tokens common to EVERY title, or empty."""
    sets = [title_distinctive_tokens(t) for t in titles]
    if not sets or any(not s for s in sets):
        return set()
    out = set(sets[0])
    for s in sets[1:]:
        out &= s
    return out


def group(rows):
    """(kid, verb class) buckets, then the largest subset holding a stem."""
    buckets = {}
    for kid, title in rows:
        vc = leading_verb_class(title)
        key = (kid, vc) if vc else (kid, '_noverb_', title)
        buckets.setdefault(key, []).append((kid, title))

    groups = []
    for members in buckets.values():
        if len(members) < MIN_GROUP:
            groups.extend([[m] for m in members])
            continue
        if len(stem_of([t for _, t in members])) >= MIN_STEM:
            groups.append(members)
            continue
        # Bucket stem too weak -- keep the largest subset that holds one.
        best = []
        for i in range(len(members)):
            subset = [members[i]]
            for j in range(len(members)):
                if i == j:
                    continue
                if len(stem_of([t for _, t in subset + [members[j]]])) >= MIN_STEM:
                    subset.append(members[j])
            if len(subset) > len(best):
                best = subset
        if len(best) >= MIN_GROUP:
            groups.append(best)
            groups.extend([[m] for m in members if m not in best])
        else:
            groups.extend([[m] for m in members])
    return groups


def main():
    for g in group(ROWS):
        if len(g) == 1:
            print(f"  single   [{g[0][0]}] {g[0][1][:70]}")
            continue
        titles = [t for _, t in g]
        stem = sorted(stem_of(titles))
        # NOTE: the real implementation must SYNTHESISE this headline from
        # the stem + count ("Review 8 apps installed on Keza's Chromebook").
        # Picking a member makes the fold impersonate one fragment.
        head = min(titles, key=lambda t: (
            len(title_distinctive_tokens(t) - set(stem)), len(t)))
        print(f"\n  *** FOLD x{len(g)} [{g[0][0]}] stem={stem}")
        print(f"      headline(naive): {head[:70]}")
        for t in titles:
            print(f"        - {t[:68]}")
        print()


if __name__ == '__main__':
    main()
