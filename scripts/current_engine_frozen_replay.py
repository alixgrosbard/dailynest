"""No-send replay wrapper for the existing Digest 2.0 engine.

This module deliberately has no corpus discovery or live mailbox access. The
caller supplies frozen email records, an isolated database, and (for a dry
run) a parsed writer result. A real provider client may be supplied only by an
explicitly authorized diagnostic invocation.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from time import monotonic


def run_replay(*, db, user_id, emails, output, as_of, remember_override="",
               parsed=None, client=None, model=None, max_provider_calls=1,
               provider_timeout=120):
    """Run current-engine rendering in an isolated, delivery-forbidden lane."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    snapshot = output / "source-snapshots.json"
    snapshot.write_text(json.dumps(emails, indent=2, sort_keys=True, default=str) + "\n")
    old_db = os.environ.get("DATABASE_PATH")
    calls = 0
    started = monotonic()
    from delivery_guard import forbid_delivery
    from oneshot_digest import render_oneshot_html, run_oneshot_digest
    try:
        with forbid_delivery():
            # The engine itself owns the model call. This wrapper only counts
            # calls and bounds wall-clock time around that normal seam.
            if client is not None:
                class _Bounded:
                    def __init__(self, inner):
                        self.inner = inner
                        self.calls = 0
                        self.limit = max_provider_calls
                        self.timeout = provider_timeout
                        self.started = started
                    class _Messages:
                        def __init__(self, owner): self.owner = owner
                        def create(self, **kwargs):
                            if self.owner.calls >= self.owner.limit:
                                raise RuntimeError("provider call limit exceeded")
                            if monotonic() - self.owner.started > self.owner.timeout:
                                raise TimeoutError("provider timeout exceeded")
                            self.owner.calls += 1
                            return self.owner.inner.messages.create(**kwargs)
                    @property
                    def messages(self): return self._Messages(self)
                bounded = _Bounded(client)
            else:
                bounded = None
            result = run_oneshot_digest(
                db, user_id, emails=emails, persist=False, as_of=as_of,
                remember_override=remember_override, parsed=parsed,
                client=bounded, model=model, check=False,
                strict_shadow=True)
            if result.get("error"):
                raise RuntimeError(result["error"])
            html, text, subject = render_oneshot_html(
                db, user_id, result, now=as_of, strict_shadow=True)
    finally:
        if old_db is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = old_db
    (output / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True, default=str) + "\n")
    (output / "letter.html").write_text(html, encoding="utf-8")
    (output / "letter.txt").write_text(text, encoding="utf-8")
    (output / "provider.json").write_text(json.dumps({
        "calls": getattr(bounded, "calls", 0) if client is not None else 0,
        "max_calls": max_provider_calls, "timeout_seconds": provider_timeout,
        "subject": subject, "persist": False, "delivery_forbidden": True,
    }, indent=2, sort_keys=True) + "\n")
    return result
