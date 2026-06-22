"""Deterministic dollar-amount sanity guard.

Born from a real shipped incident (Class I): a digest to a customer showed
"Submit payment ... $35,771.09" as the FIRST line and the SUBJECT LINE; the
real amount was $326.09. A garbled, wildly-wrong dollar figure reached the
inbox as the headline. Financial + front-and-center = the most damaging error
class we ship.

This module is a pure, dependency-free guard. It does NOT call an LLM and does
NOT touch the database. It answers two questions about a dollar figure that is
about to be shown to a parent:

  1. Is it IMPLAUSIBLE for a school / camp / activity context? (above a sane
     ceiling -- no kid-activity line item is $35,771).
  2. Does it carry a DIGIT-CONCATENATION signature -- i.e. the figure's digit
     run does NOT appear as a contiguous token in the source email, but only
     materializes when source whitespace/punctuation is stripped (the exact
     mechanism that merges "$357" + "71.09" into "$35,771.09")?
  3. (when source is available) Is the figure UNSUPPORTED by the source span at
     all -- the figure appears in a title but no matching amount exists in the
     email it came from?

Two consumers:

  - The subject-line / headline builder calls `headline_amount_verdict` and, on
    any non-clean verdict, refuses to LEAD with that figure. Safe-degrade:
    when unsure, prefer NOT showing a raw dollar figure over showing a wrong one.
  - The render-time title chokepoint calls `strip_suspicious_amount` to remove a
    flagged figure from a body title RECOVERABLY (the title survives; only the
    bad number is dropped), leaving well-formed amounts untouched.

Design intent: surgical, reversible, universal (not Heather-specific). Every
threshold is a module constant so it is auditable and tunable in one place.
"""

import re

# Sane ceiling for a single school / camp / activity line item shown in a
# digest. Real-world anchors that must stay UNDER this: annual private-school
# tuition is high, but tuition totals are not what leads a parent's daily
# digest; the figures parents act on in a digest are deposits, activity fees,
# spirit-wear orders, field-trip costs, lunch-account top-ups -- almost always
# three or low-four figures. A summer-camp full-season invoice can reach a few
# thousand. We set the ceiling well above the legitimate band so a real amount
# never trips it, while the garbled-concatenation archetype ($35,771.09) sits
# clearly above it. Tunable in one place.
PLAUSIBLE_MAX = 15000.00

# A figure at or below this is so ordinary it is never worth extra scrutiny even
# without a source to check against (keeps the cheap path cheap).
TRIVIALLY_PLAUSIBLE_MAX = 2000.00

# Matches a US-style dollar figure: $ then a digit, optional grouped
# thousands, optional cents. Captures the numeric span so we can re-parse it.
_DOLLAR_RE = re.compile(r'\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)')


def extract_dollar_amounts(text):
    """Return a list of (raw_span, numeric_value) for every $-figure in `text`.

    raw_span is the matched substring including the leading '$'; numeric_value
    is a float. Returns [] when text is falsy or has no dollar figures.
    """
    if not text:
        return []
    out = []
    for m in _DOLLAR_RE.finditer(text):
        num = m.group(1).replace(',', '')
        try:
            out.append((m.group(0), float(num)))
        except (TypeError, ValueError):
            continue
    return out


def is_implausible_amount(value):
    """True when `value` is above the sane school/activity ceiling."""
    try:
        return float(value) > PLAUSIBLE_MAX
    except (TypeError, ValueError):
        return False


def _digits(s):
    return re.sub(r'\D', '', s or '')


def amount_grounded_in_source(raw_span, source_text):
    """Is this dollar figure actually present in the source, as a real figure?

    The garbled-concatenation archetype ($357 + 71.09 -> $35,771.09) has a
    tell: the digit run of the FABRICATED figure (3577109) appears in the
    source ONLY when you delete whitespace/punctuation -- it is never a
    contiguous token. A LEGITIMATE figure's digits appear as a contiguous run
    in the source (allowing for the thousands separator and the $ sign).

    We return True (grounded) when the figure's digit run appears as a
    near-contiguous token in the source -- digits with at most the conventional
    grouping/decimal punctuation between them, NOT separated by whitespace or
    other characters. We return False when the digit run only materializes
    after stripping source whitespace (the concatenation signature), or when it
    is absent entirely.

    `source_text` falsy => True (fail-open: with nothing to check against we do
    not block; the ceiling check still guards the implausible-magnitude case).
    """
    if not raw_span:
        return False
    if not source_text:
        return True  # nothing to verify against; fail-open

    target = _digits(raw_span)
    if not target:
        return False

    # Build a "contiguous figure" view of the source: keep digits and the
    # conventional in-figure punctuation ($ , .) but turn EVERYTHING else
    # (whitespace, letters, line breaks, table cell boundaries) into a hard
    # separator. A real figure survives as one token in this view; a figure
    # assembled across two source spans does not.
    figure_tokens = re.findall(r'[\d.,]+', source_text)
    for tok in figure_tokens:
        if _digits(tok) == target:
            return True
    return False


