"""AI hard-cap brownout state (flag AI_OUTAGE_GUARD_ENABLED, default OFF).

INCIDENT ANCHOR (2026-08-12T21:00Z): the Anthropic account hit its monthly
spend cap and EVERY model call started raising BadRequestError 400 with
"You have reached your specified API usage limits. You will regain access
on 2026-09-01". Two failure shapes compounded for ~2 days:

  1. The scanner's classify handler fails OPEN (correct for a transient
     529/timeout), so every junk batch flooded in as "kid-related" — one
     new user got 480 'kid-related' emails in 30 days.
  2. The parser dropped every batch (real school mail never extracted),
     and the deterministic fallback producers then minted subject-shaped
     junk "events" from the raw emails the AI never vetted.

This module is the shared, process-wide memory of "the AI is hard-capped
right now" so those sites can degrade SAFELY instead. It has two halves:

  RECORDING (record_hard_cap) is unconditional observability — every
  broad `except` around a model call calls it; it only stores a timestamp
  when the error text matches the hard-cap signature. Costs nothing when
  the error is a normal transient.

  BEHAVIOR (guard_enabled + is_hard_capped) is read at call time by the
  guarded sites. Flag OFF = every site behaves byte-identically to today
  (pinned in tests/test_ai_outage_guard.py).

One process, a module-level float + lock — good enough for the single
gunicorn worker + its daemon threads. State resets on restart, which is
fine: the next failed call re-records within one batch.

SUNSET: permanent kill-switch shape — the guard only changes behavior
while an active hard-cap is observed, so there is no "clean weeks then
delete" path; it retires only if the spend-cap class itself is retired
(e.g. hard budget alerts that pause scans upstream).

Fail-open discipline: nothing in here may ever raise into a scan. Every
public function swallows its own exceptions and returns the safe default
(False / no-op).
"""

import os
import re
import threading
import time

# Signature of a HARD cap / quota exhaustion — the errors that will not go
# away by retrying this batch (unlike a 529 overload or a timeout):
#   - "usage limits"  — the exact prod incident text ("You have reached your
#     specified API usage limits. You will regain access on 2026-09-01")
#   - "credit balance" — Anthropic's "Your credit balance is too low ..."
#   - "quota"         — the 429 quota-exhaustion flavor ("This request would
#     exceed your organization's quota"). A plain per-minute rate_limit_error
#     does NOT contain "quota" and must not trip this (it is transient).
_HARD_CAP_RE = re.compile(
    r'usage\s+limits?|credit\s+balance|quota',
    re.IGNORECASE,
)

_lock = threading.Lock()
_last_hard_cap_ts = 0.0   # time.time() of the most recent hard-cap error
_state_capped = False     # only for log-once-per-flip

DEFAULT_TTL_SECONDS = 1800


def guard_enabled() -> bool:
    """AI_OUTAGE_GUARD_ENABLED, read at call time (Render env flip takes
    effect on the next scan, no redeploy). Default OFF."""
    try:
        return (os.environ.get('AI_OUTAGE_GUARD_ENABLED', '') or '').strip() \
            .lower() in ('1', 'true', 'yes', 'on')
    except Exception:
        return False


def is_hard_cap_error(exc_or_str) -> bool:
    """True when the exception/string matches the hard-cap signature.
    Pure predicate — no state change, never raises."""
    try:
        text = str(exc_or_str) if exc_or_str is not None else ''
        return bool(_HARD_CAP_RE.search(text))
    except Exception:
        return False


def record_hard_cap(exc_or_str) -> bool:
    """Call from any broad `except` around a model call. Stores the current
    time when (and only when) the error matches the hard-cap signature.
    Returns True on a match so callers can branch without re-testing.
    Unconditional (not flag-gated): recording is observability, not behavior.
    """
    global _last_hard_cap_ts, _state_capped
    try:
        if not is_hard_cap_error(exc_or_str):
            return False
        with _lock:
            _last_hard_cap_ts = time.time()
            if not _state_capped:
                _state_capped = True
                try:
                    print(f"[ai-health] HARD CAP detected — AI model calls are "
                          f"failing with a quota/spend-cap signature: "
                          f"{str(exc_or_str)[:200]}")
                except Exception:
                    pass
        return True
    except Exception:
        return False


def is_hard_capped(ttl_seconds: int = DEFAULT_TTL_SECONDS) -> bool:
    """True when a hard-cap error was recorded within the last ttl_seconds.
    The TTL means the process periodically re-probes the API after an
    apparent recovery instead of staying browned-out forever."""
    global _state_capped
    try:
        with _lock:
            ts = _last_hard_cap_ts
            capped = bool(ts) and (time.time() - ts) < ttl_seconds
            if _state_capped and not capped:
                _state_capped = False
                try:
                    print("[ai-health] hard-cap TTL expired — treating the AI "
                          "as recovered (next model call re-probes)")
                except Exception:
                    pass
            return capped
    except Exception:
        return False


def reset_for_tests() -> None:
    """Test hook: clear the recorded state so tests are order-independent."""
    global _last_hard_cap_ts, _state_capped
    with _lock:
        _last_hard_cap_ts = 0.0
        _state_capped = False
