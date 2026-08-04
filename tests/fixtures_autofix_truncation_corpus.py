"""Deterministic text corpus for the truncation auto-fix differential test.

Generated, not stored: `build_corpus()` returns the same list of strings on every
run and on every machine, so the same corpus can be pushed through the CURRENT
digest_autofix and through the pre-change (git HEAD) copy of it and compared byte
for byte. Shaped to hit every branch of `_trim_truncated_text` and every rule of
`eval.text_quality.looks_truncated`:

  * stems shorter and longer than `_TRUNC_MIN_CHARS`
  * every word in the shared `_DANGLING` set as the final word (rule 2)
  * ordinary title words as the final word (the no-op majority)
  * trailing dates / times / amounts / bare numbers (the FACT_PRESERVING subclass)
  * trailing dashes in all four spellings (rule 1)
  * unresolved '-- frag' tails, resolved '-- word' tails (rule 3, both sides)
  * terminal punctuation, existing ellipses, hyphenated tails
  * leading / trailing layout whitespace, which the fixer must preserve
"""

from __future__ import annotations

# Realistic digest stems, short and long, so both sides of the 15-char floor run.
_STEMS = (
    "First art",
    "End of Summer Literacy",
    "Outdoor Spin",
    "PYA Tackle Football Mandatory",
    "Back to School Night sign-up sheet",
    "Bring a labeled water bottle",
    "Picture Day",
    "Camp Walden packing list",
    "Send Jack to school dressed",
    "Kindergarten orientation",
    "Field trip permission slip due",
    "RSVP",
)

# Final words: the whole shared _DANGLING set, plus ordinary title words, plus
# the trailing-fact family. Kept as a literal so the corpus does not silently
# change shape if the production set is edited.
_TAILS = (
    # _DANGLING as of this corpus
    "for", "and", "the", "a", "an", "with", "to", "of", "or", "at", "in", "on",
    "by", "from", "into", "their", "your", "his", "her", "our", "as", "but",
    "class", "named", "labeled", "wearing", "bring", "dressed",
    # capitalization variants of the two that show up as real title words
    "Class", "Bring", "Wearing", "Dressed", "Named", "Labeled",
    # ordinary words that must never be touched
    "Night", "Day", "picnic", "assembly", "Weigh-In", "sign-up", "drop-off",
    # trailing facts
    "7/14/2026", "7/14", "11:00 a.m.", "5pm", "$40", "$1,200", "room 12", "3rd",
    # narrative-only dangling words (must stay untouched by looks_truncated)
    "you", "it", "them", "due", "so", "sure",
)

# Suffixes appended after the tail word: the cut evidence, the terminators, and
# the tails that already carry an ellipsis.
_SUFFIXES = (
    "",
    ".", "!", "?", ")", "\"",
    "…",
    " -", " —", " –", " --",
    "-", "—",
    ",", ";", ":",
    " -- just mak", " -- just make", " -- ok", " -- please bring a snack",
    " ", "  ",
)

# Whitespace wrappers: the fixer must preserve layout whitespace verbatim.
_WRAPS = ("{}", " {}", "{} ", "\n      {}\n    ", "\t{}")


def build_corpus():
    """Deterministic list of text-node strings. Order is stable."""
    out = []
    for stem in _STEMS:
        for tail in _TAILS:
            base = f"{stem} {tail}"
            for suf in _SUFFIXES:
                body = base + suf
                for wrap in _WRAPS:
                    out.append(wrap.format(body))
    # A few standalone shapes that the stem x tail grid cannot express.
    out.extend([
        "", " ", "\n", None,
        "-", "—", "--", "a", "and",
        "Send child to school with a labeled water bottle for first grade.",
        "Send child with a water bottle labeled with their name and class for Fi —",
        "Children's Place free shipping offer -- just mak",
        "Half day for the lower school on 9/2",
        "Dress Caroline in a wacky/zany,",
    ])
    return out


def build_html_corpus():
    """Rendered-HTML samples wrapping the text corpus, so the differential also
    covers `apply_autofixes` end to end (text-node walking, the growth guard,
    the duplicate-row drop) and not just the truncation fixer in isolation."""
    texts = [t for t in build_corpus() if t]
    out = []
    chunk = 12
    for i in range(0, len(texts), chunk):
        rows = "".join(
            f'<div data-dn-src="e{j}"><span class="t">{t}</span>'
            f'<div class="d">{t}</div></div>'
            for j, t in enumerate(texts[i:i + chunk]))
        out.append(
            "<html><head><style>.t{color:#E8726A}</style></head>"
            f"<body>{rows}</body></html>")
    return out
