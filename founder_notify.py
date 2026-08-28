"""Whether a founder ops email should actually send.

Quiet is the new default. Unknown kinds still email — a brand-new alarm
must never be swallowed because nobody added it to a list.

Rollback = revert this module and the call sites. There is no flag.
"""

WHY_PREFIX = 'Why this emailed you: '

# Nice-to-know, duplicates, and dead product. Real alarms are NOT here.
# new_signup and the SMS tonight recap stay loud — she asked for both.
QUIET = frozenset({
    'blog_ideas',
    'blog_published',
    'blog_live',
    'blog_weekly_pick',
    'blog_draft_ready',
    'blog_publish_reminder',
    'blog_schedule_nudge',
    'waitlist_signup',
    'oneshot_new_user',
    'cutover_progress',
    'dress_rehearsal_clean',
    'headline_review',
})


def should_email(kind):
    """Unknown / blank kinds send. Only named noise is quiet."""
    return (kind or '').strip() not in QUIET


def note_quiet(kind, subject=''):
    print(f'[founder-notify] quiet kind={kind} subject={subject!r}')


def with_why(body, reason):
    """Put the reason she had to open this at the top. Once."""
    reason = (reason or '').strip()
    body = body or ''
    if not reason:
        return body
    if body.lstrip().startswith(WHY_PREFIX):
        return body
    return '%s%s\n\n%s' % (WHY_PREFIX, reason, body)


def cutover_wave_needs_email(summary):
    """Halt, crash, a halt that did not save, or a family stuck twice."""
    summary = summary or {}
    skipped = summary.get('skipped')
    if skipped in ('halted', 'crashed'):
        return True
    if summary.get('halted') and skipped != 'caught_up':
        return True
    if summary.get('halt_persist_failed'):
        return True
    if summary.get('sticky_misses'):
        return True
    return False


def cutover_why(summary):
    summary = summary or {}
    skipped = summary.get('skipped')
    if skipped == 'crashed':
        return ('The overnight move crashed. Families who should have '
                'switched did not.')
    if summary.get('halt_persist_failed') and not summary.get('halted'):
        return ('The overnight move should have stopped, but that did '
                'not save. It will try again tomorrow unless you look.')
    sticky = summary.get('sticky_misses') or []
    if sticky and not summary.get('halted') and skipped != 'halted':
        n = len(sticky)
        return ('%d %s stuck on the same miss twice. Re-checking will '
                'not fix it — they need a call.'
                % (n, 'family is' if n == 1 else 'families are'))
    return ('The overnight move stopped. Nobody else switches until '
            'you say go. Board: https://dailynest.io/admin/oneshot-cutover')


def _fixer_crashed(result):
    cards = (result or {}).get('cards') or []
    return any((c or {}).get('fix_error') for c in cards)


def dress_rehearsal_needs_email(result):
    """A clean practice run is a log line. A broken tomorrow is not."""
    result = result or {}
    subject = (result.get('subject') or '').lower()
    if 'nobody double-checked' in subject:
        return True
    if 'would not write' in subject:
        return True
    if 'need a look' in subject:
        return True
    if _fixer_crashed(result):
        return True
    return False


def dress_rehearsal_why(result):
    result = result or {}
    subject = (result.get('subject') or '').lower()
    if 'nobody double-checked' in subject:
        return ('Nobody re-read tomorrow\'s letters, so a bad one could '
                'ship.')
    if 'would not write' in subject:
        return 'A family would get nothing tomorrow.'
    if 'need a look' in subject:
        return 'A tomorrow letter would go out with a real problem.'
    if _fixer_crashed(result):
        return ('The fixer that cleans tomorrow\'s letters crashed. '
                'That is a bug, not a quiet night.')
    return 'Tomorrow\'s practice run found something that needs you.'
