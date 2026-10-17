"""Review guard for the named email entry points, not a delivery-policy engine.

Only Git-tracked Python outside tests/ and eval/ is scanned. Scripts are
included. This detects syntactic calls to the named helpers, including import
aliases, simple local assignments of named helpers, and attribute calls. It does not trace callbacks,
getattr, arbitrary HTTP/SMTP transports, or whether any branch runs in
production. The reviewed manifest documents recipient intent separately.
"""

import ast
from collections import Counter
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'tests/fixtures/founder_alert_sender_inventory.json'
CALLEES = frozenset({
    'send_email', 'send_customer_email', 'send_alert_email', '_send_admin_alert',
    'enqueue_account_alert', 'queue_signup_alert', 'queue_gmail_status_alert',
    'queue_recovery_alert', 'queue_delivery_failure_alert',
    'send_founder_alert', 'retry_founder_alert',
})
CATEGORIES = {'founder', 'customer', 'mixed', 'manual-test', 'transport'}


def _import_bindings(nodes):
    """Imports in this lexical scope, including conditional import statements."""
    bindings = {}
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bindings[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                bindings[alias.asname or alias.name.split('.')[0]] = alias.name
        elif isinstance(node, ast.Assign):
            value = node.value
            name = (bindings.get(value.id, value.id) if isinstance(value, ast.Name)
                    else value.attr if isinstance(value, ast.Attribute) else '')
            if name.split('.')[-1] in CALLEES:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        bindings[target.id] = name
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bindings.update(_import_bindings(ast.iter_child_nodes(node)))
    return bindings


def sender_sites(source):
    """Count (enclosing qualname, canonical helper name); line moves are benign."""
    tree = ast.parse(source)
    counts = Counter()

    class Scan(ast.NodeVisitor):
        def __init__(self):
            self.names = []
            self.aliases = [_import_bindings(tree.body)]

        def visit_Call(self, node):
            target = node.func
            if isinstance(target, ast.Name):
                callee = self.aliases[-1].get(target.id, target.id).split('.')[-1]
            elif isinstance(target, ast.Attribute):
                callee = target.attr
            else:
                callee = None
            if callee in CALLEES:
                counts[('.'.join(self.names) or '<module>', callee)] += 1
            self.generic_visit(node)

        def visit_FunctionDef(self, node):
            # Decorators/default expressions execute in the enclosing scope.
            for expression in [*node.decorator_list, *node.args.defaults,
                               *[d for d in node.args.kw_defaults if d is not None]]:
                self.visit(expression)
            aliases = dict(self.aliases[-1])
            for argument in [*node.args.posonlyargs, *node.args.args,
                             *node.args.kwonlyargs, node.args.vararg, node.args.kwarg]:
                if argument is not None:
                    aliases.pop(argument.arg, None)
            aliases.update(_import_bindings(node.body))
            self.aliases.append(aliases)
            self.names.append(node.name)
            for statement in node.body:
                self.visit(statement)
            self.names.pop()
            self.aliases.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, node):
            self.names.append(node.name)
            self.aliases.append({**self.aliases[-1], **_import_bindings(node.body)})
            for statement in node.body:
                self.visit(statement)
            self.aliases.pop()
            self.names.pop()

    Scan().visit(tree)
    return counts


def repository_sender_sites():
    paths = subprocess.check_output(
        ['git', 'ls-files', '-z', '--', '*.py'], cwd=ROOT).decode().split('\0')
    counts = Counter()
    for name in paths:
        if not name or name.startswith(('tests/', 'eval/')):
            continue
        for (qualname, callee), count in sender_sites((ROOT / name).read_text()).items():
            counts[(name, qualname, callee)] = count
    return counts


def test_detector_catches_aliases_attributes_and_nested_helpers():
    source = '''
from email_service import send_email as deliver
import notifications as notices
def parent():
    deliver('customer', 'subject', 'body')
    notices.send_alert_email('subject', 'body')
    def nested():
        from founder_notify import queue_signup_alert as queue
        queue(db, user)
        deliver('founder', 'subject', 'body')
    return nested
class Worker:
    async def run(self):
        client.send_email('recipient')
_send_admin_alert('subject', 'body')
'''
    assert sender_sites(source) == {
        ('parent', 'send_email'): 1,
        ('parent', 'send_alert_email'): 1,
        ('parent.nested', 'queue_signup_alert'): 1,
        ('parent.nested', 'send_email'): 1,
        ('Worker.run', 'send_email'): 1,
        ('<module>', '_send_admin_alert'): 1,
    }


def test_detector_counts_new_calls_without_treating_line_moves_as_new_sites():
    original = 'def run():\n    send_email(to, subject, body)\n'
    assert sender_sites('\n\n' + original) == sender_sites(original)
    added = original + '    send_email(other, subject, body)\n'
    assert sender_sites(added) == {('run', 'send_email'): 2}
    assert sender_sites(added) != sender_sites(original)


def test_detector_catches_simple_conditional_sender_assignment():
    source = '''
def send_probe(sender=None):
    if sender is None:
        from notifications import send_alert_email
        sender = send_alert_email
    sender('subject', 'body')
'''
    assert sender_sites(source) == {('send_probe', 'send_alert_email'): 1}


def test_detector_does_not_leak_local_import_alias_or_count_references():
    source = '''
def first():
    from email_service import send_email as deliver
    deliver(to, subject, body)
def second(deliver):
    deliver(to, subject, body)
unused = 'send_email(to, subject, body)'
reference = send_email
'''
    assert sender_sites(source) == {('first', 'send_email'): 1}


def test_named_email_send_sites_have_reviewed_classifications():
    manifest = json.loads(MANIFEST.read_text())
    expected = Counter()
    for entry in manifest['sites']:
        key = (entry['module'], entry['qualname'], entry['callee'])
        assert key not in expected, f'Duplicate reviewed send site: {key}'
        assert entry['classification'] in CATEGORIES, entry
        assert entry['policy'].strip(), f'Send site needs a recipient/policy note: {key}'
        assert isinstance(entry['count'], int) and entry['count'] > 0, entry
        expected[key] = entry['count']
    actual = repository_sender_sites()
    assert actual == expected, (
        'Email send paths changed. Review recipient intent and alert policy, then '
        'update tests/fixtures/founder_alert_sender_inventory.json. '
        f'Added/increased: {dict(actual - expected)}; '
        f'Removed/decreased: {dict(expected - actual)}')


def test_owned_automatic_founder_paths_do_not_bypass_durable_queue():
    manifest = json.loads(MANIFEST.read_text())
    owned = {
        'web_server.py', 'dress_rehearsal.py', 'drip_scheduler.py',
        'first_letter_read.py', 'oneshot_qa.py', 'parked_letter_review.py',
        'source_link_cleanup.py',
    }
    direct = {'send_email', 'send_alert_email'}
    bypasses = [
        (entry['module'], entry['qualname'], entry['callee'])
        for entry in manifest['sites']
        if entry['module'] in owned
        and entry['callee'] in direct
        and entry['classification'] == 'founder'
    ]
    assert bypasses == []
