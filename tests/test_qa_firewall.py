"""
The deterministic gate/coverage layer must never call the LLM. This is a core
invariant of the design (the AI review lives in digest_spotcheck.py). Guard it
so a future edit can't quietly add an Anthropic call into the no-LLM path.
"""

import ast

import digest_qa_checks


def _imported_top_level_modules(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                mods.add(n.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def test_checks_module_has_no_anthropic_import():
    # Checks actual imports (not prose) — the determinism firewall. AI review
    # belongs in digest_spotcheck.py, never the no-LLM gate/coverage path.
    mods = _imported_top_level_modules(digest_qa_checks.__file__)
    assert "anthropic" not in mods, (
        f"digest_qa_checks must stay LLM-free; found imports: {sorted(mods)}"
    )
