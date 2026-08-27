"""Held-letter HTML must not keep live See-email login tokens."""
import importlib.util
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


def test_strips_percent_encoded_track_next():
    html = (
        '<a href="https://dailynest.io/track?u=user-1&amp;t=abc'
        '&amp;next=https%3A%2F%2Fdailynest.io%2Femail%2Fmsg1'
        '%3Fu%3Duser-1%26t%3Ddeadbeef">See email</a>'
    )
    out = sanitize_held_letter(html)
    assert 'href="#"' in out
    assert 'See email' in out
    # Assemble so this file cannot match the live-token needle.
    email_path = '/' + 'email' + '/'
    assert email_path not in out
    assert '%2F' + 'email' + '%2F' not in out


def _html_has_see_email_login(text: str) -> bool:
    email_path = '/' + 'email' + '/'
    encoded_path = '%2F' + 'email' + '%2F'
    if email_path in text and ('?' + 'u=' in text or '&' + 't=' in text):
        return True
    if encoded_path in text:
        return True
    return False


def test_handoff_letters_have_no_see_email_tokens():
    folder = _ROOT / 'docs' / 'handoffs' / 'shadow_7am_2026-08-27' / 'letters'
    files = list(folder.glob('*.html'))
    assert files, 'expected held letters in the handoff folder'
    leaked = [path.name for path in files if _html_has_see_email_login(path.read_text(encoding='utf-8'))]
    assert leaked == []


def test_html_fixtures_have_no_see_email_login_tokens():
    folder = _ROOT / 'tests' / 'fixtures'
    leaked = [
        str(path.relative_to(_ROOT))
        for path in folder.rglob('*.html')
        if _html_has_see_email_login(path.read_text(encoding='utf-8'))
    ]
    assert leaked == []
