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
    # PR406 removed the obsolete duplicate reconnect HTML shell; the legacy
    # sender now delegates to lifecycle.py's canonical reconnect body.
    'email_service.py': 7,
    'web_server.py': 3,           # email bodies built inline in routes
    'rollout_announcement.py': 1,
    'demo_funnel.py': 1,          # LOGO_URL constant
}

# web_server.py serves BOTH email bodies and browser HTML from string literals,
# so the allowlist has to be finer than "this file". It is keyed on WHERE the
# reference lives -- the name of the top-level function or module constant that
# encloses it -- not on what the line looks like.
#
# It was content-keyed until 2026-08-03, and that let the scan be bypassed: a
# NEW EMAIL shell that copy-pasted the browser one-liner verbatim matched an
# allowlist marker and sailed through. Only the count assertion below caught it,
# and its message blamed the wrong thing ("the browser pages changed") for what
# was really "a new email is shipping an SVG". A marker describes a string; a
# symbol name describes a surface, and the surface is what the rule is about.
#
# Adding a genuinely new BROWSER page means adding its symbol here, in the diff,
# on purpose.
WEB_SVG_ALLOWED = {
    'web_server.py': {
        # /mothers-day sample-list unsubscribe confirmation page
        'mothers_day_stop',
        # the three signed attribution pages (who's got it / edit / updated),
        # which live in module-level HTML template constants rather than in the
        # route functions that render them.
        'PICKER_PAGE_TEMPLATE',
        'EDIT_PAGE_TEMPLATE',
        'EDIT_SUCCESS_TEMPLATE',
    },
}


def _owning_symbols(path):
    """line number -> name of the top-level def/class/assignment that spans it.

    Top-level on purpose: the three browser pages are module constants, not
    code inside a route, so a def-only walk would report them as belonging to
    nothing and the allowlist could not name them."""
    import ast
    try:
        tree = ast.parse(open(path, encoding='utf-8').read())
    except (OSError, SyntaxError):
        return {}
    spans = {}
    for node in tree.body:
        start = getattr(node, 'lineno', None)
        end = getattr(node, 'end_lineno', None)
        if not start or not end:
            continue
        name = getattr(node, 'name', None)
        if name is None and isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = getattr(node, 'targets', None) or [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            name = names[0] if names else None
        if name:
            for ln in range(start, end + 1):
                spans[ln] = name
    return spans


def _repo_py_files():
    skip_dirs = {'.git', 'tests', 'node_modules', '__pycache__', 'venv',
                 '.venv', 'scratch', '.claude', 'docs', 'scripts'}
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for f in files:
            if f.endswith('.py'):
                yield os.path.join(root, f)


def _files_referencing_the_email_png():
    """Every repo module that emits the email PNG, discovered rather than
    listed. A hardcoded roster only guards the surfaces that existed when it
    was written; the next email shell is exactly the one nobody remembers to
    add to it."""
    out = []
    for path in _repo_py_files():
        try:
            with open(path, encoding='utf-8') as fh:
                body = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        if any(PNG_REF in ln and not ln.lstrip().startswith('#')
               for ln in body.splitlines()):
            out.append(os.path.relpath(path, REPO))
    return sorted(out)


def test_the_derived_email_surface_set_covers_every_known_builder():
    """The derived set must be a SUPERSET of the hand-maintained roster: if it
    ever shrinks below EMAIL_BUILDERS, discovery has broken and the scans above
    are quietly checking less than they claim."""
    derived = set(_files_referencing_the_email_png())
    missing = sorted(set(EMAIL_BUILDERS) - derived)
    assert not missing, (
        f'discovery missed known email builders: {missing}. The line-height '
        'scan walks the derived set, so anything it cannot see is unguarded.')


# --------------------------------------------------------------------------- #
# 1 — THE SCAN: no email surface may reintroduce the SVG
# --------------------------------------------------------------------------- #

def test_no_email_builder_references_the_svg_logo():
    """Scan the repo. Any logo-horizontal.svg reference outside the allowlisted
    WEB pages is an email surface that Gmail will render as a blank gap."""
    offenders = []
    for path in _repo_py_files():
        rel = os.path.relpath(path, REPO)
        allowed = WEB_SVG_ALLOWED.get(rel, set())
        try:
            with open(path, encoding='utf-8') as fh:
                lines = fh.readlines()
        except (OSError, UnicodeDecodeError):
            continue
        owners = _owning_symbols(path) if allowed else {}
        for n, line in enumerate(lines, 1):
            if SVG_REF not in line:
                continue
            if line.lstrip().startswith('#'):
                continue          # a comment naming the source asset is fine
            owner = owners.get(n)
            if owner in allowed:
                continue
            where = f' (in {owner})' if owner else ''
            offenders.append(f'{rel}:{n}{where}: {line.strip()[:110]}')

    assert not offenders, (
        'Email logo regressed to SVG. Gmail does not render SVG in email, and '
        'every customer is a Gmail user (signup is Google OAuth) — the logo '
        'would come through as a blank gap. Use '
        f'{PNG_REF} instead (generated from the SVG by '
        'scripts/build_logo_png.py). If the site really is a WEB page, add the '
        'enclosing symbol named above to WEB_SVG_ALLOWED with a reason.\n  '
        + '\n  '.join(offenders))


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
    what turned a broken image into an unreportable blank gap for months.

    The file set is DERIVED, not listed. Until 2026-08-03 this walked the
    EMAIL_BUILDERS keys, so a brand-new email module could carry the PNG and
    `line-height:0` together and pass silently -- the one shape that puts the
    original bug straight back. Referencing the email PNG is what makes a file
    an email surface, so that is the membership test.
    """
    offenders = []
    for rel in _files_referencing_the_email_png():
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


def test_the_reconnect_fallback_actually_emits_the_png():
    """The legacy reconnect sender still renders the canonical fallback body."""
    from email_service import _build_reauth_rescue_html

    html = _build_reauth_rescue_html('Jamie', 'jamie@example.com')
    assert PNG_REF in html
    assert SVG_REF not in html
    assert 'alt="DailyNest"' in html
