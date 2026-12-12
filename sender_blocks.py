"""Per-user sender blocks for the briefing pipeline.

One instance = one run. Each mailbox owner's blocked_senders and
blocked_domains are read once and matched against the real address in a
From value: an exact blocked address, or an exactly blocked domain using the
same normalisation as Database.is_sender_blocked. Never a substring, never
the display name, never a lookalike domain.
"""
import re
from email.utils import parseaddr

from sender_utils import extract_domain

_BRACKETED = re.compile(r'<\s*([^<>\s]+@[^<>\s]+)\s*>\s*$')


def sender_address(raw):
    """The address a message was sent from, lowercased; '' when unreadable."""
    text = str(raw or '').strip()
    # parseaddr gives up on an unquoted "Last, First <a@b.org>", so the
    # bracketed address wins when there is one.
    match = _BRACKETED.search(text)
    addr = (match.group(1) if match else parseaddr(text)[1]).strip().lower()
    local, _, domain = addr.partition('@')
    return addr if local and domain and '@' not in domain else ''


class SenderBlocks:
    def __init__(self, db):
        self.db = db
        self._rules = {}

    def _load(self, user_id):
        key = str(user_id or '')
        if key not in self._rules:
            try:
                addresses = frozenset(
                    a for a in (str(r.get('sender_email') or '').strip().lower()
                                for r in (self.db.get_blocked_senders(key) or [])) if a)
                domains = frozenset(
                    d for d in (str(r.get('domain') or '').strip().lower().lstrip('@')
                                for r in (self.db.get_blocked_domains(key) or [])) if d)
            except Exception as exc:
                # Fail open like Database.is_sender_blocked: a broken read
                # must not stop the letter.
                print(f'[sender-blocks] block list unreadable for {key}: '
                      f'{type(exc).__name__}')
                addresses = domains = frozenset()
            self._rules[key] = (addresses, domains)
        return self._rules[key]

    def is_blocked(self, user_id, sender):
        addresses, domains = self._load(user_id)
        if not addresses and not domains:
            return False
        addr = sender_address(sender)
        if not addr:
            return False
        if addr in addresses:
            return True
        return bool(domains) and (addr.rsplit('@', 1)[1] in domains
                                  or extract_domain(addr) in domains)

    def exclude_for(self, user_id):
        """Intake predicate for one mailbox; None when its owner blocks nobody."""
        addresses, domains = self._load(user_id)
        if not addresses and not domains:
            return None
        return lambda email: self.is_blocked(
            user_id, (email or {}).get('sender') if isinstance(email, dict) else '')

    def drop_blocked(self, rows, owner_id):
        """Rows (gathered emails or saved items) minus those from a sender
        their mailbox owner blocked. Returns `rows` itself when nothing goes."""
        if not rows:
            return rows
        kept = [row for row in rows if not (
            isinstance(row, dict) and self.is_blocked(
                row.get('source_mailbox_user_id') or owner_id,
                row.get('sender') or row.get('source_sender')))]
        return rows if len(kept) == len(rows) else kept


def block_domain_for_rollout(db, user_id, domain):
    """Block one domain for one user by hand. Returns a receipt that records
    whether this call created the block, so undoing the rollout can never
    remove a block the family already had."""
    normalized = str(domain or '').strip().lower().lstrip('@')
    if not user_id or not normalized or '@' in normalized or ' ' in normalized:
        raise ValueError('need a user id and a bare domain')
    existed = any(
        str(r.get('domain') or '').strip().lower() == normalized
        for r in (db.get_blocked_domains(user_id) or []))
    block_id = db.block_domain(user_id, normalized)
    return {'user_id': user_id, 'domain': normalized, 'block_id': block_id,
            'created': bool(block_id) and not existed}


def undo_rollout_block(db, receipt):
    """Remove the block a rollout created, by its own row id. Leaves alone a
    block that was already there, or one that is no longer the same row."""
    if not receipt.get('created') or not receipt.get('block_id'):
        return False
    still_ours = any(
        r.get('id') == receipt['block_id']
        and str(r.get('domain') or '').strip().lower() == receipt['domain']
        for r in (db.get_blocked_domains(receipt['user_id']) or []))
    if not still_ours:
        return False
    db.unblock_domain(receipt['user_id'], receipt['block_id'])
    return True
