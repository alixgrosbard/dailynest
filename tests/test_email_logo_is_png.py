"""EMAIL USES THE PNG LOGO. WEB KEEPS THE SVG.

Gmail does not render SVG in email, and every DailyNest customer is a Gmail
user by construction (signup is Google OAuth). For months all 16 email
builders pointed at static/brand/logo-horizontal.svg, and the failure was
INVISIBLE rather than ugly: the img sat inside a `line-height:0` container, so
a broken image collapsed to a blank gap instead of showing the alt text
"DailyNest". Nobody could report what they could not see.

Two things are pinned here, because the swap alone does not stay swapped:

  1. THE SCAN (test_no_email_builder_references_the_svg_logo). Any Python file
     that composes an email body must reference logo-horizontal-336.png and
     never logo-horizontal.svg. The four WEB pages that web_server.py serves as
     HTML are allowlisted by name below — browsers render SVG fine and it is
     sharper there, so this is an email-only rule, not a repo-wide ban.

  2. THE DEGRADATION (test_logo_container_has_no_line_height_zero). The logo
     container must not carry `line-height:0`. With a display:block img it does
     nothing on success; on a failed load it is the difference between a
     reportable defect and a silent gap. That property, not the file
     extension, is what makes the next version of this bug findable.

Note the fix is correct independently of how the Gmail-SVG question resolves:
PNG renders in every client that renders SVG, plus the ones that don't.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PNG_REF = 'logo-horizontal-336.png'
SVG_REF = 'logo-horizontal.svg'

# Every module that composes an email body, and how many logo references each
# one is expected to carry. Counted so that DELETING a shell is as visible in
# this test as breaking one.
EMAIL_BUILDERS = {
    'digest_sender.py': 1,        # the daily digest
    'drip_emails.py': 1,          # _branded_shell: 4 trial drips + nudges
    'email_service.py': 8,
    'web_server.py': 4,           # email bodies built inline in routes
    'rollout_announcement.py': 1,
    'demo_funnel.py': 1,          # LOGO_URL constant
}

# web_server.py serves BOTH email bodies and browser HTML from string literals,
# so the allowlist has to be finer than "this file". These markers identify the
# four surfaces a browser renders, where the SVG is correct and sharper. A new
# web page that wants the SVG must be added here deliberately, in the diff.
WEB_SVG_ALLOWED = {
    'web_server.py': (
        # /mothers-day sample-list unsubscribe confirmation page
        '<a href="/"><img class="logo" src="/static/brand/logo-horizontal.svg"',
        # the three signed attribution pages (who's got it / edit / updated)
        '<img src="https://dailynest.io/static/brand/logo-horizontal.svg" '
        'alt="DailyNest">',
    ),
}


def _repo_py_files():
    skip_dirs = {'.git', 'tests', 'node_modules', '__pycache__', 'venv',
                 '.venv', 'scratch', '.claude', 'docs', 'scripts'}
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for f in files:
            if f.endswith('.py'):
                yield os.path.join(root, f)


# --------------------------------------------------------------------------- #
# 1 — THE SCAN: no email surface may reintroduce the SVG
# --------------------------------------------------------------------------- #

def test_no_email_builder_references_the_svg_logo():
    """Scan the repo. Any logo-horizontal.svg reference outside the allowlisted
    WEB pages is an email surface that Gmail will render as a blank gap."""
    offenders = []
    for path in _repo_py_files():
        rel = os.path.relpath(path, REPO)
        allowed = WEB_SVG_ALLOWED.get(rel, ())
        try:
            with open(path, encoding='utf-8') as fh:
                lines = fh.readlines()
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(lines, 1):
            if SVG_REF not in line:
                continue
            if line.lstrip().startswith('#'):
                continue          # a comment naming the source asset is fine
            # Unescape the \" form used by the nested-quote email literals so
            # one marker matches both spellings.
            flat = line.replace('\\"', '"')
            if any(marker in flat for marker in allowed):
                continue
            offenders.append(f'{rel}:{n}: {line.strip()[:110]}')

    assert not offenders, (
        'Email logo regressed to SVG. Gmail does not render SVG in email, and '
        'every customer is a Gmail user (signup is Google OAuth) — the logo '
        'would come through as a blank gap. Use '
        f'{PNG_REF} instead (generated from the SVG by '
        'scripts/build_logo_png.py). If the site really is a WEB page, add its '
        'marker to WEB_SVG_ALLOWED with a reason.\n  ' + '\n  '.join(offenders))


def test_every_email_builder_references_the_png():
    """The other half: the scan above also passes if a shell lost its logo
    entirely. Count the PNG references per module."""
    for rel, expected in EMAIL_BUILDERS.items():
        with open(os.path.join(REPO, rel), encoding='utf-8') as fh:
            body = fh.read()
        found = sum(1 for line in body.splitlines()
                    if PNG_REF in line and not line.lstrip().startswith('#'))
        assert found == expected, (
            f'{rel} references {PNG_REF} {found} time(s), expected {expected}. '
            'If an email shell was added or removed, update EMAIL_BUILDERS.')


def test_the_web_surfaces_still_use_the_svg():
    """This rule is email-only. A well-meaning sweep that converts the browser
    pages too would ship a blurrier logo for no reason."""
    with open(os.path.join(REPO, 'web_server.py'), encoding='utf-8') as fh:
        body = fh.read()
    assert body.count(SVG_REF) == 4, (
        'Expected the 4 browser-rendered pages in web_server.py to keep the '
        'SVG. Browsers render SVG fine and it is sharper there.')


# --------------------------------------------------------------------------- #
# 2 — THE DEGRADATION: a failed load must show alt text, not a blank gap
# --------------------------------------------------------------------------- #

_LOGO_CONTAINER_RE = re.compile(
    r'<div style=\\?"([^"\\]*)\\?">\s*\n?\s*(?:\'\s*)?\s*<img[^>]*logo-horizontal',
    re.IGNORECASE)


def test_logo_container_has_no_line_height_zero():
    """The durability half of the fix. `line-height:0` on a logo container is
    what turned a broken image into an unreportable blank gap for months."""
    offenders = []
    for rel in EMAIL_BUILDERS:
        with open(os.path.join(REPO, rel), encoding='utf-8') as fh:
            lines = fh.readlines()
        for n, line in enumerate(lines, 1):
            if PNG_REF not in line:
                continue
            # The container div is the nearest preceding <div style="...">.
            for back in range(n - 1, max(0, n - 5), -1):
                prev = lines[back - 1].replace('\\"', '"')
                if '<div style="' in prev:
                    if 'line-height:0' in prev.replace(' ', ''):
                        offenders.append(f'{rel}:{back}: {prev.strip()[:110]}')
                    break

    assert not offenders, (
        'Logo container carries line-height:0. With a display:block img that '
        'does nothing when the image loads, and on a FAILED load it collapses '
        'the alt text to a silent blank gap — which is exactly why the SVG '
        'problem survived months of daily sends unreported. Drop it.\n  '
        + '\n  '.join(offenders))


# --------------------------------------------------------------------------- #
# 3 — the committed asset is real, and the two highest-volume shells emit it
# --------------------------------------------------------------------------- #

def test_the_png_asset_exists_and_is_336x88_rgba():
    """A scan that pins a URL nobody has generated ships a broken image."""
    from PIL import Image
    path = os.path.join(REPO, 'static', 'brand', PNG_REF)
    assert os.path.exists(path), (
        f'{PNG_REF} is missing. Run: python3 scripts/build_logo_png.py')
    img = Image.open(path)
    assert img.format == 'PNG'
    assert img.size == (336, 88), (
        f'expected 336x88 (2x of the 168x44 email display size), got {img.size}')
    assert img.mode == 'RGBA', f'expected RGBA (transparent), got {img.mode}'
    assert img.getchannel('A').getextrema()[0] == 0, (
        'expected a transparent background — every email shell sits on cream '
        '#FDF8F3, so a baked-in rectangle would show as a white block')


def test_the_drip_shell_actually_emits_the_png():
    """The scan reads source text; this proves it reaches rendered output."""
    from drip_emails import _branded_shell
    html = _branded_shell('<p>hi</p>', unsubscribe_url='https://x/u')
    assert PNG_REF in html
    assert SVG_REF not in html


def test_the_daily_digest_actually_emits_the_png(tmp_path, monkeypatch):
    """Through the canonical digest render path, not /admin/render-digest."""
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / 't.db'))
    uid = db.create_user('logo@example.com', 'g-logo', 'Test')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._cached_user_email = 'logo@example.com'
    html = s._generate_html_v2(
        {'events': [], 'action_items': [], 'schedule_changes': [],
         'items_to_bring': [], 'coming_up': [], 'class_life': []},
        email_count=0)
    assert PNG_REF in html
    assert SVG_REF not in html
    assert 'alt="DailyNest"' in html
