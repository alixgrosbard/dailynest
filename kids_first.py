"""Pre-auth kids for signup.

Start used to hop straight to Google on Search (PR 77, 2026-08-20). The
intended order is kids, then Gmail. Until OAuth creates the account, the
answers live in the Flask session so a Google deny does not make her retype.

Kid names never go in a query string. Instagram → Safari uses the existing
opaque handoff token stash.
"""
import secrets

PENDING_KIDS_KEY = 'pending_kids'
PENDING_KIDS_DONE_KEY = 'pending_kids_done'
MAX_KIDS = 8


def get_pending_kids(session_like) -> list:
    kids = (session_like or {}).get(PENDING_KIDS_KEY)
    if not isinstance(kids, list):
        return []
    return kids


def has_pending_kids(session_like) -> bool:
    return bool(get_pending_kids(session_like))


def kids_step_done(session_like) -> bool:
    """True when she tapped That's everyone after saving at least one kid."""
    return bool((session_like or {}).get(PENDING_KIDS_DONE_KEY))


def kids_ready_for_gmail(session_like) -> bool:
    """Connect Gmail only after at least one kid is on the shelf.

    Skip used to set pending_kids_done with zero kids. That is no longer
    enough. Name, school, and grade have to be saved first.
    """
    return has_pending_kids(session_like)


def mark_kids_done(session_like) -> None:
    session_like[PENDING_KIDS_DONE_KEY] = True


def clear_pending_kids(session_like) -> None:
    session_like.pop(PENDING_KIDS_KEY, None)
    session_like.pop(PENDING_KIDS_DONE_KEY, None)


def _new_kid_id() -> str:
    return secrets.token_hex(4)


def add_pending_kid(session_like, kid: dict) -> bool:
    """Append a validated kid. Returns False if the shelf is full."""
    kids = list(get_pending_kids(session_like))
    if len(kids) >= MAX_KIDS:
        return False
    row = dict(kid)
    row['id'] = row.get('id') or _new_kid_id()
    kids.append(row)
    session_like[PENDING_KIDS_KEY] = kids
    return True


def remove_pending_kid(session_like, kid_id: str) -> bool:
    kid_id = (kid_id or '').strip()
    if not kid_id:
        return False
    kids = get_pending_kids(session_like)
    kept = [k for k in kids if (k.get('id') or '') != kid_id]
    if len(kept) == len(kids):
        return False
    session_like[PENDING_KIDS_KEY] = kept
    return True


def newest_school(session_like):
    """(school, name) of the last saved kid, for the second-kid prefill."""
    kids = get_pending_kids(session_like)
    if not kids:
        return None, None
    last = kids[-1]
    school = (last.get('school') or '').strip() or None
    name = (last.get('name') or '').strip() or None
    return school, name


def is_leftover_school_prefill(kid, session_like) -> bool:
    """That's everyone after kid 1 posts the prefilled school, blank name.

    The second-kid form copies the last school into the input. Tapping
    That's everyone then looks like a half-typed kid (school, no name),
    and missing-field checks used to block Connect Gmail. A new school,
    a grade, a nickname, or a program means she started kid 2.
    """
    if not isinstance(kid, dict):
        return False
    if (kid.get('name') or '').strip():
        return False
    if kid.get('grade') is not None:
        return False
    if kid.get('nicknames'):
        return False
    if kid.get('programs'):
        return False
    school = (kid.get('school') or '').strip()
    saved, _ = newest_school(session_like)
    return bool(school) and bool(saved) and school == saved


def stash_payload(session_like) -> dict:
    """Kids blob for the in-app token stash. Not a URL query string."""
    out = {}
    kids = get_pending_kids(session_like)
    if kids:
        out['_pending_kids'] = kids
    if kids_step_done(session_like):
        out['_pending_kids_done'] = '1'
    return out


def restore_from_stash(session_like, payload) -> list:
    """Write stashed kids back into the session. Returns restored keys."""
    restored = []
    if not isinstance(payload, dict):
        return restored
    raw = payload.get('_pending_kids')
    if isinstance(raw, list):
        session_like[PENDING_KIDS_KEY] = raw
        restored.append(PENDING_KIDS_KEY)
    if (payload.get('_pending_kids_done') or '') == '1':
        session_like[PENDING_KIDS_DONE_KEY] = True
        restored.append(PENDING_KIDS_DONE_KEY)
    return restored


def commit_pending_kids(db, user_id, session_like) -> int:
    """Write session kids onto the new account. Clears the shelf.

    add_child already dedups by name, so a returning Google account that
    walked through Start does not mint a second Emma.
    """
    kids = get_pending_kids(session_like)
    done = kids_step_done(session_like)
    n = 0
    for kid in kids:
        name = (kid.get('name') or '').strip()
        if not name:
            continue
        nicknames = kid.get('nicknames') or None
        if isinstance(nicknames, str):
            nicknames = [nicknames]
        programs = kid.get('programs') or None
        db.add_child(
            user_id, name,
            school=(kid.get('school') or '').strip() or None,
            nicknames=nicknames,
            grade=kid.get('grade'),
            programs=programs or None,
        )
        n += 1
    if done:
        try:
            db.mark_roster_confirmed(user_id)
        except Exception as e:
            print(f"[kids-first] mark_roster_confirmed failed: {e!r}")
    clear_pending_kids(session_like)
    return n
