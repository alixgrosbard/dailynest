import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DIGEST_SENDER = os.path.join(REPO_ROOT, "digest_sender.py")


def _python311():
    candidates = [
        os.environ.get("DAILYNEST_TEST_PYTHON311"),
        sys.executable,
        shutil.which("python3.11"),
    ]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            probe = subprocess.run(
                [candidate, "--version"], capture_output=True, text=True,
                check=True)
        except (OSError, subprocess.CalledProcessError):
            continue
        version = probe.stdout + probe.stderr
        parts = version.strip().split()[-1].split(".")
        if tuple(int(part) for part in parts[:2]) == (3, 11):
            return candidate
    return None


def test_digest_sender_compiles_with_pre_312_python_parser():
    interpreter = _python311()
    if interpreter is None:
        pytest.skip("no Python 3.11 interpreter is available")
    result = subprocess.run(
        [interpreter, "-c",
         "import sys; compile(sys.stdin.read(), sys.argv[1], 'exec')",
         DIGEST_SENDER],
        input=Path(DIGEST_SENDER).read_text(), capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "item, expected",
    [
        (
            {
                "item_id": "pickup-policy",
                "fields": {"title": "Pickup policy"},
            },
            '<table class="dn-row" data-dn-context-row="context-0" '
            'data-dn-context-id="pickup-policy">'
            '<tr><td class="dn-row-cell">'
            '<div class="dn-row-title">Pickup policy</div>'
            '<div class="dn-row-links">'
            '<span aria-disabled="true" style="color:gray" title="Unavailable">'
            'See email</span> · '
            '<span aria-disabled="true" style="color:gray" title="Unavailable">'
            'Hide</span></div></td></tr></table>',
        ),
        (
            {
                "item_id": "pickup-policy",
                "fields": {
                    "title": "Pickup & policy",
                    "description": "Aunt Maya <may> pick up Jack",
                },
            },
            '<table class="dn-row" data-dn-context-row="context-0" '
            'data-dn-context-id="pickup-policy">'
            '<tr><td class="dn-row-cell">'
            '<div class="dn-row-title">Pickup &amp; policy</div>'
            '<div class="dn-row-detail">Aunt Maya &lt;may&gt; pick up Jack</div>'
            '<div class="dn-row-links">'
            '<span aria-disabled="true" style="color:gray" title="Unavailable">'
            'See email</span> · '
            '<span aria-disabled="true" style="color:gray" title="Unavailable">'
            'Hide</span></div></td></tr></table>',
        ),
    ],
)
def test_context_row_renders_exact_html_with_optional_detail(item, expected):
    from digest_sender import DigestSender

    sender = object.__new__(DigestSender)
    sender.db = None
    sender.user_id = None
    sender.base_url = ""
    rendered = sender._v2_render_context_row(item)
    assert rendered == expected
    assert 'data-dn-context-row="context-0"' in rendered
