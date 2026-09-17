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
import os
import selectors
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable


XAI_ENDPOINT = "https://api.x.ai/v1/messages"
DEFAULT_MODEL = "grok-4.6"
MAX_PIPE_BYTES = 8 * 1024 * 1024


class RelayHTTPError(RuntimeError):
    """The request was unsafe or the official endpoint rejected it."""


class ProviderBudgetError(RuntimeError):
    """A provider safety ceiling was reached before a wire attempt."""


class MalformedProviderResponse(RuntimeError):
    """The provider response could not reach the normal parser safely."""


def _safe_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProviderBudgetError(f"{label} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class GrokProviderLimits:
    max_wire_attempts: int = 12
    max_output_tokens_per_attempt: int = 8192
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
        if self.request_timeout_seconds <= 0 or self.overall_deadline_seconds <= 0:
            raise ValueError("provider deadlines must be positive")


class _Budget:
    def __init__(self, limits: GrokProviderLimits, clock: Callable[[], float] = time.monotonic):
        self.limits = limits
        self.clock = clock
        self.started_at = clock()
        self.wire_attempts = 0
        self.requested_output_tokens = 0
        self.input_chars = 0
        self.incomplete_reasons: list[str] = []

    @property
    def elapsed(self):
        return self.clock() - self.started_at

    def reserve(self, request: dict) -> dict:
        if self.elapsed >= self.limits.overall_deadline_seconds:
            self.incomplete_reasons.append("overall_deadline")
            raise ProviderBudgetError("overall provider deadline exhausted")
        if self.wire_attempts >= self.limits.max_wire_attempts:
            self.incomplete_reasons.append("wire_attempt_budget")
            raise ProviderBudgetError("wire attempt budget exhausted")
        requested = _safe_int(request.get("max_tokens"), "max_tokens")
        if requested <= 0:
            raise ProviderBudgetError("max_tokens must be positive")
        requested = min(requested, self.limits.max_output_tokens_per_attempt)
        input_chars = _input_chars(request)
        if self.input_chars + input_chars > self.limits.max_input_chars_total:
            self.incomplete_reasons.append("input_character_budget")
            raise ProviderBudgetError("input character budget exhausted")
        remaining = self.limits.max_output_tokens_total - self.requested_output_tokens
        if remaining <= 0:
            self.incomplete_reasons.append("output_token_budget")
            raise ProviderBudgetError("cumulative output token budget exhausted")
        if requested > remaining:
            requested = remaining
        timeout = min(float(self.limits.request_timeout_seconds),
                      max(0.001, self.limits.overall_deadline_seconds - self.elapsed))
        outgoing = dict(request)
        outgoing["max_tokens"] = requested
        outgoing["_timeout_seconds"] = timeout
        # This increment is intentionally immediately before transport.  Any
        # SDK/application retry enters this same seam and shares the budget.
        self.wire_attempts += 1
        self.requested_output_tokens += requested
        self.input_chars += input_chars
        return outgoing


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


class RelayMessagesClient:
    """Small Anthropic-shaped client backed by a callable wire transport."""

    def __init__(self, *, transport: Callable[[dict], dict], limits=None,
                 api_key=None, clock=time.monotonic):
        if not callable(transport):
            raise TypeError("transport must be callable")
        self._transport = transport
        self.messages = self
        self.limits = limits or GrokProviderLimits()
        self.budget = _Budget(self.limits, clock=clock)
        self._api_key = api_key or ""
        self.calls = []
        self.raw_responses = []
        self._lock = threading.Lock()

    def create(self, **kwargs):
        with self._lock:
            request = dict(kwargs)
            validate_xai_endpoint(request.pop("base_url", XAI_ENDPOINT))
            if "tools" in request:
                raise RelayHTTPError("tools are not allowed in the Grok relay")
            if "redirect" in request or "url" in request:
                raise RelayHTTPError("arbitrary relay destinations are not allowed")
            if not isinstance(request.get("messages"), list):
                raise RelayHTTPError("messages must be a list")
            request.pop("temperature", None)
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
            try:
                raw = self._transport(dict(outgoing, endpoint=XAI_ENDPOINT,
                                           timeout_seconds=timeout))
            except TimeoutError:
                self.budget.incomplete_reasons.append("timeout")
                call_meta["outcome"] = "timeout"
                raise
            except RelayHTTPError:
                self.budget.incomplete_reasons.append("transport_error")
                call_meta["outcome"] = "transport_error"
                raise
            except Exception:
                self.budget.incomplete_reasons.append("transport_error")
                call_meta["outcome"] = "transport_error"
                raise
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
            call_meta["outcome"] = "ok"
            return response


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
                timeout = float(request.get("timeout_seconds") or self.timeout)
                self._write(envelope, timeout)
                line = self._readline(timeout)
            except BaseException:
                close_grok_relay(self.process)
                raise
        try:
            result = json.loads(line.decode("utf-8"))
            if not isinstance(result, dict) or result.get("ok") is not True:
                raise RelayHTTPError("official xAI relay request failed")
            return result.get("response")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            close_grok_relay(self.process)
            raise MalformedProviderResponse("relay response was malformed") from exc
        except BaseException:
            close_grok_relay(self.process)
            raise

    def _write(self, payload, timeout):
        fd = self.process.stdin.fileno()
        selector = selectors.DefaultSelector()
        try:
            selector.register(fd, selectors.EVENT_WRITE)
            offset = 0
            deadline = time.monotonic() + timeout
            while offset < len(payload):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("relay pipe write timed out")
                offset += os.write(fd, payload[offset:offset + 65536])
        finally:
            selector.close()

    def _readline(self, timeout):
        fd = self.process.stdout.fileno()
        selector = selectors.DefaultSelector()
        data = bytearray()
        try:
            selector.register(fd, selectors.EVENT_READ)
            deadline = time.monotonic() + timeout
            while not data.endswith(b"\n"):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("relay pipe read timed out")
                chunk = os.read(fd, min(65536, MAX_PIPE_BYTES - len(data)))
                if not chunk:
                    raise RelayHTTPError("Grok relay closed its output")
                data.extend(chunk)
                if len(data) > MAX_PIPE_BYTES:
                    raise RelayHTTPError("relay response pipe limit exceeded")
            return bytes(data)
        finally:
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
                             transport=None, limits=None, base_url="https://dailynest.io"):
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
    process = None
    cleanup = {"exited": True, "terminated": False}
    if transport is None:
        process, transport = start_grok_relay(model=model, limits=limits)
    client = RelayMessagesClient(transport=transport, limits=limits)
    metadata = {
        "provider": "xai",
        "model": model,
        "endpoint": XAI_ENDPOINT,
        "request_timeout_seconds": limits.request_timeout_seconds,
        "overall_deadline_seconds": limits.overall_deadline_seconds,
        "max_wire_attempts": limits.max_wire_attempts,
        "max_output_tokens_per_attempt": limits.max_output_tokens_per_attempt,
        "max_output_tokens_total": limits.max_output_tokens_total,
        "max_input_chars_total": limits.max_input_chars_total,
        "credentials_in_parent_artifacts": False,
        "selected_source_count": sum(
            len(day.get("sources") or []) for day in fixture["days"]),
        "source_capture_accounting": fixture.get("captured_source_report"),
        "environment": {
            "ONESHOT_XAI_ENABLED": "1",
            "ONESHOT_XAI_MODEL": model,
        },
    }
    factory = lambda **_kwargs: client
    try:
        from current_engine_memory_replay import run_offline_replay
        result = run_offline_replay(
            fixture, task_root=root, model=model, base_url=base_url,
            _provider_client_factory=factory,
            _provider_mode="real_grok_private_rehearsal",
            _provider_metadata=metadata, _portable_root=True)
    except (TimeoutError, ProviderBudgetError, RelayHTTPError,
            MalformedProviderResponse):
        raise
    finally:
        if process is not None:
            cleanup = close_grok_relay(process)
    budget = client.budget
    result["provider"] = {
        "provider": "xai",
        "model": model,
        "endpoint": XAI_ENDPOINT,
        "wire_attempts": budget.wire_attempts,
        "requested_output_tokens": budget.requested_output_tokens,
        "input_chars": budget.input_chars,
        "incomplete_reasons": list(budget.incomplete_reasons),
        "relay_cleanup": cleanup,
        "credentials_in_parent_artifacts": False,
    }
    if budget.incomplete_reasons:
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
        try:
            envelope = json.loads(line)
            request = envelope.get("request") if isinstance(envelope, dict) else None
            if not isinstance(request, dict) or request.get("model") != model:
                raise RelayHTTPError("relay request model was not approved")
            validate_xai_endpoint(request.get("endpoint"))
            request = {k: v for k, v in request.items()
                       if k not in {"endpoint", "timeout_seconds"}}
            if "tools" in request:
                raise RelayHTTPError("tools are not allowed")
            extra_headers = request.pop("extra_headers", {})
            extra_body = request.pop("extra_body", {})
            if extra_body:
                if not isinstance(extra_body, dict):
                    raise RelayHTTPError("extra provider body must be an object")
                request.update(extra_body)
            payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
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
            timeout = float(envelope.get("timeout_seconds") or 90.0)
            with opener.open(req, timeout=timeout) as response:
                body = response.read(MAX_PIPE_BYTES)
            decoded = json.loads(body.decode("utf-8"))
            sys.stdout.write(json.dumps({"ok": True, "response": decoded},
                                        ensure_ascii=False) + "\n")
        except Exception:
            # Never print provider errors, keys or response bodies from the
            # child.  The parent only needs an incomplete diagnostic outcome.
            sys.stdout.write(json.dumps({"ok": False}) + "\n")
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
    "DEFAULT_MODEL", "GrokProviderLimits", "MalformedProviderResponse",
    "ProviderBudgetError", "RelayHTTPError", "RelayMessagesClient",
    "XAI_ENDPOINT", "close_grok_relay", "start_grok_relay",
    "load_captured_source_records", "run_real_grok_comparison",
    "run_real_grok_comparison_from_captured", "run_real_grok_replay",
    "run_real_provider_replay", "validate_task_root", "validate_xai_endpoint",
]