import os as _os


def enabled():
    """Default-OFF. The dollar guard strips a flagged figure from a title/task,
    which changes customer output non-recoverably, so it deploys INERT and is
    vetted before/after via /admin/render-digest before flipping fleet-wide.
    Env DOLLAR_GUARD_ENABLED, read at call time. (The live 'never lead the
    subject with a $ amount' protection is separate and always-on in the
    subject-line guard; this flag gates the figure-STRIPPING.)"""
    return _os.environ.get('DOLLAR_GUARD_ENABLED', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def headline_amount_verdict(text, source_text=None):
    """Verdict on whether `text` is safe to LEAD with in a subject / headline.

    Returns a dict:
        {
          'ok': bool,          # True => safe to lead with as-is
          'reason': str|None,  # why it was flagged (for logging / alerting)
          'amount': float|None # the offending figure, when one was flagged
        }

    Strict path: ANY of these flag the text (ok=False):
      - an implausibly large figure (> PLAUSIBLE_MAX), OR
      - a figure that is non-trivial AND not grounded in the source
        (digit-concatenation signature, or absent from the source span).

    Safe-degrade philosophy: the headline is the one place a wrong number is
    catastrophic, so we err toward NOT leading with a dollar figure when we are
    not confident it is right. A clean text with no dollar figure is always ok.
    """
    amounts = extract_dollar_amounts(text)
    if not amounts:
        return {'ok': True, 'reason': None, 'amount': None}

    for raw_span, value in amounts:
        if is_implausible_amount(value):
            return {'ok': False, 'reason': 'implausible_magnitude',
                    'amount': value}
        if value > TRIVIALLY_PLAUSIBLE_MAX and not amount_grounded_in_source(
                raw_span, source_text):
            return {'ok': False, 'reason': 'ungrounded_or_concatenated',
                    'amount': value}
    return {'ok': True, 'reason': None, 'amount': None}


def strip_suspicious_amount(text, source_text=None):
    """Recoverably remove a flagged dollar figure from a body title/task.

    Returns (cleaned_text, was_stripped). When a figure trips the same checks
    `headline_amount_verdict` uses, we excise JUST that figure (and a dangling
    connective like a leading "of"/"for"/"-" or trailing "USD") and tidy the
    whitespace, leaving the rest of the title intact and human-readable. A
    well-formed amount is left untouched.

    This is the recoverable degrade for the universal render chokepoint: the
    parent still sees "Submit camp deposit" instead of a wrong "$35,771.09",
    and the real figure is still available in the item body / source email.
    """
    if not text:
        return text, False
    amounts = extract_dollar_amounts(text)
    if not amounts:
        return text, False

    stripped_any = False
    out = text
    for raw_span, value in amounts:
        flagged = is_implausible_amount(value) or (
            value > TRIVIALLY_PLAUSIBLE_MAX
            and not amount_grounded_in_source(raw_span, source_text)
        )
        if not flagged:
            continue
        # Remove the figure plus a short connective hugging it, so we don't
        # leave "Submit payment of  for camp" behind. Bounded, anchored on the
        # literal span -- never a greedy sweep.
        esc = re.escape(raw_span)
        pattern = re.compile(
            r'\s*(?:\b(?:of|for|is|totaling|total|due)\b\s*)?'
            + esc
            + r'(?:\s*(?:USD|usd|dollars))?'
        )
        new = pattern.sub(' ', out, count=1)
        if new != out:
            out = new
            stripped_any = True

    if not stripped_any:
        return text, False

    # Tidy: collapse whitespace, drop dangling separators / empty parens left
    # where the figure used to be.
    out = re.sub(r'\(\s*\)', '', out)
    out = re.sub(r'\s{2,}', ' ', out)
    out = re.sub(r'\s+([,.;:)])', r'\1', out)
    out = re.sub(r'[\s,;:\-–]+$', '', out).strip()
    out = re.sub(r'^[\s,;:.\-–]+', '', out).strip()
    # Never return empty -- if stripping nuked everything, keep the original.
    if not out:
        return text, False
    return out, True
