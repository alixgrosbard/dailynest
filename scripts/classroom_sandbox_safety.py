"""Process-local guardrails for the classroom rehearsal.

The guard is deliberately small and dependency-free.  It is a belt around
the rehearsal code: it does not provide credentials, send mail, or open a
production database.
"""
from __future__ import annotations

import os
import socket
import sys
import sqlite3
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch


MODEL_HOST = "api.x.ai"
MODEL_SCHEME = "https"
_MODEL_CREDENTIALS = {"ANTHROPIC_API_KEY", "XAI_API_KEY"}
_LOCALE_KEYS = {"LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "LC_NUMERIC", "LC_TIME"}
_DENY_ENV_NAMES = {
    "DATABASE_URL", "DATABASE_PATH", "SUPABASE_URL", "SUPABASE_KEY",
    "RESEND_API_KEY", "GOOGLE_TOKEN_JSON", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
    "RENDER_API_KEY", "RENDER_SERVICE_ID", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "NO_PROXY", "no_proxy",
}
_LOCAL_FLAG_KEYS = {
    "CLASSROOM_OPENINGS_ENABLED", "ONESHOT_ONE_BRAIN_TWO_LAYER",
    "ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS", "MODEL_CHECK_ENABLED",
    "ONESHOT_XAI_ENABLED", "LOCAL_TEST_MODE", "TESTING", "PYTEST_CURRENT_TEST",
}


def _url(value) -> str:
    return value.full_url if hasattr(value, "full_url") else str(value)


def is_allowed_model_url(value) -> bool:
    """Return whether *value* is precisely an HTTPS URL to the model host."""
    parsed = urllib.parse.urlsplit(_url(value))
    return (
        parsed.scheme.lower() == MODEL_SCHEME
        and parsed.hostname == MODEL_HOST
        and parsed.port in (None, 443)
    )


def _blocked(*_args, **_kwargs):
    raise PermissionError("network access is disabled in the classroom sandbox")


def _guarded_urlopen(original, live_model):
    def urlopen(url, *args, **kwargs):
        if live_model and is_allowed_model_url(url):
            return original(url, *args, **kwargs)
        return _blocked()
    return urlopen


def _guarded_client_request(original, live_model):
    def request(self, method, url, *args, **kwargs):
        if live_model and is_allowed_model_url(url):
            return original(self, method, url, *args, **kwargs)
        return _blocked()
    return request


def _guarded_api_request(original, live_model):
    def request(method, url, *args, **kwargs):
        if live_model and is_allowed_model_url(url):
            return original(method, url, *args, **kwargs)
        return _blocked()
    return request


def _guarded_create_connection(original, live_model, model_ips):
    def create_connection(address, *args, **kwargs):
        host, port = address[:2]
        if live_model and port == 443 and (host == MODEL_HOST or host in model_ips):
            return original(address, *args, **kwargs)
        return _blocked()
    return create_connection


def _guarded_socket_connect(original, live_model, model_ips):
    def connect(sock, address):
        host, port = address[:2]
        if live_model and port == 443 and (host == MODEL_HOST or host in model_ips):
            return original(sock, address)
        return _blocked()
    return connect


def _guarded_sqlite_connect(original, root):
    root = root.resolve()

    def connect(database, *args, **kwargs):
        if isinstance(database, os.PathLike):
            candidate = os.fspath(database)
        else:
            candidate = str(database)
        if candidate != ":memory:":
            if candidate.startswith("file:"):
                parsed = urllib.parse.urlsplit(candidate)
                if parsed.scheme != "file" or parsed.query:
                    raise PermissionError("SQLite URI is outside the classroom sandbox")
                candidate = urllib.parse.unquote(parsed.path)
            path = Path(candidate).expanduser().resolve()
            try:
                path.relative_to(root)
            except ValueError:
                raise PermissionError("SQLite path is outside the classroom sandbox") from None
        return original(database, *args, **kwargs)
    return connect


def _sanitized_environment(local_test_flags, live_model):
    supplied = dict(local_test_flags or {})
    current = dict(os.environ)
    kept = {key: value for key, value in current.items() if key in _LOCALE_KEYS or key == "PATH" or (live_model and key in _MODEL_CREDENTIALS)}
    kept.update({key: value for key, value in supplied.items() if key in _LOCAL_FLAG_KEYS and key not in _DENY_ENV_NAMES})
    for key in list(os.environ):
        os.environ.pop(key, None)
    os.environ.update(kept)
    return current


@contextmanager
def sandbox_safety(sandbox_dir, *, live_model=False, local_test_flags=None):
    """Constrain network, SQLite, and child-process environment temporarily."""
    root = Path(sandbox_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    old_environment = _sanitized_environment(local_test_flags, live_model)
    model_ips = set()
    if live_model:
        # Resolve only on a later attempted connection.  This keeps guard setup
        # deterministic and ensures the test suite never performs DNS egress.
        class LazyIPs(set):
            loaded = False
            def __contains__(self, item):
                if not self.loaded:
                    self.loaded = True
                    try:
                        self.update(result[4][0] for result in socket.getaddrinfo(MODEL_HOST, 443, type=socket.SOCK_STREAM))
                    except OSError:
                        pass
                return super().__contains__(item)
        model_ips = LazyIPs()
    try:
        with patch.object(urllib.request, "urlopen", _guarded_urlopen(urllib.request.urlopen, live_model)), \
             patch.object(socket, "create_connection", _guarded_create_connection(socket.create_connection, live_model, model_ips)), \
             patch.object(socket.socket, "connect", _guarded_socket_connect(socket.socket.connect, live_model, model_ips)), \
             patch.object(socket.socket, "connect_ex", _guarded_socket_connect(socket.socket.connect_ex, live_model, model_ips)), \
             patch.object(sqlite3, "connect", _guarded_sqlite_connect(sqlite3.connect, root)):
            # Patch optional clients only when they are already imported.  This
            # keeps importing the guard dependency-free and blocks their common
            # request entry points when application code has loaded them.
            optional = []
            requests = sys.modules.get("requests")
            if requests is not None:
                optional.append(patch.object(requests.api, "request", _guarded_api_request(requests.api.request, live_model)))
                optional.append(patch.object(requests.sessions.Session, "request", _guarded_client_request(requests.sessions.Session.request, live_model)))
            httpx = sys.modules.get("httpx")
            if httpx is not None:
                optional.append(patch.object(httpx.Client, "request", _guarded_client_request(httpx.Client.request, live_model)))
                async def async_request(self, method, url, *args, **kwargs):
                    if not (live_model and is_allowed_model_url(url)):
                        return _blocked()
                    return await original_async(self, method, url, *args, **kwargs)
                original_async = httpx.AsyncClient.request
                optional.append(patch.object(httpx.AsyncClient, "request", async_request))
            with _patch_all(optional):
                yield
    finally:
        os.environ.clear()
        os.environ.update(old_environment)


@contextmanager
def _patch_all(patches):
    with __import__("contextlib").ExitStack() as stack:
        for item in patches:
            stack.enter_context(item)
        yield


sandbox_safety.is_allowed_model_url = is_allowed_model_url
classroom_sandbox_safety = sandbox_safety
