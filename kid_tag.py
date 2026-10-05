"""ONE RULE FOR EVERY KID TAG IN A DIGEST 2.0 LETTER (founder 2026-09-21).

Off Meg Vlasto's Sunday letter delivered 2026-09-20 (Resend HTML): "why
would school closed just be Eddie? We set it so it is blank when unsure.
She has 3 kids at the same school." This was the tenth or so attempt at
the same rule, and every earlier one lived somewhere a row could route
around: the 1.0 parser, a promoter, the checker, a closure-only pass.

So the rule is ONE pure function, ``decide``, and it is applied at BOTH
ends of the pipe by name (the measurement-parity idiom):

  * ``oneshot_digest._one_brain_audit_kid_pills`` runs it over every row
    after every fold and again before persist, so the STORED label stops
    carrying a name nothing proved into tomorrow's letter;
  * ``digest_sender._v2_resolve_pill`` runs it once more on the row it is
    about to print, so whatever path a row arrived by -- writer, store,
    calendar, checker, fold, a re-injection net -- the printed pill obeys
    the rule. The renderer is the only place every rendered row is
    guaranteed to pass.

The rule:

  * A SINGLE kid's name only when THIS ROW'S own evidence names that kid:
    the name or a parent-typed nickname in the title, detail, place, the
    sender's verbatim subject or the writer's cited quote; a grade or
    division that fits exactly one registered kid; a parent-typed
    activity, camp, programme or class code only one kid is signed up
    for; a school only one registered kid attends; or a published
    calendar that says who it is for.
  * FAMILY, or all the kids' names, when the words say the whole
    household -- and a whole-school day (a closure, or an all-school
    title) at a school two or more registered kids attend is NEVER one
    kid, whatever name a fold left on it.
  * Otherwise BLANK. Blank is the default and the safest. The renderer
    prints no pill for it. The rule never FILLS a name.

Never touched: a curated row, a parent's own retag.
"""
import json
import re


# A grade or a division in the row's own words says the row is one SLICE
# of the school, not the whole of it -- "Kindergarten closed Friday for
# screening" is one kid's day, and the writer read the kid off the grade
# exactly the way we want it to. Deliberately narrow: a bare "Middle" or
# "Lower" is half the school names in New York ("Fieldston Middle"), so
# the school's own name is subtracted before this is read and a division
# word only counts with "school" or "division" behind it.
_KID_SCOPE_WORD_RE = re.compile(
    r"\b(?:pre-?k|kindergarten|nursery|"
    r"\d{1,2}(?:st|nd|rd|th)\s+grade|grades?\s+\d{1,2}|"
    r"(?:lower|middle|upper)\s+(?:school|division)|"
    r"\d{1,2}[a-z]\b|k-\d{1,2})\b", re.I)

# Values that mean "no kid named", in either spelling the pipeline uses.
BLANK_VALUES = frozenset({'', 'unknown', 'none', '?', 'n/a'})
FAMILY_VALUES = frozenset({'family', 'both', 'all', 'everyone', 'household'})

# The label written for "blank". The one-brain renderer prints no pill
# for it; `_normalize_child_one_brain` already spells blank this way.
BLANK = 'Unknown'


def evidence_text(row, text_key=''):
    """Everything THIS ROW says about itself.

    The kid tag is judged on the row's own evidence and nothing else: its
    title, its detail line, its place, the sender's verbatim subject, and
    any quote the writer cited from the source mail. Yesterday's pill is
    not evidence; neither is a sibling row.
    """
    keys = ('title', 'task', 'change', 'item', 'description', 'location',
            'source_subject', 'source_quote', 'quote', 'evidence',
            'source_excerpt', '_kid_evidence')
    if text_key and text_key not in keys:
        keys = (text_key,) + keys
    return ' '.join(str(row.get(k) or '') for k in keys)


def row_title(row, text_key=''):
    return str(row.get(text_key) or row.get('title') or row.get('task')
               or row.get('change') or row.get('item') or '')


def roster_firsts(children):
    """Registered first names, in roster order, deduped."""
    out = []
    seen = set()
    for child in children or []:
        if not isinstance(child, dict):
            continue
        name = str(child.get('name') or '').strip()
        first = name.split()[0] if name else ''
        if first and first.lower() not in seen:
            seen.add(first.lower())
            out.append(first)
    return out


