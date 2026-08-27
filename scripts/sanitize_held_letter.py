"""Strip live See-email login tokens from a held digest HTML file.

Held letters are for grading. They must not be a second copy of the
signed /email/<id>?u=&t= links. Those tokens are treated as login and
do not expire. A PR or a git clone must not be able to open a parent's
Gmail.

Usage: python3 scripts/sanitize_held_letter.py PATH.html [PATH.html ...]
Writes in place. Idempotent.
"""
from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path

# href="https://dailynest.io/email/ID?u=UUID&t=HEX" or relative, & or &amp;
# Also /track?...&next=https%3A%2F%2Fdailynest.io%2Femail%2F... (old fixture)
_HREF = re.compile(r'href="([^"]*)"', re.I)


def _is_see_email_login(href: str) -> bool:
    raw = href.replace('&amp;', '&')
    decoded = urllib.parse.unquote(raw)
    if '/email/' not in decoded:
        return False
    return ('t=' in decoded) or ('u=' in decoded)


def sanitize_held_letter(html: str) -> str:
    def _repl(match: re.Match) -> str:
        if _is_see_email_login(match.group(1)):
            return 'href="#"'
        return match.group(0)

    return _HREF.sub(_repl, html)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print('usage: sanitize_held_letter.py PATH.html ...', file=sys.stderr)
        return 2
    for raw in argv[1:]:
        path = Path(raw)
        text = path.read_text(encoding='utf-8')
        cleaned = sanitize_held_letter(text)
        if cleaned != text:
            path.write_text(cleaned, encoding='utf-8')
            print(f'stripped {path}')
        else:
            print(f'clean {path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
