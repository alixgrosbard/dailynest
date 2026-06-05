"""Regression (2026-06-05): smart_scanner must have module-level `import re`.

The learned-marketing code (commit a0636f9) added bare `re.sub(...)` calls in the
scan keyword pre-filter (smart_scanner.py:1034/1038), but the module only imported
`re as _re_promo_subject` / local aliases — so `re` was undefined at that scope and
EVERY digest scan crashed with `NameError: name 're' is not defined`. Guard the
module-level name so a bare `re.` anywhere in the file resolves.
"""
import re as _real_re
import smart_scanner


def test_smart_scanner_has_module_level_re():
    # bare `re.` usages (e.g. the Tier-2.1 enrolled-token pre-filter) must resolve
    assert getattr(smart_scanner, 're', None) is _real_re
