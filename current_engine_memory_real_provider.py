"""Private, bounded Grok relay for the current-engine memory comparison.

The normal replay owns the writer, normalizer, SQLite coordinator and
renderer.  This module only supplies an Anthropic-shaped ``messages.create``
client.  A real run starts a tiny stdlib-only child before the replay's
deny-all boundary.  Tests inject a transport at the same wire boundary.

This is deliberately not production provider routing.  It is a no-send,
task-owned diagnostic adapter and never imports application or database code
in the relay child.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import selectors
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace as dataclass_replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable


XAI_ENDPOINT = "https://api.x.ai/v1/messages"
DEFAULT_MODEL = "grok-4.6"
MAX_RELAY_OUTPUT_TOKENS = 16000
MAX_RELAY_REQUEST_TIMEOUT_SECONDS = 600.0
MAX_OVERALL_DEADLINE_SECONDS = 1800.0
MAX_PIPE_BYTES = 8 * 1024 * 1024
_ALLOWED_PROVIDER_KEYS = frozenset({
    "model", "max_tokens", "messages", "system", "thinking", "metadata",
    "reasoning_effort",
})
_ALLOWED_EXTRA_HEADERS = frozenset({"x-grok-conv-id"})
_RESERVED_EXTRA_BODY_KEYS = frozenset({
    "model", "max_tokens", "messages", "tools", "stream",
})
_ALLOWED_REASONING_EFFORTS = frozenset({"low", "medium", "high"})


class RelayHTTPError(RuntimeError):
    """The request was unsafe or the official endpoint rejected it."""


class ProviderBudgetError(RuntimeError):
    """A provider safety ceiling was reached before a wire attempt."""


class MalformedProviderResponse(RuntimeError):
    """The provider response could not reach the normal parser safely."""


class RecordedBaselineMismatch(RuntimeError):
    """A saved baseline cannot be used with the current writer request."""


def _safe_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProviderBudgetError(f"{label} must be a non-negative integer")
    return value


def validate_arm_output_token_limits(limits, mapping=None):
    """Return per-arm output ceilings without changing other ceilings."""
    if mapping is None:
        return {"baseline": limits.max_output_tokens_total,
                "memory": limits.max_output_tokens_total}
    if not isinstance(mapping, dict):
        raise ValueError("arm output limits must be a mapping")
    if set(mapping) != {"baseline", "memory"}:
        raise ValueError("arm output limits must name baseline and memory")
    values = {}
    for arm, value in mapping.items():
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError("arm output limits must be positive integers")
        if value > limits.max_output_tokens_total * 2:
            raise ValueError("arm output limit exceeds aggregate ceiling")
        values[arm] = value
    if sum(values.values()) > limits.max_output_tokens_total * 2:
        raise ValueError("arm output limits exceed aggregate ceiling")
    return values


@dataclass(frozen=True)
class GrokProviderLimits:
    max_wire_attempts: int = 12
    max_output_tokens_per_attempt: int = MAX_RELAY_OUTPUT_TOKENS
    max_output_tokens_total: int = 32768
    max_input_chars_total: int = 1_000_000
    request_timeout_seconds: float = 90.0
    overall_deadline_seconds: float = 600.0

    def __post_init__(self):
        if self.max_wire_attempts <= 0:
            raise ValueError("max_wire_attempts must be positive")
        if self.max_output_tokens_per_attempt <= 0:
            raise ValueError("max_output_tokens_per_attempt must be positive")
        if self.max_output_tokens_total <= 0:
            raise ValueError("max_output_tokens_total must be positive")
        if self.max_input_chars_total <= 0:
            raise ValueError("max_input_chars_total must be positive")
        for label, value, maximum in (
                ("request timeout", self.request_timeout_seconds,
                 MAX_RELAY_REQUEST_TIMEOUT_SECONDS),
                ("overall deadline", self.overall_deadline_seconds,
                 MAX_OVERALL_DEADLINE_SECONDS)):
            if (isinstance(value, bool) or
                    not isinstance(value, (int, float)) or
                    not math.isfinite(float(value)) or value <= 0):
                raise ValueError(f"{label} must be finite and positive")
            if value > maximum:
                raise ValueError(f"{label} exceeds bounded ceiling")


class ComparisonBudget:
    """One hard budget shared by the two independently metered arms."""

    def __init__(self, arm_limits: GrokProviderLimits, *,
                 clock: Callable[[], float] = time.monotonic,
                 comparison_deadline_seconds=None):
        self.arm_limits = arm_limits
        self.clock = clock
        self.max_wire_attempts = arm_limits.max_wire_attempts * 2
        self.max_output_tokens_total = arm_limits.max_output_tokens_total * 2
        self.max_input_chars_total = arm_limits.max_input_chars_total * 2
        deadline = (arm_limits.overall_deadline_seconds
                    if comparison_deadline_seconds is None
                    else comparison_deadline_seconds)
        if (isinstance(deadline, bool) or
                not isinstance(deadline, (int, float)) or
                not math.isfinite(float(deadline)) or deadline <= 0 or
                deadline > MAX_OVERALL_DEADLINE_SECONDS):
            raise ValueError("comparison deadline exceeds bounded ceiling")
        self.comparison_deadline_seconds = float(deadline)
        self.limits = SimpleNamespace(
            max_wire_attempts=self.max_wire_attempts,
            max_output_tokens_total=self.max_output_tokens_total,
            max_input_chars_total=self.max_input_chars_total,
            overall_deadline_seconds=self.comparison_deadline_seconds)
        self.started_at = None
        self.wire_attempts = 0
        self.requested_output_tokens = 0
        self.input_chars = 0
        self.incomplete_reasons: list[str] = []
        self.transport_unavailable = False

    @property
    def elapsed(self):
        return 0.0 if self.started_at is None else self.clock() - self.started_at

    def start(self):
        if self.started_at is None:
            self.started_at = self.clock()

    def reserve(self, *, arm, requested_output_tokens, input_chars):
        self.start()
        if self.elapsed >= self.comparison_deadline_seconds:
            reason = "comparison_deadline"
            if reason not in self.incomplete_reasons:
                self.incomplete_reasons.append(reason)
            raise ProviderBudgetError(
                f"{arm}: comparison-wide deadline exhausted")
        if self.wire_attempts >= self.max_wire_attempts:
            reason = "comparison_wire_attempt_budget"
            if reason not in self.incomplete_reasons:
                self.incomplete_reasons.append(reason)
            raise ProviderBudgetError(
                f"{arm}: comparison-wide wire attempt budget exhausted")
        if self.input_chars + input_chars > self.max_input_chars_total:
            reason = "comparison_input_character_budget"
            if reason not in self.incomplete_reasons:
                self.incomplete_reasons.append(reason)
            raise ProviderBudgetError(
                f"{arm}: comparison-wide input character budget exhausted")
        if (self.requested_output_tokens + requested_output_tokens
                > self.max_output_tokens_total):
            reason = "comparison_output_token_budget"
            if reason not in self.incomplete_reasons:
                self.incomplete_reasons.append(reason)
            raise ProviderBudgetError(
                f"{arm}: comparison-wide output token budget exhausted")
        self.wire_attempts += 1
        self.requested_output_tokens += requested_output_tokens
        self.input_chars += input_chars

    def release(self, *, requested_output_tokens, input_chars):
        """Undo a reservation that expired before the wire was reached."""
        self.wire_attempts -= 1
        self.requested_output_tokens -= requested_output_tokens
        self.input_chars -= input_chars

    def mark_deadline_expired(self):
        if self.elapsed >= self.comparison_deadline_seconds:
            if "comparison_deadline" not in self.incomplete_reasons:
                self.incomplete_reasons.append("comparison_deadline")

    def mark_transport_unavailable(self, reason):
        self.transport_unavailable = True
        if reason not in self.incomplete_reasons:
            self.incomplete_reasons.append(reason)
        if "transport_unavailable" not in self.incomplete_reasons:
            self.incomplete_reasons.append("transport_unavailable")

    def snapshot(self):
        return {
            "wire_attempts": self.wire_attempts,
            "requested_output_tokens": self.requested_output_tokens,
            "input_chars": self.input_chars,
            "configured_ceilings": {
                "max_wire_attempts": self.max_wire_attempts,
                "max_output_tokens_total": self.max_output_tokens_total,
                "max_input_chars_total": self.max_input_chars_total,
                "comparison_deadline_seconds": self.comparison_deadline_seconds,
            },
            "elapsed_budget_state": {
                "started": self.started_at is not None,
                "elapsed_seconds": self.elapsed,
                "deadline_seconds": self.comparison_deadline_seconds,
                "deadline_exhausted": self.elapsed >= self.comparison_deadline_seconds,
            },
            "incomplete_reasons": list(self.incomplete_reasons),
            "transport_unavailable": self.transport_unavailable,
        }


class _TransportState:
    def __init__(self):
        self.unavailable = False
        self.reason = None


class _Budget:
    def __init__(self, limits: GrokProviderLimits, *, arm,
                 comparison: ComparisonBudget,
                 clock: Callable[[], float] = time.monotonic):
        self.limits = limits
        self.arm = arm
        self.comparison = comparison
        self.clock = clock
        self.started_at = None
        self.wire_attempts = 0
        self.requested_output_tokens = 0
        self.input_chars = 0
        self.incomplete_reasons: list[str] = []

    @property
    def elapsed(self):
        return 0.0 if self.started_at is None else self.clock() - self.started_at

    def deadline_reasons(self):
        reasons = []
        if self.elapsed >= self.limits.overall_deadline_seconds:
            reasons.append("arm_deadline")
        if self.comparison.elapsed >= self.comparison.comparison_deadline_seconds:
            reasons.append("comparison_deadline")
        return reasons

    def mark_deadline_expired(self):
        for reason in self.deadline_reasons():
            if reason not in self.incomplete_reasons:
                self.incomplete_reasons.append(reason)

    @property
    def remaining_output_tokens(self):
        return max(0, self.limits.max_output_tokens_total -
                   self.requested_output_tokens)

    def _fail(self, reason, message):
        if reason not in self.incomplete_reasons:
            self.incomplete_reasons.append(reason)
        raise ProviderBudgetError(f"{self.arm}: {message}")

    def reserve(self, request: dict) -> dict:
        if self.started_at is None:
            self.started_at = self.clock()
        if self.elapsed >= self.limits.overall_deadline_seconds:
            self._fail("arm_deadline", "arm-local provider deadline exhausted")
        if self.wire_attempts >= self.limits.max_wire_attempts:
            self._fail("wire_attempt_budget", "wire attempt budget exhausted")
        try:
            requested = _safe_int(request.get("max_tokens"), "max_tokens")
        except ProviderBudgetError as exc:
            raise ProviderBudgetError(f"{self.arm}: {exc}") from exc
        if requested <= 0:
            self._fail("invalid_max_tokens", "max_tokens must be positive")
        requested = min(requested, self.limits.max_output_tokens_per_attempt)
        input_chars = _input_chars(request)
        if self.input_chars + input_chars > self.limits.max_input_chars_total:
            self._fail("input_character_budget", "input character budget exhausted")
        remaining = self.limits.max_output_tokens_total - self.requested_output_tokens
        if remaining <= 0:
            self._fail("output_token_budget", "cumulative output token budget exhausted")
        if requested > remaining:
            requested = remaining
        remaining_arm = self.limits.overall_deadline_seconds - self.elapsed
        remaining_comparison = (
            self.comparison.comparison_deadline_seconds -
            self.comparison.elapsed)
        if remaining_arm <= 0:
            self._fail("arm_deadline", "arm-local provider deadline exhausted")
        if remaining_comparison <= 0:
            self.comparison.mark_deadline_expired()
            self._fail("comparison_deadline", "comparison-wide deadline exhausted")
        try:
            self.comparison.reserve(
                arm=self.arm, requested_output_tokens=requested,
                input_chars=input_chars)
        except ProviderBudgetError:
            for reason in self.comparison.incomplete_reasons:
                if reason not in self.incomplete_reasons:
                    self.incomplete_reasons.append(reason)
            raise
        remaining_arm = self.limits.overall_deadline_seconds - self.elapsed
        remaining_comparison = (
            self.comparison.comparison_deadline_seconds -
            self.comparison.elapsed)
        if remaining_arm <= 0 or remaining_comparison <= 0:
            self.comparison.release(
                requested_output_tokens=requested, input_chars=input_chars)
            self.mark_deadline_expired()
            self.comparison.mark_deadline_expired()
            if remaining_arm <= 0:
                self._fail("arm_deadline", "arm-local provider deadline exhausted")
            self._fail("comparison_deadline", "comparison-wide deadline exhausted")
        timeout = min(float(self.limits.request_timeout_seconds),
                      remaining_arm, remaining_comparison)
        outgoing = dict(request)
        outgoing["max_tokens"] = requested
        outgoing["_timeout_seconds"] = timeout
        # This increment is intentionally immediately before transport.  Any
        # SDK/application retry enters this same seam and shares the budget.
        self.wire_attempts += 1
        self.requested_output_tokens += requested
        self.input_chars += input_chars
        return outgoing

    def snapshot(self):
        return {
            "arm": self.arm,
            "wire_attempts": self.wire_attempts,
            "requested_output_tokens": self.requested_output_tokens,
            "input_chars": self.input_chars,
            "configured_ceilings": {
                "max_wire_attempts": self.limits.max_wire_attempts,
                "max_output_tokens_per_attempt": self.limits.max_output_tokens_per_attempt,
                "max_output_tokens_total": self.limits.max_output_tokens_total,
                "max_input_chars_total": self.limits.max_input_chars_total,
                "request_timeout_seconds": self.limits.request_timeout_seconds,
                "overall_deadline_seconds": self.limits.overall_deadline_seconds,
            },
            "elapsed_budget_state": {
                "started": self.started_at is not None,
                "elapsed_seconds": self.elapsed,
                "deadline_seconds": self.limits.overall_deadline_seconds,
                "deadline_exhausted": self.elapsed >= self.limits.overall_deadline_seconds,
            },
            "incomplete_reasons": list(self.incomplete_reasons),
        }


def _input_chars(value) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(_input_chars(k) + _input_chars(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return sum(_input_chars(v) for v in value)
    return 0


def validate_xai_endpoint(url: str = XAI_ENDPOINT) -> str:
    if url != XAI_ENDPOINT:
        raise RelayHTTPError("only the official xAI endpoint is allowed")
    return url


def _relay_timeout(value):
    """Bound a parent-provided per-request timeout for the child wire call."""
    if value is None:
        return 90.0
    if isinstance(value, bool):
        raise RelayHTTPError("relay timeout is invalid")
    try:
        timeout = float(value)
    except (TypeError, ValueError) as exc:
        raise RelayHTTPError("relay timeout is invalid") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise RelayHTTPError("relay timeout is invalid")
    if timeout > MAX_RELAY_REQUEST_TIMEOUT_SECONDS:
        raise RelayHTTPError("relay timeout exceeds bounded ceiling")
    return timeout


def _validate_effective_payload(request, approved_model=None,
                                max_tokens_ceiling=None):
    """Validate the final Anthropic-compatible JSON body before the wire."""
    if not isinstance(request, dict):
        raise RelayHTTPError("provider request must be an object")
    if "tools" in request:
        raise RelayHTTPError("tools are not allowed in the Grok relay")
    extra_headers = request.get("extra_headers", {})
    if not isinstance(extra_headers, dict):
        raise RelayHTTPError("provider headers must be an object")
    if any(str(name).casefold() not in _ALLOWED_EXTRA_HEADERS
           for name in extra_headers):
        raise RelayHTTPError("provider header is not allowlisted")
    extra_body = request.get("extra_body", {})
    if not isinstance(extra_body, dict):
        raise RelayHTTPError("extra provider body must be an object")
    reserved = _RESERVED_EXTRA_BODY_KEYS.intersection(extra_body)
    if reserved:
        if "tools" in reserved:
            raise RelayHTTPError("tools are not allowed in extra provider body")
        raise RelayHTTPError("extra provider body contains reserved keys")
    effective = {key: value for key, value in request.items()
                 if key not in {"extra_headers", "extra_body", "base_url",
                                "endpoint", "timeout_seconds"}}
    effective.update(extra_body)
    unknown = set(effective) - _ALLOWED_PROVIDER_KEYS
    if unknown:
        raise RelayHTTPError("provider body field is not allowlisted")
    model = effective.get("model")
    if approved_model is not None and model != approved_model:
        raise RelayHTTPError("relay request model was not approved")
    if not isinstance(model, str) or not model.startswith("grok-"):
        raise RelayHTTPError("relay request model was not approved")
    if not isinstance(effective.get("messages"), list):
        raise RelayHTTPError("messages must be a list")
    if ("reasoning_effort" in effective and
            effective["reasoning_effort"] not in _ALLOWED_REASONING_EFFORTS):
        raise RelayHTTPError("reasoning effort is not allowlisted")
    max_tokens = effective.get("max_tokens")
    if (isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or
            max_tokens <= 0 or
            (max_tokens_ceiling is not None and
             max_tokens > max_tokens_ceiling)):
        raise RelayHTTPError("provider output token ceiling exceeded")
    return effective


def _redact(value, secrets=()):
    if isinstance(value, str):
        out = value
        for secret in secrets:
            if secret:
                out = out.replace(secret, "[REDACTED]")
        return out
    if isinstance(value, dict):
        return {str(k): _redact(v, secrets) for k, v in value.items()
                if str(k).casefold() not in {"authorization", "api_key", "xai_api_key"}}
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    return value


def _json_response(value, secrets=()):
    if not isinstance(value, dict):
        raise MalformedProviderResponse("provider response was not an object")
    content = value.get("content")
    if not isinstance(content, list) or not content:
        raise MalformedProviderResponse("provider response content was malformed")
    if not any(isinstance(block, dict) and isinstance(block.get("text"), str)
               for block in content):
        raise MalformedProviderResponse("provider response had no text block")
    usage = value.get("usage")
    blocks = [SimpleNamespace(**block) if isinstance(block, dict)
              else block for block in content]
    usage_obj = (SimpleNamespace(**usage) if isinstance(usage, dict) else usage)
    response = SimpleNamespace(content=blocks, usage=usage_obj)
    response._relay_raw = _redact(value, secrets)
    return response


_SHARED_STATE_MARKER = (
    "SHARED STATE (exact stored IDs; cite current source evidence for any "
    "proposed update):\n")
_SHARED_STATE_ROW_KEYS = frozenset({
    "canceled", "child", "date", "item_id", "kind",
    "linked_event_id", "revision", "source_timestamp", "title",
})
_UUID_PATTERN = re.compile(
    r"(?<![0-9a-fA-F-])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9a-fA-F-])")


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      allow_nan=False, separators=(",", ":"))


def _shared_state_parts(content):
    """Recognize only the known day-two five-row writer prompt shape."""
    if not isinstance(content, str) or content.count(_SHARED_STATE_MARKER) != 1:
        return None
    before, tail = content.split(_SHARED_STATE_MARKER)
    if "\n" not in tail:
        return None
    row_line, after = tail.split("\n", 1)
    try:
        rows = json.loads(row_line)
    except (TypeError, ValueError):
        return None
    if (not isinstance(rows, list) or len(rows) != 5 or
            any(not isinstance(row, dict) or
                set(row) not in (_SHARED_STATE_ROW_KEYS,
                                 _SHARED_STATE_ROW_KEYS | {"end_time"})
                for row in rows) or
            row_line != json.dumps(rows, sort_keys=True, default=str)):
        return None
    return before, rows, after


def _stable_state_rows(rows):
    by_key = {}
    ids = set()
    for row in rows:
        item_id = row["item_id"]
        if not isinstance(item_id, str):
            return None
        try:
            if str(uuid.UUID(item_id)) != item_id:
                return None
        except ValueError:
            return None
        if item_id in ids:
            return None
        ids.add(item_id)
        stable = {key: value for key, value in row.items()
                  if key not in {"item_id", "linked_event_id"}}
        key = _canonical_json(stable)
        if key in by_key:
            return None
        by_key[key] = row
    return by_key


def _normalize_state_prompt(content, id_map):
    normalized = _UUID_PATTERN.sub(
        lambda match: id_map.get(match.group(), match.group()), content)
    parsed = _shared_state_parts(normalized)
    if parsed is None:
        return None
    before, rows, after = parsed
    rows.sort(key=_canonical_json)
    return (before + _SHARED_STATE_MARKER +
            json.dumps(rows, sort_keys=True, default=str) + "\n" + after)


def _recorded_day_two_id_map(saved, current):
    """Validate the saved request and map regenerated stored IDs."""
    if (_canonical_json(saved.get("system")) !=
            _canonical_json(current.get("system"))):
        return None
    old_messages = saved.get("messages")
    new_messages = current.get("messages")
    if (not isinstance(old_messages, list) or len(old_messages) != 1 or
            not isinstance(new_messages, list) or len(new_messages) != 1 or
            not isinstance(old_messages[0], dict) or
            not isinstance(new_messages[0], dict)):
        return None
    old_message = old_messages[0]
    new_message = new_messages[0]
    if (_canonical_json({key: value for key, value in old_message.items()
                         if key != "content"}) !=
            _canonical_json({key: value for key, value in new_message.items()
                             if key != "content"})):
        return None
    old_content = old_message.get("content")
    new_content = new_message.get("content")
    old_parts = _shared_state_parts(old_content)
    new_parts = _shared_state_parts(new_content)
    if old_parts is None or new_parts is None:
        return None
    old_rows = _stable_state_rows(old_parts[1])
    new_rows = _stable_state_rows(new_parts[1])
    if old_rows is None or new_rows is None or set(old_rows) != set(new_rows):
        return None
    old_map = {}
    new_map = {}
    for index, key in enumerate(sorted(old_rows)):
        token = f"<recorded-state-item-{index}>"
        old_map[old_rows[key]["item_id"]] = token
        new_map[new_rows[key]["item_id"]] = token
    old_normalized = _normalize_state_prompt(old_content, old_map)
    new_normalized = _normalize_state_prompt(new_content, new_map)
    if old_normalized is None or new_normalized is None:
        return None
    old_lines = old_normalized.splitlines(keepends=True)
    new_lines = new_normalized.splitlines(keepends=True)
    if len(old_lines) != len(new_lines):
        return None
    old_to_new = {}
    new_to_old = {}
    state_line = next(
        (index for index, line in enumerate(old_lines)
         if line == _SHARED_STATE_MARKER), None)
    if state_line is None:
        return None
    for index, (old_line, new_line) in enumerate(zip(old_lines, new_lines)):
        if old_line == new_line:
            continue
        # The replay writes fresh IDs for saved reminders. Only one UUID may
        # differ on a line, and all surrounding source words must be exact.
        if index <= state_line + 1:
            return None
        old_ids = _UUID_PATTERN.findall(old_line)
        new_ids = _UUID_PATTERN.findall(new_line)
        if len(old_ids) != 1 or len(new_ids) != 1:
            return None
        old_id, new_id = old_ids[0], new_ids[0]
        if (_UUID_PATTERN.sub("<recorded-reminder-id>", old_line) !=
                _UUID_PATTERN.sub("<recorded-reminder-id>", new_line)):
            return None
        if (old_to_new.setdefault(old_id, new_id) != new_id or
                new_to_old.setdefault(new_id, old_id) != old_id):
            return None
    replacements = {
        old_rows[key]["item_id"]: new_rows[key]["item_id"]
        for key in old_rows
    }
    if any(old_id in replacements and replacements[old_id] != new_id
           for old_id, new_id in old_to_new.items()):
        return None
    replacements.update(old_to_new)
    return replacements


def _remap_recorded_ids(value, replacements):
    if isinstance(value, str):
        return _UUID_PATTERN.sub(
            lambda match: replacements.get(match.group(), match.group()), value)
    if isinstance(value, list):
        return [_remap_recorded_ids(item, replacements) for item in value]
    if isinstance(value, dict):
        return {key: _remap_recorded_ids(item, replacements)
                for key, item in value.items()}
    return value

class RelayMessagesClient:
    """Small Anthropic-shaped client backed by a callable wire transport."""

    def __init__(self, *, transport: Callable[[dict], dict], limits=None,
                 api_key=None, clock=time.monotonic, model=None,
                 arm="unassigned", comparison=None, transport_state=None):
        if not callable(transport):
            raise TypeError("transport must be callable")
        self._transport = transport
        self.messages = self
        self.limits = limits or GrokProviderLimits()
        self.arm = arm
        self.comparison = comparison or ComparisonBudget(self.limits, clock=clock)
        self.budget = _Budget(self.limits, arm=arm, comparison=self.comparison,
                              clock=clock)
        self._api_key = api_key or ""
        self._approved_model = model
        self.calls = []
        self.raw_responses = []
        # Redacted copies of what the writer was actually asked, so a
        # graded run can say whether a missing fact ever reached the writer.
        self.requests = []
        self._lock = threading.Lock()
        self._transport_state = transport_state or _TransportState()

    def _mark_transport_unavailable(self, reason):
        self._transport_state.unavailable = True
        self._transport_state.reason = reason
        self.comparison.mark_transport_unavailable(reason)
        if reason not in self.budget.incomplete_reasons:
            self.budget.incomplete_reasons.append(reason)
        if "transport_unavailable" not in self.budget.incomplete_reasons:
            self.budget.incomplete_reasons.append("transport_unavailable")

    def create(self, **kwargs):
        with self._lock:
            request = dict(kwargs)
            if (self._transport_state.unavailable or
                    self.comparison.transport_unavailable):
                if "transport_unavailable" not in self.budget.incomplete_reasons:
                    self.budget.incomplete_reasons.append("transport_unavailable")
                raise ProviderBudgetError(
                    f"{self.arm}: global transport unavailable")
            validate_xai_endpoint(request.pop("base_url", XAI_ENDPOINT))
            if "redirect" in request or "url" in request:
                raise RelayHTTPError("arbitrary relay destinations are not allowed")
            request.pop("temperature", None)
            _validate_effective_payload(request, self._approved_model)
            outgoing = self.budget.reserve(request)
            timeout = outgoing.pop("_timeout_seconds")
            call_meta = {
                "attempt": self.budget.wire_attempts,
                "model": outgoing.get("model"),
                "max_tokens": outgoing.get("max_tokens"),
                "input_chars": _input_chars(request),
                "request_hash": _request_hash(request),
                "usage": None,
                "outcome": "attempted",
            }
            self.calls.append(call_meta)
            self.requests.append({
                "attempt": call_meta["attempt"],
                "request_hash": call_meta["request_hash"],
                "system": _redact(request.get("system"), (self._api_key,)),
                "messages": _redact(request.get("messages"), (self._api_key,)),
            })
            try:
                raw = self._transport(dict(outgoing, endpoint=XAI_ENDPOINT,
                                           timeout_seconds=timeout))
            except TimeoutError:
                self._mark_transport_unavailable("timeout")
                call_meta["outcome"] = "timeout"
                raise
            except RelayHTTPError:
                self._mark_transport_unavailable("transport_error")
                call_meta["outcome"] = "transport_error"
                raise
            except Exception:
                self._mark_transport_unavailable("transport_error")
                call_meta["outcome"] = "transport_error"
                raise
            if self.budget.deadline_reasons():
                self.budget.mark_deadline_expired()
                self.comparison.mark_deadline_expired()
                self._mark_transport_unavailable("timeout")
                call_meta["outcome"] = "timeout"
                raise TimeoutError(
                    f"{self.arm}: provider response arrived after deadline")
            try:
                response = _json_response(raw, (self._api_key,))
            except MalformedProviderResponse:
                self.budget.incomplete_reasons.append("malformed_provider_response")
                call_meta["outcome"] = "malformed_provider_response"
                raise
            safe_raw = _redact(raw, (self._api_key,))
            self.raw_responses.append(safe_raw)
            usage = raw.get("usage") if isinstance(raw, dict) else None
            call_meta["usage"] = _redact(usage, (self._api_key,))
            stop_reason = raw.get("stop_reason") or raw.get("stopReason")
            if stop_reason in {"max_tokens", "length"}:
                self.budget.incomplete_reasons.append("truncated")
                call_meta["outcome"] = "truncated"
                raise MalformedProviderResponse(
                    "provider response truncated at output token limit")
            call_meta["outcome"] = "ok"
            return response


class RecordedBaselineClient:
    """Replay caller-held baseline responses without touching the provider."""

    def __init__(self, records):
        if not isinstance(records, list) or not records:
            raise ValueError("recorded baseline must be a non-empty list")
        self._records = []
        for record in records:
            if not isinstance(record, dict) or set(record) != {
                    "system", "messages", "raw_response"}:
                raise ValueError("recorded baseline entry has invalid fields")
            if not isinstance(record["messages"], list):
                raise ValueError("recorded baseline messages must be a list")
            try:
                saved = json.loads(json.dumps(record, allow_nan=False))
                _json_response(saved["raw_response"])
            except (TypeError, ValueError, MalformedProviderResponse) as exc:
                raise ValueError("recorded baseline entry is invalid") from exc
            raw = saved["raw_response"]
            if raw.get("stop_reason") in {"max_tokens", "length"} or raw.get(
                    "stopReason") in {"max_tokens", "length"}:
                raise ValueError("recorded baseline response was truncated")
            self._records.append(saved)
        self.messages = self
        # The replay harness uses calls to report real provider attempts.
        self.calls = []
        self.matched_count = 0
        self.mismatch = False

    def create(self, **kwargs):
        index = self.matched_count
        try:
            current = json.dumps(
                {"system": kwargs.get("system"),
                 "messages": kwargs.get("messages")},
                sort_keys=True, ensure_ascii=False, allow_nan=False)
            saved = json.dumps(
                {"system": self._records[index]["system"],
                 "messages": self._records[index]["messages"]},
                sort_keys=True, ensure_ascii=False, allow_nan=False)
        except (IndexError, TypeError, ValueError):
            current = None
            saved = "invalid"
        matched = current == saved
        replacements = {}
        if not matched and index == 1 and index < len(self._records):
            try:
                replacements = _recorded_day_two_id_map(
                    self._records[index], kwargs)
                matched = replacements is not None
            except (TypeError, ValueError):
                matched = False
        if not matched:
            self.mismatch = True
            raise RecordedBaselineMismatch(
                "current baseline request differs from saved baseline")
        self.matched_count += 1
        return _json_response(_remap_recorded_ids(
            self._records[index]["raw_response"], replacements))

    def require_complete(self, baseline):
        if self.mismatch or self.matched_count != len(self._records):
            raise RecordedBaselineMismatch(
                "saved baseline requests did not match the current run")
        if any(day.get("evidence", {}).get("writer_failure_kind")
               for day in baseline.get("days", {}).values()):
            raise RecordedBaselineMismatch(
                "recorded baseline did not complete; memory arm was not started")


def _request_hash(request):
    encoded = json.dumps(request, sort_keys=True, ensure_ascii=False,
                         default=str, separators=(",", ":")).encode()
    import hashlib
    return hashlib.sha256(encoded).hexdigest()


class _PipeRelay:
    def __init__(self, process, timeout):
        self.process = process
        self.timeout = timeout
        self._lock = threading.Lock()

    def __call__(self, request):
        envelope = json.dumps({"request": request}, ensure_ascii=False,
                              separators=(",", ":")).encode() + b"\n"
        if len(envelope) > MAX_PIPE_BYTES:
            raise ProviderBudgetError("relay request pipe limit exceeded")
        with self._lock:
            try:
                if self.process.poll() is not None:
                    raise RelayHTTPError("Grok relay exited before response")
                timeout_value = request.get("timeout_seconds")
                if timeout_value is None and isinstance(request.get("request"), dict):
                    timeout_value = request["request"].get("timeout_seconds")
                timeout = float(timeout_value or self.timeout)
                deadline = time.monotonic() + timeout
                self._write(envelope, deadline)
                line = self._readline(deadline)
            except BaseException:
                _close_grok_relay_once(self.process)
                raise
        try:
            result = json.loads(line.decode("utf-8"))
            if not isinstance(result, dict) or result.get("ok") is not True:
                diagnostic = result.get("diagnostic") if isinstance(result, dict) else None
                category = (diagnostic.get("error_category")
                            if isinstance(diagnostic, dict) else None)
                status = (diagnostic.get("http_status")
                          if isinstance(diagnostic, dict) else None)
                allowed_categories = {"http", "network", "timeout",
                                      "request_rejected", "malformed_response",
                                      "internal"}
                if category not in allowed_categories:
                    raise RelayHTTPError("official xAI relay request failed")
                if (isinstance(status, int) and not isinstance(status, bool)
                        and 100 <= status <= 599):
                    raise RelayHTTPError(
                        f"official xAI relay request failed: {category} {status}")
                raise RelayHTTPError(
                    f"official xAI relay request failed: {category}")
            return result.get("response")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _close_grok_relay_once(self.process)
            raise MalformedProviderResponse("relay response was malformed") from exc
        except BaseException:
            _close_grok_relay_once(self.process)
            raise

    def _write(self, payload, deadline):
        fd = self.process.stdin.fileno()
        selector = selectors.DefaultSelector()
        try:
            os.set_blocking(fd, False)
            selector.register(fd, selectors.EVENT_WRITE)
            offset = 0
            while offset < len(payload):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("relay pipe write timed out")
                try:
                    offset += os.write(fd, payload[offset:offset + 65536])
                except BlockingIOError:
                    continue
        finally:
            try:
                os.set_blocking(fd, True)
            except OSError:
                pass
            selector.close()

    def _readline(self, deadline):
        fd = self.process.stdout.fileno()
        selector = selectors.DefaultSelector()
        data = bytearray()
        try:
            os.set_blocking(fd, False)
            selector.register(fd, selectors.EVENT_READ)
            while not data.endswith(b"\n"):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("relay pipe read timed out")
                try:
                    chunk = os.read(fd, min(65536, MAX_PIPE_BYTES - len(data)))
                except BlockingIOError:
                    continue
                if not chunk:
                    raise RelayHTTPError("Grok relay closed its output")
                data.extend(chunk)
                if len(data) > MAX_PIPE_BYTES:
                    raise RelayHTTPError("relay response pipe limit exceeded")
            return bytes(data)
        finally:
            try:
                os.set_blocking(fd, True)
            except OSError:
                pass
            selector.close()


def start_grok_relay(*, model=DEFAULT_MODEL, api_key=None, limits=None):
    key = (api_key or os.environ.get("XAI_API_KEY") or "").strip()
    if not key:
        raise RelayHTTPError("XAI_API_KEY is required only when starting the relay")
    validate_xai_endpoint(XAI_ENDPOINT)
    limits = limits or GrokProviderLimits()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "XAI_API_KEY": key,
        "XAI_MODEL": model,
        "XAI_ENDPOINT": XAI_ENDPOINT,
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "current_engine_memory_real_provider", "--relay"],
        cwd=str(Path(__file__).resolve().parent), env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        close_fds=True)
    pipe = _PipeRelay(process, limits.request_timeout_seconds)
    return process, pipe


def close_grok_relay(process, *, timeout=2.0):
    if process is None:
        return {"exited": True, "terminated": False}
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=timeout)
    for stream in (process.stdin, process.stdout, process.stderr):
        try:
            if stream:
                stream.close()
        except OSError:
            pass
    return {"exited": process.poll() is not None,
            "terminated": process.returncode not in (0, None)}


def _close_grok_relay_once(process):
    """Share one cached cleanup result between the pipe and runner owners."""
    if process is None:
        return {"exited": True, "terminated": False}
    cached = getattr(process, "_dailynest_cleanup_result", None)
    if cached is not None:
        return cached
    result = close_grok_relay(process)
    try:
        setattr(process, "_dailynest_cleanup_result", result)
    except (AttributeError, TypeError):
        pass
    return result


def validate_task_root(path: Path, *, temp_base=None) -> Path:
    root = Path(path).expanduser().resolve(strict=False)
    if temp_base is None:
        bases = {Path("/private/tmp").resolve(), Path("/tmp").resolve(),
                 Path(tempfile.gettempdir()).resolve()}
    else:
        bases = {Path(temp_base).expanduser().resolve(strict=False)}
    if root.parent not in bases or not root.name.startswith("dailynest-"):
        raise ValueError("task-owned temporary root required")
    return root


def _resolve_task_db(value, allowed_roots):
    if value is None:
        value = os.environ.get("DATABASE_PATH", "")
    if isinstance(value, os.PathLike):
        candidate = Path(value)
    elif isinstance(value, str) and value and not value.startswith("file:"):
        candidate = Path(value)
    else:
        raise ValueError("task-owned database path required")
    resolved = candidate.expanduser().resolve(strict=False)
    if (resolved.suffix != ".db" or
            not any(resolved.parent == root for root in allowed_roots)):
        raise ValueError("task-owned database path required")
    if candidate.exists() and candidate.resolve() != resolved:
        raise ValueError("task-owned database path symlink escape")
    return resolved


@contextmanager
def task_database_guard(allowed_roots):
    """Reject DB construction and direct SQLite access before touching disk."""
    roots = tuple(Path(root).expanduser().resolve(strict=False)
                  for root in allowed_roots)
    if not roots:
        raise ValueError("task-owned database root required")
    import database
    import sqlite3

    original_init = database.Database.__init__
    original_connect = sqlite3.connect

    def guarded_init(self, db_path=None):
        _resolve_task_db(db_path, roots)
        return original_init(self, db_path)

    def guarded_connect(database_path, *args, **kwargs):
        _resolve_task_db(database_path, roots)
        return original_connect(database_path, *args, **kwargs)

    database.Database.__init__ = guarded_init
    sqlite3.connect = guarded_connect
    try:
        yield
    finally:
        database.Database.__init__ = original_init
        sqlite3.connect = original_connect


def _validate_selected_sources(fixture):
    if not isinstance(fixture, dict):
        raise ValueError("fixture must be a dictionary")
    forbidden = {"expected_facts", "expected_checklist", "grading_checklist"}
    if forbidden.intersection(fixture):
        raise ValueError("expected-facts checklist cannot enter provider input")
    days = fixture.get("days")
    if not isinstance(days, list) or not days:
        raise ValueError("fixture days are required")
    selected = 0
    for day in days:
        if not isinstance(day, dict) or not isinstance(day.get("sources"), list):
            raise ValueError("selected source records must be explicit")
        for source in day["sources"]:
            if not isinstance(source, dict):
                raise ValueError("selected source record must be an object")
            required = ("gmail_id", "body", "subject", "sender")
            if any(not isinstance(source.get(key), str) or not source[key].strip()
                   for key in required):
                raise ValueError("selected source record is missing MIME fields")
            selected += 1
    if selected > 5:
        raise ValueError("comparison is limited to five selected source bodies")


def run_real_grok_comparison(fixture, *, task_root=None, model=DEFAULT_MODEL,
                             transport=None, limits=None, base_url="https://dailynest.io",
                             arm_output_tokens_total_by_arm=None,
                             recorded_baseline=None):
    """Run the approved two-arm private Grok comparison.

    ``transport`` is test-only injection at the provider wire boundary.  With
    no transport, the API key is read at call time only to start the relay and
    is never placed in the parent environment, call logs or artifacts.
    """
    if task_root is None:
        task_root = Path(tempfile.gettempdir()) / f"dailynest-5b-{os.urandom(8).hex()}"
    root = validate_task_root(task_root)
    if root.exists():
        raise ValueError("fresh task-owned temporary root required")
    _validate_selected_sources(fixture)
    if not isinstance(model, str) or not model.startswith("grok-"):
        raise ValueError("private comparison requires an approved Grok model")
    limits = limits or GrokProviderLimits()
    arm_output_limits = validate_arm_output_token_limits(
        limits, arm_output_tokens_total_by_arm)
    baseline_client = (RecordedBaselineClient(recorded_baseline)
                       if recorded_baseline is not None else None)
    transport_test = transport is not None
    process = None
    cleanup = {"exited": True, "terminated": False}
    if transport is None:
        process, transport = start_grok_relay(model=model, limits=limits)
    comparison = ComparisonBudget(limits)
    comparison.start()
    transport_state = _TransportState()
    clients = {
        arm: RelayMessagesClient(
            transport=transport,
            limits=dataclass_replace(
                limits, max_output_tokens_total=arm_output_limits[arm]),
            model=model, arm=arm,
            comparison=comparison, transport_state=transport_state)
        for arm in (("memory",) if baseline_client else ("baseline", "memory"))
    }
    if baseline_client is not None:
        clients["baseline"] = baseline_client
    aggregate_ceilings = comparison.snapshot()["configured_ceilings"]
    arm_ceilings = {
        arm: client.budget.snapshot()["configured_ceilings"]
        for arm, client in clients.items() if hasattr(client, "budget")
    }
    metadata = {
        "provider": "xai",
        "model": model,
        "endpoint": XAI_ENDPOINT,
        "request_timeout_seconds": limits.request_timeout_seconds,
        "overall_deadline_seconds": limits.overall_deadline_seconds,
        "max_wire_attempts": limits.max_wire_attempts,
        "max_output_tokens_per_attempt": limits.max_output_tokens_per_attempt,
        "max_output_tokens_total": limits.max_output_tokens_total,
        "arm_output_tokens_total_by_arm": arm_output_limits,
        "max_input_chars_total": limits.max_input_chars_total,
        "comparison_deadline_seconds": comparison.comparison_deadline_seconds,
        "arm_ceilings": arm_ceilings,
        "aggregate_ceilings": aggregate_ceilings,
        "budget_actor": "parent",
        "relay_wire_output_ceiling": MAX_RELAY_OUTPUT_TOKENS,
        "relay_wire_timeout_ceiling_seconds": MAX_RELAY_REQUEST_TIMEOUT_SECONDS,
        "credentials_in_parent_artifacts": False,
        "transport_test": transport_test,
        "transport_mode": "fake_transport" if transport_test else "relay_process",
        "baseline_source": ("recorded_prior_run" if baseline_client
                            else "same_run_provider"),
        "selected_source_count": sum(
            len(day.get("sources") or []) for day in fixture["days"]),
        "source_capture_accounting": fixture.get("captured_source_report"),
        "environment": {
            "ONESHOT_XAI_ENABLED": "1",
            "ONESHOT_XAI_MODEL": model,
        },
    }

    def factory(*, arm, **_kwargs):
        if arm not in clients:
            raise ValueError("provider client arm is not approved")
        return clients[arm]

    try:
        arm_roots = [root.with_name(root.name + suffix)
                     for suffix in ("-baseline", "-memory")]
        with task_database_guard(arm_roots):
            from current_engine_memory_replay import run_offline_replay
            result = run_offline_replay(
                fixture, task_root=root, model=model, base_url=base_url,
                _provider_client_factory=factory,
                _provider_mode=("recorded_baseline_real_grok_memory_rehearsal"
                                if baseline_client else "real_grok_private_rehearsal"),
                _provider_metadata=metadata, _portable_root=True,
                **({"_before_memory_arm": baseline_client.require_complete}
                   if baseline_client else {}))
    except (TimeoutError, ProviderBudgetError, RelayHTTPError,
            MalformedProviderResponse):
        raise
    finally:
        if process is not None:
            cleanup = _close_grok_relay_once(process)
    aggregate = comparison.snapshot()
    arm_reports = {
        arm: client.budget.snapshot() for arm, client in clients.items()
        if hasattr(client, "budget")
    }
    if baseline_client is not None:
        arm_reports["baseline"] = {
            "arm": "baseline", "source": "recorded_prior_run",
            "recorded_requests_matched": baseline_client.matched_count,
            "wire_attempts": 0, "requested_output_tokens": 0,
            "input_chars": 0, "incomplete_reasons": [],
        }
    incomplete_reasons_by_arm = {
        arm: list(report["incomplete_reasons"])
        for arm, report in arm_reports.items()
    }
    incomplete_reasons = list(dict.fromkeys(
        reason for client in clients.values() if hasattr(client, "budget")
        for reason in client.budget.incomplete_reasons))
    incomplete_reasons.extend(
        reason for reason in aggregate["incomplete_reasons"]
        if reason not in incomplete_reasons)
    usage = {"input_tokens": 0, "output_tokens": 0}
    for client in clients.values():
        for call in client.calls:
            call_usage = call.get("usage")
            if isinstance(call_usage, dict):
                for key in usage:
                    value = call_usage.get(key)
                    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                        usage[key] += value
    result["provider"] = {
        "provider": "xai",
        "model": model,
        "endpoint": XAI_ENDPOINT,
        "wire_attempts": aggregate["wire_attempts"],
        "requested_output_tokens": aggregate["requested_output_tokens"],
        "input_chars": aggregate["input_chars"],
        "usage": usage,
        "incomplete_reasons": incomplete_reasons,
        "incomplete_reasons_by_arm": incomplete_reasons_by_arm,
        "arms": arm_reports,
        "aggregate": aggregate,
        "relay_cleanup": cleanup,
        "credentials_in_parent_artifacts": False,
        "budget_actor": "parent",
        "relay_wire_output_ceiling": MAX_RELAY_OUTPUT_TOKENS,
        "relay_wire_timeout_ceiling_seconds": MAX_RELAY_REQUEST_TIMEOUT_SECONDS,
        "transport_test": transport_test,
        "transport_mode": "fake_transport" if transport_test else "relay_process",
        "baseline_source": ("recorded_prior_run" if baseline_client
                            else "same_run_provider"),
        "same_run_paired_comparison": baseline_client is None,
        "provider_attempted": bool(aggregate["wire_attempts"] and not transport_test),
    }
    if incomplete_reasons:
        result["incomplete_reasons"] = list(dict.fromkeys(
            list(result.get("incomplete_reasons") or []) +
            ["provider_budget_or_transport"]))
        result["complete"] = False
    return result


run_real_provider_replay = run_real_grok_comparison
run_real_grok_replay = run_real_grok_comparison


def load_captured_source_records(manifest_path, records_path, *, mailbox_user_id,
                                 allowed_source_classes=()):
    """Run the existing strict local MIME adapter before any provider work."""
    from captured_gmail_source_adapter import adapt_captured_gmail_mime
    converted = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id=mailbox_user_id,
        allowed_source_classes=allowed_source_classes)
    report = converted.get("report") or {}
    if report.get("errors"):
        raise ValueError("captured MIME adapter rejected selected records")
    emails = converted.get("emails")
    if not isinstance(emails, list) or not emails:
        raise ValueError("captured MIME adapter selected no source records")
    return emails, report


def run_real_grok_comparison_from_captured(
        fixture, manifest_path, records_path, *, mailbox_user_id,
        allowed_source_classes=(), **kwargs):
    """Bind only adapter-approved captured records into the frozen fixture."""
    emails, report = load_captured_source_records(
        manifest_path, records_path, mailbox_user_id=mailbox_user_id,
        allowed_source_classes=allowed_source_classes)
    import copy
    prepared = copy.deepcopy(fixture)
    days = prepared.get("days")
    if not isinstance(days, list) or not days:
        raise ValueError("fixture days are required")
    # The caller owns selection and ordering.  The adapter is only the strict
    # MIME boundary; no mailbox discovery or source search happens here.
    days[0] = dict(days[0], sources=emails)
    prepared["captured_source_report"] = {
        "status": report.get("status"),
        "completeness": report.get("completeness"),
        "scope_completeness": report.get("scope_completeness"),
        "limitations": report.get("limitations"),
    }
    return run_real_grok_comparison(prepared, **kwargs)


def _relay_http_main():
    key = os.environ.get("XAI_API_KEY", "")
    endpoint = os.environ.get("XAI_ENDPOINT", "")
    model = os.environ.get("XAI_MODEL", "")
    validate_xai_endpoint(endpoint)
    for line in sys.stdin:
        diagnostic = {"error_category": "internal"}
        try:
            envelope = json.loads(line)
            request = envelope.get("request") if isinstance(envelope, dict) else None
            if not isinstance(request, dict) or request.get("model") != model:
                raise RelayHTTPError("relay request model was not approved")
            request_timeout = request.get("timeout_seconds")
            validate_xai_endpoint(request.get("endpoint"))
            request = {k: v for k, v in request.items()
                       if k not in {"endpoint", "timeout_seconds"}}
            effective = _validate_effective_payload(
                request, approved_model=model,
                max_tokens_ceiling=MAX_RELAY_OUTPUT_TOKENS)
            extra_headers = request.get("extra_headers", {})
            payload = json.dumps(effective, ensure_ascii=False).encode("utf-8")
            headers = {"Authorization": f"Bearer {key}",
                       "Content-Type": "application/json"}
            if isinstance(extra_headers, dict):
                for name, value in extra_headers.items():
                    if not isinstance(name, str) or not isinstance(value, str):
                        raise RelayHTTPError("provider headers must be text")
                    if name.casefold() in {"authorization", "host", "location"}:
                        raise RelayHTTPError("restricted provider header")
                    headers[name] = value
            req = urllib.request.Request(
                endpoint, data=payload, method="POST",
                headers=headers)

            class _NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *_args, **_kwargs):
                    return None

            opener = urllib.request.build_opener(_NoRedirect)
            timeout = _relay_timeout(request_timeout)
            with opener.open(req, timeout=timeout) as response:
                body = response.read(MAX_PIPE_BYTES)
            decoded = json.loads(body.decode("utf-8"))
            sys.stdout.write(json.dumps({"ok": True, "response": decoded},
                                        ensure_ascii=False) + "\n")
        except urllib.error.HTTPError as exc:
            status = exc.code if isinstance(exc.code, int) else None
            diagnostic = {"error_category": "http"}
            if status is not None and 100 <= status <= 599:
                diagnostic["http_status"] = status
            sys.stdout.write(json.dumps({"ok": False, "diagnostic": diagnostic}) + "\n")
        except urllib.error.URLError:
            diagnostic = {"error_category": "network"}
            sys.stdout.write(json.dumps({"ok": False, "diagnostic": diagnostic}) + "\n")
        except TimeoutError:
            diagnostic = {"error_category": "timeout"}
            sys.stdout.write(json.dumps({"ok": False, "diagnostic": diagnostic}) + "\n")
        except json.JSONDecodeError:
            diagnostic = {"error_category": "malformed_response"}
            sys.stdout.write(json.dumps({"ok": False, "diagnostic": diagnostic}) + "\n")
        except RelayHTTPError:
            diagnostic = {"error_category": "request_rejected"}
            sys.stdout.write(json.dumps({"ok": False, "diagnostic": diagnostic}) + "\n")
        except Exception:
            # Never print provider errors, keys or response bodies from the
            # child.  The parent only needs an incomplete diagnostic outcome.
            sys.stdout.write(json.dumps({"ok": False, "diagnostic": diagnostic}) + "\n")
        sys.stdout.flush()


def _cli():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--relay", action="store_true")
    args, _ = parser.parse_known_args()
    if args.relay:
        _relay_http_main()


if __name__ == "__main__":
    _cli()


__all__ = [
    "ComparisonBudget", "DEFAULT_MODEL", "GrokProviderLimits", "MalformedProviderResponse",
    "ProviderBudgetError", "RelayHTTPError", "RelayMessagesClient",
    "XAI_ENDPOINT", "close_grok_relay", "start_grok_relay",
    "load_captured_source_records", "run_real_grok_comparison",
    "run_real_grok_comparison_from_captured", "run_real_grok_replay",
    "run_real_provider_replay", "validate_task_root", "validate_xai_endpoint",
]
