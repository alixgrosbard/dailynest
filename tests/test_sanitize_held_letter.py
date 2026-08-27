"""Held-letter HTML must not keep live See-email login tokens."""
import importlib.util
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    'sanitize_held_letter',
    _ROOT / 'scripts' / 'sanitize_held_letter.py',
)
_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_mod)
sanitize_held_letter = _mod.sanitize_held_letter


def test_strips_signed_see_email_href():
    html = (
        '<a href="https://dailynest.io/email/abc123'
        '?u=f6c53b4b-5615-4f1e-8928-294b45eebce5&t=deadbeefcafebabe">See email</a>'
    )
    out = sanitize_held_letter(html)
    assert 't=' not in out
    assert 'u=' not in out
    assert 'See email' in out
    assert 'href="#"' in out


def test_strips_amp_encoded_query():
    html = (
        '<a href="https://dailynest.io/email/abc123'
        '?u=user-1&amp;t=abc">See email</a>'
    )
    out = sanitize_held_letter(html)
    assert 't=' not in out
    assert 'href="#"' in out


def test_leaves_dashboard_and_settings():
    html = (
        '<a href="https://dailynest.io/dashboard">Home</a>'
        '<a href="/settings">Settings</a>'
    )
    assert sanitize_held_letter(html) == html


def test_idempotent():
    html = '<a href="#">See email</a>'
    assert sanitize_held_letter(html) == html


def test_leaves_calendar_text_param():
    html = (
        '<a href="https://calendar.google.com/calendar/render'
        '?action=TEMPLATE&text=Swim">Add</a>'
    )
    assert sanitize_held_letter(html) == html


def test_handoff_letters_have_no_see_email_tokens():
    folder = _ROOT / 'docs' / 'handoffs' / 'shadow_7am_2026-08-27' / 'letters'
    files = list(folder.glob('*.html'))
    assert files, 'expected held letters in the handoff folder'
    token_re = re.compile(
        r'/email/[^"\'>\s]+\?[^"\'>\s]*(?:[?&](?:amp;)?(?:u|t)=)',
        re.I,
    )
    leaked = []
    for path in files:
        text = path.read_text(encoding='utf-8')
        if token_re.search(text):
            leaked.append(path.name)
        if 'dailynest.io/email/' in text and ('?u=' in text or '&t=' in text):
            leaked.append(path.name)
    assert leaked == []
