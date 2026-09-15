import os
import socket
import sqlite3
import urllib.request

import pytest
import httpx
import requests

from scripts.classroom_sandbox_safety import sandbox_safety


def test_default_context_denies_common_network_egress(monkeypatch, tmp_path):
    with sandbox_safety(tmp_path):
        with pytest.raises(PermissionError):
            socket.create_connection(("api.x.ai", 443))
        with pytest.raises(PermissionError):
            urllib.request.urlopen("https://api.x.ai/models")


def test_live_mode_allows_only_exact_https_model_host_without_connecting(tmp_path):
    with sandbox_safety(tmp_path, live_model=True):
        assert sandbox_safety.is_allowed_model_url("https://api.x.ai/v1/chat/completions")
        assert not sandbox_safety.is_allowed_model_url("http://api.x.ai/v1/chat/completions")
        assert not sandbox_safety.is_allowed_model_url("https://api.x.ai.evil.example/")
        assert not sandbox_safety.is_allowed_model_url("https://api.openai.com/v1/chat/completions")


def test_live_mode_still_blocks_non_model_network(tmp_path):
    with sandbox_safety(tmp_path, live_model=True):
        with pytest.raises(PermissionError):
            urllib.request.urlopen("https://api.openai.com/v1/models")


def test_requests_and_httpx_cannot_reach_resend_or_gmail(tmp_path):
    with sandbox_safety(tmp_path):
        with pytest.raises(PermissionError):
            requests.get("https://api.resend.com/emails")
        with pytest.raises(PermissionError):
            httpx.get("https://gmail.googleapis.com/gmail/v1/users/me/messages")


def test_httpx_redirect_is_checked_at_each_hop_without_network(tmp_path):
    def transport(request):
        return httpx.Response(302, headers={"location": "https://api.openai.com/v1/models"}, request=request)

    with sandbox_safety(tmp_path, live_model=True), httpx.Client(transport=httpx.MockTransport(transport), follow_redirects=True) as client:
        with pytest.raises(PermissionError):
            client.get("https://api.x.ai/v1/models")


def test_dns_forbidden_for_non_model_hosts(tmp_path):
    with sandbox_safety(tmp_path):
        with pytest.raises(PermissionError):
            socket.getaddrinfo("gmail.googleapis.com", 443)


def test_live_mode_allows_only_mocked_resolved_model_ip(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.8", 443))])
    monkeypatch.setattr(socket.socket, "connect", lambda self, address: calls.append(address))
    with sandbox_safety(tmp_path, live_model=True):
        sock = socket.socket()
        try:
            sock.connect(("203.0.113.8", 443))
        finally:
            sock.close()
    assert calls == [("203.0.113.8", 443)]


def test_default_mode_denies_model_dns_too(tmp_path):
    with sandbox_safety(tmp_path):
        with pytest.raises(PermissionError):
            socket.getaddrinfo("api.x.ai", 443)


def test_sqlite_is_confined_to_sandbox_and_memory(tmp_path):
    with sandbox_safety(tmp_path):
        sqlite3.connect(":memory:").close()
        sqlite3.connect(tmp_path / "local.sqlite3").close()
        with pytest.raises(PermissionError):
            sqlite3.connect(tmp_path.parent / "outside.sqlite3")


def test_environment_removes_external_credentials_and_keeps_explicit_local_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("RESEND_API_KEY", "secret")
    monkeypatch.setenv("GOOGLE_TOKEN_JSON", "secret")
    monkeypatch.setenv("HTTPS_PROXY", "https://proxy.invalid")
    monkeypatch.setenv("XAI_API_KEY", "model-secret")
    monkeypatch.setenv("CLASSROOM_OPENINGS_ENABLED", "1")

    with sandbox_safety(tmp_path, live_model=True, local_test_flags={"CLASSROOM_OPENINGS_ENABLED": "1"}):
        assert os.environ.get("CLASSROOM_OPENINGS_ENABLED") == "1"
        assert os.environ.get("XAI_API_KEY") == "model-secret"
        assert "DATABASE_URL" not in os.environ
        assert "RESEND_API_KEY" not in os.environ
        assert "GOOGLE_TOKEN_JSON" not in os.environ
        assert "HTTPS_PROXY" not in os.environ

    assert os.environ["DATABASE_URL"] == "postgresql://secret"
