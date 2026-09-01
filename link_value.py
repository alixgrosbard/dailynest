"""Does the link reader ever earn its keep?

Measurement only. Writes nothing, sends nothing, changes no letter.

The camp link reader shipped 2026-08-26. It follows up to eight links
out of an email and appends what it finds to the body the writer reads.
It logs how many CHARACTERS it pulled and has never, once, logged
whether any of those characters reached a parent. On 2026-09-01 that
same reader was measured pulling 168KB from Ulta Beauty and re-reading
DailyNest's own past briefings, inside letters that had started crossing
the watchdog's timeout, and the honest answer to "is this worth it?" was
that nobody knew.

Founder, same day: "we don't need all these links!! did we ever even
check them at all before?"

THE TEST. A fetch EARNED its cost only if a row the parent can see
contains something that was ONLY in the fetched page -- not in the email
body we already had. If the email said it too, the fetch bought nothing.

So at fetch time we keep the tokens that are unique to the fetched text,
and after the letter is built we ask whether any row uses them.

Deliberately conservative in the direction that keeps the feature:
  * A rare token shared with the body counts as NOT from the link.
  * Two tokens must land, not one, so a coincidence is not a credit.
  * Anything unreadable is scored as no-credit-either-way, never as a win.

Read one night of `[link-value]` lines and the decision makes itself:
tighten it, gate it on the family's own schools and camps, or delete it.

ONE CAVEAT, AND IT MATTERS. This runs on the rows the WRITER produced,
which is one step before the letter that ships -- the checker can still
hide a row afterwards. So `earned` is an UPPER BOUND and must be
confirmed against the delivered Resend HTML before it counts for
anything (house rule: grade the letter she actually got, never a local
view of it). `wasted` needs no confirmation: a row the writer never
wrote cannot turn up in the letter later. The waste number is the
trustworthy half, and waste is the question being asked.

SUNSET: this is a decision instrument, not a feature. Delete it once the
call is made -- and delete the link reader with it if the answer is that
it never earned anything.
"""

import os
import re
import threading

# message_id -> {'sender','subject','tokens': set, 'chars': int}
_fetches = {}
_lock = threading.Lock()

_MAX_TRACKED = 400

_WORD = re.compile(r"[a-z0-9][a-z0-9'\-/]{3,}", re.I)

# Words too common to prove anything. Not a spam list -- a "this token
# appearing in a row tells us nothing about where it came from" list.
_GENERIC = frozenset("""
about after again all also always another any are around available back
because been before being below best both bring but came can click come
coming could date dates day days did does doing done down during each
early email end even ever every first for form free from full get give
going good got had has have here home hour hours how info information
into join just keep know last late later learn like link list little
long look made make many may more most much must need new news next
not note now number off offer once one online only open other our out
over own page part per place please plus read ready register
registration reply right same see send session sessions set several
she should show sign since site some soon start still such sure take
team than that the their them then there these they this those through
time times today too top two under until update updates use very view
visit want was way week weeks well were what when where which while
who why will with within without work would year years you your
""".split())


def audit_enabled() -> bool:
    """LINK_VALUE_AUDIT kill switch, unset = ON. Log-only either way."""
    raw = (os.environ.get('LINK_VALUE_AUDIT') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _tokens(text) -> set:
    if not isinstance(text, str) or not text:
        return set()
    return {w.lower() for w in _WORD.findall(text)} - _GENERIC


def record(message_id, sender, subject, body_before, appended):
    """Remember what this fetch added that the email did not already say.

    Fails silent: a measurement must never be able to break a letter.
    """
    try:
        if not audit_enabled() or not appended or not message_id:
            return
        unique = _tokens(appended) - _tokens(body_before)
        with _lock:
            if len(_fetches) >= _MAX_TRACKED:
                return
            _fetches[str(message_id)] = {
                'sender': (sender or '')[:60],
                'subject': (subject or '')[:60],
                'tokens': unique,
                'chars': len(appended),
            }
    except Exception:
        pass


def _row_text(row) -> str:
    if not isinstance(row, dict):
        return ''
    parts = [row.get('title'), row.get('description'), row.get('why'),
             row.get('task'), row.get('detail')]
    return ' '.join(p for p in parts if isinstance(p, str))


def audit(user_email, parsed, min_hits: int = 2):
    """One line per letter: did any fetched page reach the parent?

    Returns the summary dict for tests; logging is the product.
    """
    out = {'fetches': 0, 'chars': 0, 'earned': 0, 'wasted': 0,
           'senders_earned': [], 'senders_wasted': []}
    try:
        if not audit_enabled():
            return out
        with _lock:
            snapshot = dict(_fetches)
            _fetches.clear()
        if not snapshot:
            return out
        rows = []
        if isinstance(parsed, dict):
            for key in ('events', 'actions', 'action_items',
                        'must_know', 'worth_knowing'):
                val = parsed.get(key)
                if isinstance(val, list):
                    rows.extend(val)
        row_tokens = set()
        for r in rows:
            row_tokens |= _tokens(_row_text(r))

        for _mid, f in snapshot.items():
            out['fetches'] += 1
            out['chars'] += f['chars']
            hits = f['tokens'] & row_tokens
            if len(hits) >= min_hits:
                out['earned'] += 1
                out['senders_earned'].append(f['sender'])
            else:
                out['wasted'] += 1
                out['senders_wasted'].append(f['sender'])

        # stage=writer_rows is not a formality. These are the rows the
        # WRITER produced; the checker can still hide one, and the
        # renderer can still trim it. So `earned` is an UPPER BOUND on
        # what a parent actually saw. House rule (founder, 2026-08-25):
        # grade the Resend HTML, never a local view of the letter. Any
        # earned hit must be confirmed against the delivered HTML before
        # it counts toward keeping this feature. `wasted` needs no such
        # confirmation -- a row the writer never wrote cannot appear
        # later -- so the waste number is the trustworthy half.
        print(f"[link-value] stage=writer_rows "
              f"user={(user_email or '')[:40]} "
              f"fetches={out['fetches']} earned_upper_bound={out['earned']} "
              f"wasted={out['wasted']} chars={out['chars']} "
              f"rows={len(rows)} "
              f"wasted_senders={out['senders_wasted'][:6]}")
    except Exception as e:  # noqa: BLE001 -- never break a letter
        print(f"[link-value] audit skipped (non-fatal): {e}")
    return out


def reset():
    """Between users, so one family's fetches cannot be credited to the
    next family's rows."""
    with _lock:
        _fetches.clear()