def registered_schools(children):
    """{canonical school key: [registered first names]}."""
    import school_calendar as _sc
    out = {}
    for child in children or []:
        if not isinstance(child, dict):
            continue
        name = str(child.get('name') or '').strip()
        school = str(child.get('school') or '').strip()
        key = _sc.school_key(school) if school else ''
        if name and key:
            out.setdefault(key, []).append(name.split()[0])
    return out


def calendar_audience(row, roster):
    """Registered first names the published calendar itself names."""
    audience = row.get('_school_calendar_children')
    if not isinstance(audience, list):
        try:
            audience = json.loads(row.get('school_calendar_audience') or '[]')
        except (TypeError, ValueError):
            audience = []
    if not isinstance(audience, list):
        return []
    want = {str(n or '').strip().split()[0].lower()
            for n in audience if str(n or '').strip()}
    return [first for first in roster if first.lower() in want]


def _scope_words(row, text_key, children):
    """The row's words with every school name subtracted.

    A school's own name carries division words ("Fieldston Middle",
    "Riverside Lower School") that say nothing about which child this row
    is for. Reading them as scope is how the anchor row kept its pill.
    """
    words = evidence_text(row, text_key)
    title = row_title(row, text_key)
    names = [str(row.get('location') or ''),
             str(row.get('_school_calendar_key') or ''),
             str(row.get('school_calendar_key') or '')]
    if ':' in title:
        names.append(title.split(':', 1)[0])
    for child in children or []:
        if isinstance(child, dict):
            names.append(str(child.get('school') or ''))
    for name in names:
        name = ' '.join(str(name or '').split()).strip()
        if len(name) < 3:
            continue
        words = re.sub(re.escape(name), ' ', words, flags=re.I)
    return words


def named_school_kid(row, text_key, children, roster):
    """The registered first name of the only kid at the school this row names.

    The mirror of the school-wide rule, and the same evidence read the
    other way: "No school - Rosh Hashanah" at Riverside Day School is
    Cal's day when Cal is the only registered kid at Riverside. Two
    siblings there and it proves nothing. Returns '' on anything it
    cannot place.
    """
    import school_calendar as _sc
    schools = registered_schools(children)
    title = row_title(row, text_key)
    candidates = [row.get('_school_calendar_key'),
                  row.get('school_calendar_key'),
                  row.get('location')]
    if ':' in title:
        candidates.append(title.split(':', 1)[0])
    for candidate in candidates:
        candidate = str(candidate or '').strip()
        if not candidate:
            continue
        names = schools.get(_sc.school_key(candidate)) or []
        if len(names) == 1:
            first = names[0]
            return next((n for n in roster if n.lower() == first.lower()), '')
    return ''


def school_wide_label(row, text_key, children, pill_kids, roster):
    """A whole-school day at a school two registered kids attend is NEVER
    one kid's row.

    Returns the label the row should wear -- Family when every registered
    kid is in scope, otherwise the names of the kids who are -- or None
    when the row is not provably school-wide.
    """
    import school_calendar as _sc
    from attribution_rules import is_all_school_title

    title = row_title(row, text_key)
    kind = row.get('_school_calendar_kind') or _sc.classify(title)
    all_school = is_all_school_title(title)
    if kind != 'no_school' and not all_school:
        return None
    # A title that SAYS whole-school (Homecoming, Field Day, All-School
    # Shabbat) is not narrowed by a class code in its detail line: "RSVP
    # from the 4S weekly announcements" says where the note came from,
    # not who the day is for (Meg Vlasto, delivered 2026-09-22). A
    # closure, whose title says nothing about scope, still reads every
    # word, so "Kindergarten closed Friday" stays one kid's day.
    scope_row = {'title': title, 'location': row.get('location'),
                 '_school_calendar_key': row.get('_school_calendar_key'),
                 'school_calendar_key': row.get('school_calendar_key')} \
        if all_school else row
    if _KID_SCOPE_WORD_RE.search(_scope_words(scope_row, 'title', children)):
        return None

    schools = registered_schools(children)
    names = calendar_audience(row, roster)
    if len(names) < 2:
        key = ''
        candidates = [row.get('_school_calendar_key'),
                      row.get('school_calendar_key'),
                      row.get('location')]
        if ':' in title:
            candidates.append(title.split(':', 1)[0])
        for candidate in candidates:
            candidate = str(candidate or '').strip()
            if candidate and _sc.school_key(candidate) in schools:
                key = _sc.school_key(candidate)
                break
        if not key and pill_kids:
            for child in children or []:
                if not isinstance(child, dict):
                    continue
                first = str(child.get('name') or '').strip().split()[:1]
                if first and first[0].lower() in pill_kids:
                    key = _sc.school_key(str(child.get('school') or '').strip())
                    break
        names = [n for n in roster
                 if n.lower() in {m.lower() for m in (schools.get(key) or ())}]
    if len(names) < 2:
        return None
    return 'Family' if len(names) == len(roster) else ','.join(names)


