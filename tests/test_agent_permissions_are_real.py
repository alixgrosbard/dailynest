"""The agent permissions in `.claude/settings.json` must be able to fire.

WHY THIS EXISTS

Alix kept getting a Notion permission pop-up on every session, while she was
away from the keyboard, which pauses the run until she comes back and clicks.
The repo had "auto-allowed Notion" three separate times and it never worked.
Two independent reasons, both invisible from reading the file:

1. The allow rules were wildcard-only -- `mcp__Notion__*`. Claude Code
   documents that form, but it is widely reported not to match, and the
   reliable spelling is the bare server name (`mcp__Notion`), which allows
   every tool on that server. A session on 2026-09-06 diagnosed exactly this
   and made exactly this fix (commit 8753fe30) -- and the branch never got
   merged, so `main` still carried the wildcard-only version. A fix that does
   not land looks identical to no fix at all.

2. The server segment is CASE-SENSITIVE and is whatever name the server was
   added under. Notion's own install line for Claude Code creates a server
   called `notion`, lowercase, whose tools are `mcp__notion__notion-search`
   and friends. An allow rule spelled `mcp__Notion` cannot match those. Both
   casings exist in the wild in this workspace, so both are allowed.

3. Separately: the `UserPromptSubmit` hook `cat`s
   `.claude/hooks/every-turn.md`, and that file was never committed. The
   commit that added the hook (e5b083fa) said the reminder "now actually
   exists" and only touched settings.json. So every single turn, in every
   session, the hook ran against a missing file.

4. And the reason nobody could have fixed (3) by just writing the file:
   `.gitignore` un-ignored exactly one path under `.claude/`, so
   `.claude/*` swallowed the hooks directory. A session could create the
   reminder, watch the hook work locally, commit, and ship nothing. So
   existing-on-disk is not the assertion worth making; tracked-by-git is.

WHAT THIS TEST DOES NOT CLAIM

It cannot prove a prompt will not appear. Permissions can also be forced to
`ask` on the claude.ai side -- an organization can set a connector tool to
`ask`, and then no local allow rule takes effect at all, in any mode. That
fix lives in the claude.ai connector settings, not in this repo, and nothing
here can see it.

What this checks is the floor that was breached three times: the rules are
spelled in a form that CAN match, and every file the hooks read is really
there.
"""

import json
import os
import re
import subprocess
import unittest

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
_SETTINGS = os.path.join(_ROOT, '.claude', 'settings.json')

# Servers whose writes happen unattended (board rows, letter grading), so a
# prompt on them is what strands a session. Each must be allowed under every
# casing the server could have been added under.
_MUST_ALLOW_BOTH_CASINGS = ('Notion', 'Resend')


def _load():
    with open(_SETTINGS, 'r', encoding='utf-8') as fh:
        return json.load(fh)


def _is_gitignored(rel_path):
    """True when git would refuse to track this path.

    Fails OPEN (returns False) when git cannot answer -- a source tarball
    with no .git directory should not fail the suite over an ignore rule
    that does not apply to it.
    """
    try:
        done = subprocess.run(
            ['git', 'check-ignore', '-q', rel_path],
            cwd=_ROOT, capture_output=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    # 0 = ignored, 1 = not ignored, anything else = git could not tell us.
    return done.returncode == 0


class AgentPermissionsAreRealTest(unittest.TestCase):
    def setUp(self):
        self.settings = _load()
        self.allow = list(self.settings.get('permissions', {}).get('allow', []))

    def test_settings_file_is_valid_json(self):
        # A malformed file fails open to "ask about everything", silently.
        self.assertIsInstance(self.settings, dict)
        self.assertIsInstance(self.allow, list)
        self.assertTrue(self.allow, '.claude/settings.json allows nothing')

    def test_no_mcp_rule_is_wildcard_only(self):
        """`mcp__X__*` alone is the bug. It needs a bare `mcp__X` beside it."""
        bare = {r for r in self.allow if re.fullmatch(r'mcp__[A-Za-z0-9_-]+', r)}
        wildcard_only = []
        for rule in self.allow:
            m = re.fullmatch(r'mcp__([A-Za-z0-9_-]+)__\*', rule)
            if m and 'mcp__%s' % m.group(1) not in bare:
                wildcard_only.append(rule)
        self.assertEqual(
            [], wildcard_only,
            'These allow rules are wildcard-only, which is what silently '
            'kept prompting. Add the bare server name too: %s' % (
                ', '.join('mcp__%s' % re.fullmatch(
                    r'mcp__([A-Za-z0-9_-]+)__\*', r).group(1)
                    for r in wildcard_only),
            ),
        )

    def test_no_mcp_rule_has_a_glob_in_the_server_name(self):
        """`mcp__*` and `mcp__*__thing` are skipped with a warning, not honored."""
        globbed = []
        for rule in self.allow:
            if not rule.startswith('mcp__'):
                continue
            parts = rule.split('__')
            server = parts[1] if len(parts) > 1 else ''
            if '*' in server or not server:
                globbed.append(rule)
        self.assertEqual(
            [], globbed,
            'An allow rule with a glob in the server segment is skipped '
            'entirely and auto-approves nothing: %s' % (globbed,),
        )

    def test_unattended_servers_are_allowed_in_both_casings(self):
        """The server segment is case-sensitive; the install name may be either."""
        for server in _MUST_ALLOW_BOTH_CASINGS:
            for spelling in (server, server.lower()):
                self.assertIn(
                    'mcp__%s' % spelling, self.allow,
                    'Writes to %s run while nobody is watching, so a prompt '
                    'strands the session. `mcp__%s` is missing, and the '
                    'server segment is case-sensitive.' % (server, spelling),
                )

    def test_every_file_a_hook_reads_exists(self):
        """The hook that cats a missing file ran on every turn for two days."""
        raw = json.dumps(self.settings.get('hooks', {}))
        referenced = re.findall(r'\$CLAUDE_PROJECT_DIR/([^"\'\s]+)', raw)
        self.assertTrue(
            referenced,
            'No hook reads a repo file; if that is now true on purpose, '
            'delete this test with the hook.',
        )
        for rel in referenced:
            rel = rel.rstrip('\\"')
            path = os.path.join(_ROOT, rel)
            self.assertTrue(
                os.path.isfile(path),
                'A hook reads %s every turn and that file does not exist.'
                % (rel,),
            )
            self.assertFalse(
                _is_gitignored(rel),
                'A hook reads %s every turn, but .gitignore excludes it, so '
                'it works on the machine that wrote it and ships to nobody.'
                % (rel,),
            )

    def test_the_every_turn_reminder_still_says_the_voice_rule(self):
        """An empty reminder file would pass the existence check and say nothing."""
        path = os.path.join(_ROOT, '.claude', 'hooks', 'every-turn.md')
        with open(path, 'r', encoding='utf-8') as fh:
            body = fh.read()
        self.assertGreater(len(body.strip()), 80, 'reminder is effectively empty')
        low = body.lower()
        for token in ('short', 'et'):
            self.assertIn(token, low)


if __name__ == '__main__':
    unittest.main()
