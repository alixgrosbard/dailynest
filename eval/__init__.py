"""DailyNest digest eval harness (Step 1 of the digest redesign).

This package is a **golden -> golden** scoring harness. It scores an *expected*
digest (the A+ target authored by a human) against an *actual* digest (a captured
"what the system did" snapshot). It does NOT run or import the live pipeline, and
it does NOT touch any production module. See ``eval/README.md`` and
``docs/DIGEST_REDESIGN_PLAN_2026-06-07.md`` (section 8 + 9.3) for why it is scoped
this way.

Public surface:
    schema  -- DigestItem / Digest / GoldenCase dataclasses + JSON (de)serialization
    align   -- expected<->actual item alignment (the fuzzy match step)
    scorer  -- the A+ rubric metrics, computed AFTER alignment is fixed
    judge   -- LLM-judge interface for the two subjective dimensions (+ offline stub)
    runner  -- load a golden directory, score every case, print/return a report
"""

# Note: ``runner`` is intentionally NOT eager-imported here so that
# ``python -m eval.runner`` doesn't trip the "found in sys.modules before
# execution" RuntimeWarning. Import it explicitly (``from eval import runner``).
from . import schema, align, scorer, judge  # noqa: F401

__all__ = ["schema", "align", "scorer", "judge", "runner"]