def pill_of(row):
    """The kid label as written, whichever field carries it."""
    return str(row.get('child') or row.get('child_name') or '').strip()


def is_protected(row):
    """A person already answered this question."""
    import row_hygiene as _rh
    return bool(_rh.is_curated(row) or row.get('kid_write_source') == 'user')


def decide(row, children, text_key=''):
    """The label this row may wear, or None to leave it exactly as is.

    Pure: reads the row, never writes it. Returns BLANK for a claim the
    row cannot prove, 'Family' / 'A,B' for a whole-school or whole-house
    row, and None when the current label already obeys the rule (or the
    row is protected). Fail-open: any error returns None.
    """
    try:
        if not isinstance(row, dict) or is_protected(row):
            return None
        import row_hygiene as _rh
        from attribution_rules import (
            _roster_first_names_in_text, attribution_ok_for_child,
            unique_kid_from_registered_program)

        roster_children = [c for c in (children or []) if isinstance(c, dict)
                           and str(c.get('name') or '').strip()]
        roster = roster_firsts(roster_children)
        pill = pill_of(row)
        title = row_title(row, text_key)
        words = evidence_text(row, text_key)
        kids = _rh.kid_set(pill)
        named = {n.lower()
                 for n in _roster_first_names_in_text(words, roster_children)}

        wide = school_wide_label(row, text_key, roster_children, kids, roster)
        if wide is not None and len(named) != 1:
            # School-wide beats whatever one name rode in on the fold. A
            # row whose own words name exactly one kid is left alone --
            # the letter must not contradict itself.
            return None if wide == pill else wide
        if pill.lower() in BLANK_VALUES:
            return None
        proved = attribution_ok_for_child(
            pill, row.get('source_subject') or '', title,
            ' '.join(str(row.get(k) or '') for k in (
                'description', 'location', 'source_quote',
                'quote', 'evidence', 'source_excerpt', '_kid_evidence')),
            roster_children)
        if not proved:
            # The published calendar named its own audience.
            audience = calendar_audience(row, roster)
            if audience and kids and kids <= {a.lower() for a in audience}:
                proved = True
        if not proved and len(kids) == 1:
            unique = unique_kid_from_registered_program(words, roster_children)
            proved = bool(unique) and unique.lower() in kids
        if not proved and len(kids) == 1:
            only = named_school_kid(row, text_key, roster_children, roster)
            proved = bool(only) and only.lower() in kids
        return None if proved else BLANK
    except Exception as exc:  # noqa: BLE001
        print(f'[kid-tag] decide skipped on one row (non-fatal): {exc}')
        return None


def apply(row, children, text_key='', log_prefix='[one-brain] kid tag'):
    """Write ``decide``'s answer onto the row. Returns True when it changed.

    The label the row wore before is remembered as ``_kid_tag_was`` so a
    blanked pill still finds its own stored twin, its day highlight and
    its durable control: the pill is a claim, identity is a different
    question.
    """
    label = decide(row, children, text_key)
    if label is None:
        return False
    pill = pill_of(row)
    shown = 'no pill' if label == BLANK else label
    print(f"{log_prefix}: {pill!r} -> {shown} on "
          f"{row_title(row, text_key)[:80]!r}")
    if pill and not row.get('_kid_tag_was'):
        row['_kid_tag_was'] = pill
    field = 'child' if row.get('child') is not None else (
        'child_name' if row.get('child_name') is not None else 'child')
    row[field] = label
    if field == 'child' and row.get('child_name') is not None:
        row['child_name'] = label
    elif field == 'child_name' and row.get('child') is not None:
        row['child'] = label
    return True


def audit_letter(parsed, children):
    """One pass over every row of a Digest 2.0 letter. Returns rows changed."""
    from attribution_rules import _BLANK_UNSURE_FAMILY_BUCKETS
    changed = 0
    for bucket, text_key in _BLANK_UNSURE_FAMILY_BUCKETS:
        for row in (parsed or {}).get(bucket) or []:
            if apply(row, children, text_key):
                changed += 1
    return changed
