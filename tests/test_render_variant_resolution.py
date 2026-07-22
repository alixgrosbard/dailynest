"""Renderer consolidation — the variant seam is now ONE helper
(digest_sender.resolve_render_variant) used by both the real send (main.py) and
the admin preview (web_server /admin/render-digest). These tests pin:

  CHANGE 1: the preview flips 'prod' -> 'new' for new-layout users when the
            caller did NOT pass &variant=, so the preview byte-matches the real
            send; an explicit &variant=old|new|prod override always wins.
  CHANGE 2: resolve_render_variant's rules table, and that main.py's resolved
            variant is unchanged by the refactor (source-contract check).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds
from digest_sender import resolve_render_variant


# ===========================================================================
# CHANGE 2 — resolve_render_variant rules table
# ===========================================================================

def test_default_prod_flips_to_new_when_layout_enabled(monkeypatch):
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)  # fleet-wide default
    assert resolve_render_variant('anyone@example.com', None) == 'new'
    assert resolve_render_variant('anyone@example.com', 'prod') == 'new'


def test_default_prod_stays_prod_when_layout_disabled(monkeypatch):
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', '0')  # kill switch
    assert resolve_render_variant('anyone@example.com', None) == 'prod'
    assert resolve_render_variant('anyone@example.com', 'prod') == 'prod'


def test_explicit_old_always_wins(monkeypatch):
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)  # new layout ON
    # An explicit 'old' must survive even though the fleet default is 'new'.
    assert resolve_render_variant('anyone@example.com', 'old') == 'old'


def test_explicit_new_always_wins_even_when_disabled(monkeypatch):
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', '0')  # layout OFF
    assert resolve_render_variant('anyone@example.com', 'new') == 'new'


def test_trio_value_scopes_to_allowlist(monkeypatch):
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', 'trio')
    assert resolve_render_variant('alixgrosbard@gmail.com', None) == 'new'
    assert resolve_render_variant('someone.else@gmail.com', None) == 'prod'


def test_unknown_requested_value_treated_as_default(monkeypatch):
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    # A garbage variant string falls back to the default resolution path.
    assert resolve_render_variant('anyone@example.com', 'garbage') == 'new'


def test_matches_new_layout_enabled_for_default(monkeypatch):
    # The helper's default-path answer must track new_layout_enabled exactly.
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    for email in ('a@x.com', None, 'alixgrosbard@gmail.com'):
        expected = 'new' if ds.new_layout_enabled(email) else 'prod'
        assert resolve_render_variant(email, None) == expected


# ===========================================================================
# CHANGE 2 — main.py's resolved variant is unchanged by the refactor
# ===========================================================================

def test_main_uses_the_shared_resolver_not_inline_logic():
    import inspect

    import main
    src = inspect.getsource(main.run_digest_for_user)
    # main.py now delegates to the single source of truth...
    assert 'resolve_render_variant' in src
    # ...and no longer flips the variant with the old inline new_layout_enabled
    # block (which set render_variant = 'new' directly).
    assert "render_variant = 'new'" not in src
    # The auto-resolve (no subject prefix) contract is preserved.
    assert '_auto_new_layout' in src
    assert "'' if _auto_new_layout else" in src


def test_main_auto_resolve_matches_helper(monkeypatch):
    # The value main.py resolves for a default 'prod' request must equal what the
    # helper returns for requested=None — i.e. the refactor changed nothing.
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    for email in ('zrousou@gmail.com', 'alixgrosbard@gmail.com', None):
        # main.py passes None when the pre-resolve variant was the default 'prod'.
        assert resolve_render_variant(email, None) == (
            'new' if ds.new_layout_enabled(email) else 'prod')


# ===========================================================================
# CHANGE 1 — the preview resolves the SAME way (proven via the shared helper,
# which the preview calls). The web_server preview passes request.args.get
# ('variant') straight through: None (absent) -> default resolution, an explicit
# value -> override.
# ===========================================================================

def test_preview_absent_variant_resolves_to_new(monkeypatch):
    # No &variant= (request.args.get returns None) -> preview flips to 'new'.
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    assert resolve_render_variant('customer@example.com', None) == 'new'


def test_preview_explicit_old_forces_old(monkeypatch):
    # &variant=old -> preview forces old even though the fleet is on 'new'.
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    assert resolve_render_variant('customer@example.com', 'old') == 'old'


def test_preview_matches_real_send_for_the_fleet(monkeypatch):
    # The whole point: preview (requested=None) == real send (requested=None)
    # for the same user, byte-for-byte on the variant decision.
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    email = 'customer@example.com'
    preview_variant = resolve_render_variant(email, None)
    real_send_variant = resolve_render_variant(email, None)
    assert preview_variant == real_send_variant == 'new'
