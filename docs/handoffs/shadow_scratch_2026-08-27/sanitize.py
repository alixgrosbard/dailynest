"""Strip live login and track HMAC links from a held letter.

See tests/test_no_committed_login_tokens.py. Writes in place.
"""
from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path

_HREF = re.compile(r'href="([^"]*)"', re.I)


def _is_signed_secret_href(href: str) -> bool:
    raw = href.replace('&amp;', '&')
    decoded = urllib.parse.unquote(raw)
    has_token = ('t=' in decoded) and ('u=' in decoded)
    if not has_token:
        return False
    return ('/email/' in decoded) or ('/track' in decoded)


def sanitize(html: str) -> str:
    def _repl(match: re.Match) -> str:
        if _is_signed_secret_href(match.group(1)):
            return 'href="#"'
        return match.group(0)

    return _HREF.sub(_repl, html)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print('usage: sanitize.py PATH.html ...', file=sys.stderr)
        return 2
    for raw in argv[1:]:
        path = Path(raw)
        text = path.read_text(encoding='utf-8')
        cleaned = sanitize(text)
        if cleaned != text:
            path.write_text(cleaned, encoding='utf-8')
            print(f'stripped {path}')
        else:
            print(f'clean {path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
