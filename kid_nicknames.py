"""Nickname equivalence classes for the kid-identity resolver's tier 4
(dictionary tier).

Design: each entry is a frozenset of names that the resolver should
treat as referring to the same kid for canonicalization purposes.
Bidirectional: resolving 'Benji' for a registered Benjamin returns
Benjamin's row; resolving 'Benjamin' for a registered Benji also
returns Benji's row. Class membership IS the equivalence.

PHILOSOPHY — start small, grow from production evidence
========================================================

This dictionary deliberately starts small and grows from production
evidence, not speculative coverage. Every entry below corresponds to
a documented case in the fragmentation diagnostic. New entries
require either: (a) a real user-reported case, or (b) clear evidence
in the diagnostic that justifies the entry AND a confirmation that
no plausible classmate-misattribution scenario exists. The dictionary
tier represents the system being CONFIDENT ENOUGH to act without
asking. Anything ambiguous belongs in the Settings nickname field
(parent's explicit consent) or Discovery (system asks when in doubt).
Conservative MVP wins over broad coverage.

When a 7th DailyNest user surfaces a specific nickname gap that can't
be plausibly confused with a different kid, add THAT class then.
Don't pre-fill.

EXCLUSION LIST — don't add without remembering why
==================================================

Each entry was considered and rejected with a specific failure mode.
Re-introducing one requires re-reading the failure mode and confirming
it no longer applies.

- Charles / Charlie / Charlotte: three-way ambiguity, all common
  standalone names. lcfreeman has Charlie registered and Charles in
  pending_discovered — the exact false-merge scenario the dictionary
  must avoid.
- Sam / Samuel / Samantha: gender-ambiguous. anne.s.bruder has Sam
  registered.
- Alex / Alexander / Alexandra / Alexis: gender-ambiguous, multiple
  long forms, all common standalone.
- Chris / Christopher / Christina / Christine: gender-ambiguous.
- Pat / Patrick / Patricia: gender-ambiguous.
- Jamie / James / Jamison: Jamie commonly standalone, gender-
  ambiguous.
- Max / Maxwell / Maximilian: Max commonly standalone given name.
- Liam / William: Liam now overwhelmingly standalone, not a William
  diminutive in current usage.
- Eleanor / Elle / Ella: Phase 2 dryrun flagged Elle as
  negative-tripwire for Laura. Ella is top-20 US standalone.
- Isabelle / Belle / Bella: Bella is top-20 standalone. Shares
  the "Elle" risk with the Eleanor class.
- Andrew / Andy / Drew: Drew now commonly standalone, gender-
  ambiguous.
- Jonathan / Jon / Johnny: Jon overlaps with John (not in
  dictionary), cross-class collision risk.
- Olivia / Liv / Livvy: Liv now commonly standalone.
- Stevie (would otherwise sit in a Stephen class): Stevie now
  standalone and gender-ambiguous.
- Cara (would otherwise sit in a Caroline class): Cara is a
  standalone given name (Italian origin).
- Henry / Hank / Harry: Harry has Prince Harry standalone pull;
  Hank rare in current kids' generation.
- Frances / Frankie: Frankie gender-ambiguous.
- Margaret / Maggie / Meg / Peggy: Meg overlaps with Megan; Peggy
  retro/rare in current generation.
- Richard / Rick / Ricky / Dick: Rick often standalone; Dick has
  obvious problems.
- Susan / Susie: outside top 1000 in current US baby names.

Many canonical-nickname classes that COULD safely be in the dictionary
(Madeline/Maddie, Matthew/Matt, Robert/Bob, Katherine/Kate, Thomas/Tom,
William/Will, Theodore/Theo, David/Dave, etc.) are also NOT included
— not because they're risky, but because no current DailyNest user
has the specific fragmentation case that would warrant including them.
They get added the first time a real user surfaces the gap. The
Settings nickname field is the user-driven path until then.
"""

from __future__ import annotations

from typing import Optional


NICKNAME_CLASSES: list[frozenset[str]] = [
    # samanthasrappaport's case: Benjamin registered, parser extracts
    # 'Benny' from school newsletters and routes it as a separate kid.
    frozenset({'benjamin', 'benji', 'benny'}),
    # jpkafenbaum's case: Julian registered, parser extracts 'Juju'
    # from informal email content (family/sibling references).
    frozenset({'julian', 'juju', 'jules'}),
]


def find_class(raw_lower: str) -> Optional[frozenset[str]]:
    """Return the equivalence class containing raw_lower, or None if
    raw_lower isn't in any class.

    raw_lower MUST be already lowercased (and ideally trimmed) — this
    function does no normalization. The caller is responsible for
    matching the lookup format used at class definition time
    (all-lowercase, no surrounding whitespace).
    """
    if not raw_lower:
        return None
    for cls in NICKNAME_CLASSES:
        if raw_lower in cls:
            return cls
    return None
