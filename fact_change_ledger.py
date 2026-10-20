"""The fact change ledger: which step changed which fact in a letter.

Step 1 of "Make DailyNest Digests accurate and dependable" (Astra's
consolidated plan, Oct 19): map every place that can change a fact and
record the before and after. ``docs/letter-fact-editors.md`` is the map;
this module is the recorder.

What it does, in plain words. While a one-brain letter is built, the build
calls ``observe(step, parsed)`` after each step that can add a row, drop or
hide one, or change a date, time, place, kid, amount, condition or title.
The recorder copies those few fields off every row, matches each row to the
same row one step earlier, and writes down what moved:

    step=finalize.kid_tags  row=r4 event "Picture Day"  child: 'Eddie' -> ''

At the end of the build (and again after the renderer picks what prints)
the whole ledger is saved as one shadow artifact, readable under
``/admin/oneshot-shadows``. Nothing is emailed and no customer table is
touched.

The rules it keeps:

* **OFF by default, read at call time.** ``FACT_CHANGE_LEDGER`` unset means
  ``start`` returns ``None`` and every ``observe`` returns at its first
  line: no copy, no write, nothing. The letter is byte-identical (pinned by
  ``tests/test_fact_change_ledger.py``).
* **It never alters the letter.** It only READS rows. It never adds a key
  to a row, never reorders a list, never touches ``parsed``. It holds a
  reference to the rows it saw so that "the same dict one step later" is a
  safe identity test; that changes nothing the letter contains.
* **Fail-open.** Every entry point swallows its own errors. A broken
  recorder costs the record, never the letter.

How a row is followed from step to step (no row carries a ledger id, on
purpose): the same Python object first (most steps edit rows in place), then
a stored id the pipeline already gave the row (``_state_item_id``,
``_carried_id``, ``event_id``, ``_action_id``, ``item_id``), then the same
kind and the same words in the title, then (for a reworded row) the only
unmatched row of that kind citing the same email. A row nothing matches is reported as
dropped on one side and added on the other, which is honest: the recorder
cannot prove it is the same row, so it does not claim it.

SUNSET: this is the measurement for step 1 of the rebuild. Delete the flag
and this module when the replacement path owns every fact (step 5 of the
plan), or sooner if the comparison in step 3 records the same before/after
on its own.
"""
from __future__ import annotations

import contextvars
import hashlib
import html as _html
import json
import os
import re
from datetime import datetime

FLAG = 'FACT_CHANGE_LEDGER'

# The buckets of a one-brain letter that hold rows a parent can see.
BUCKETS = ('events', 'action_items', 'schedule_changes', 'items_to_bring',
           'coming_up')

# The facts the plan names (date, time, place, kid, amount, condition,
# title), the detail line they hide in, and the source link they ride on.
FIELDS = ('title', 'task', 'date', 'end_date', 'time', 'end_time',
          'deadline', 'due_date', 'location', 'child', 'amount', 'status',
          'condition', 'description', 'layer', 'source_email_id', 'gmail_id',
          'source_subject')

# What this record cannot see, said wherever it is shown (Astra, PR 688).
NOT_RECORDED = (
    'edits inside the writer step (source-group expansion, the citation '
    'fix, the chunk union\'s own finalize) are folded into "writer"',
    'the renderer\'s own passes are one step, "render.printed", recorded '
    'before letter_standard.repair edits the final HTML',
    'a row matched only by its words is followed, not proven to be the '
    'same item; the same words from a different email is reported as a '
    'replacement',
)
PARTIAL_NOTE = ('PARTIAL RECORD: ' + '; '.join(NOT_RECORDED) + '.')

# Hidden-but-still-in-the-list markers the floors and folds set.
HIDE_KEYS = ('_check_hidden',)

# Ids the pipeline itself puts on a row. Read, never written.
ID_KEYS = ('_state_item_id', '_carried_id', 'event_id', '_action_id',
           'item_id')

_MAX_VALUE = 240           # a long detail line is shortened in the record
# Finished ledgers kept (with their ``parsed``) so the renderer, which runs
# right after the build, can find its own by object identity. Holding the
# object is what makes identity safe (a freed dict's id can be reused by
# another family's letter); two is enough for one build then one render,
# and keeps memory small if this is ever widened (coordinator, PR 688).
_KEEP_FINISHED = 2

_current: contextvars.ContextVar = contextvars.ContextVar(
    'fact_change_ledger', default=None)
_by_parsed: list = []      # [(parsed_obj, ledger)], newest last
_last: list = []           # the last finished ledger, for scripts and tests


def enabled() -> bool:
    """Read at call time. Default OFF."""
    return (os.environ.get(FLAG) or '').strip().lower() in (
        '1', 'true', 'yes', 'on')


# ------------------------------------------------------------ snapshots

def _plain(v):
    """The FULL value, as plain JSON data. Compared in full: shortening
    happens only when a value is shown (Astra, PR 688: a deadline changed
    after a long description prefix must still be a change)."""
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    try:
        return json.loads(json.dumps(v, default=str))
    except Exception:  # noqa: BLE001
        return str(v)


def _clip(v):
    """A shown value, shortened. Display only, never compared."""
    if isinstance(v, str) and len(v) > _MAX_VALUE:
        return v[:_MAX_VALUE] + '...'
    if not isinstance(v, (str, int, float, bool)) and v is not None:
        text = json.dumps(v, default=str)
        return v if len(text) <= _MAX_VALUE else text[:_MAX_VALUE] + '...'
    return v


def _shown_pair(a, b):
    """Before and after as shown. When long text differs, the excerpt
    starts just before the first character that differs, so the change
    is visible even past the shortening point; a hash of each full value
    rides along so two shown values that look alike are never mistaken
    for the same."""
    if (isinstance(a, str) and isinstance(b, str)
            and max(len(a), len(b)) > _MAX_VALUE):
        i = 0
        while i < min(len(a), len(b)) and a[i] == b[i]:
            i += 1
        lo = max(0, i - 40)
        cut = (lambda t: ('...' if lo else '') + t[lo:lo + _MAX_VALUE]
               + ('...' if len(t) > lo + _MAX_VALUE else ''))
        return [cut(a), cut(b)]
    return [_clip(a), _clip(b)]


def _digest(v):
    return hashlib.sha256(json.dumps(v, sort_keys=True, default=str)
                          .encode('utf-8')).hexdigest()[:16]


def _norm(s) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', str(s or '').casefold()).strip()


def _row_words(row) -> str:
    return _norm(row.get('title') or row.get('task') or row.get('text')
                 or row.get('item') or '')


def _snapshot(parsed):
    rows = []
    if not isinstance(parsed, dict):
        return rows
    for bucket in BUCKETS:
        seq = parsed.get(bucket)
        if not isinstance(seq, list):
            continue
        for pos, row in enumerate(seq):
            if not isinstance(row, dict):
                continue
            fields = {f: _plain(row.get(f)) for f in FIELDS if f in row}
            ids = {k: str(row.get(k)) for k in ID_KEYS
                   if row.get(k) not in (None, '')}
            rows.append({
                'obj': row,
                'bucket': bucket,
                'pos': pos,
                'fields': fields,
                'ids': ids,
                'hidden': any(bool(row.get(k)) for k in HIDE_KEYS),
                'words': _row_words(row),
                'source': str(row.get('source_email_id') or row.get('gmail_id')
                              or ''),
            })
    return rows


def _label(snap) -> str:
    kind = 'to-do' if snap['bucket'] == 'action_items' else (
        'event' if snap['bucket'] == 'events' else snap['bucket'])
    words = (snap['fields'].get('title') or snap['fields'].get('task')
             or snap['words'] or '?')
    words = str(words)
    return f'{kind} "{str(words)[:80]}"'


# ------------------------------------------------------------- the ledger

class Ledger:
    def __init__(self, user_email='', letter_day='', label='one-brain'):
        self.user_email = str(user_email or '')
        self.letter_day = str(letter_day or '')
        self.label = label
        self.started = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
        self.steps = []            # [{'step', 'rows', 'changes'}]
        self._prev = None          # last snapshot (holds row refs)
        self._rid_of = {}          # snapshot index -> ledger row id
        self._next = 0
        self.saved = []

    # A row id is minted the first time a row is seen and carried by match.
    def _mint(self):
        self._next += 1
        return f'r{self._next}'

    def _match(self, prev, cur):
        """Map index-in-cur -> index-in-prev, and how each was matched."""
        out, used, how = {}, set(), {}
        by_obj = {id(p['obj']): i for i, p in enumerate(prev)}
        for j, c in enumerate(cur):
            i = by_obj.get(id(c['obj']))
            if i is not None and i not in used:
                out[j] = i
                used.add(i)
                how[j] = 'object'
        by_id = {}
        for i, p in enumerate(prev):
            for k, v in p['ids'].items():
                by_id.setdefault((k, v), []).append(i)
        for j, c in enumerate(cur):
            if j in out:
                continue
            for k, v in c['ids'].items():
                cands = [i for i in by_id.get((k, v), []) if i not in used]
                if len(cands) == 1:
                    out[j] = cands[0]
                    used.add(cands[0])
                    how[j] = 'id'
                    break
        for same_bucket in (True, False):
            by_words = {}
            for i, p in enumerate(prev):
                if i in used or not p['words']:
                    continue
                key = (p['bucket'] if same_bucket else '', p['words'])
                by_words.setdefault(key, []).append(i)
            for j, c in enumerate(cur):
                if j in out or not c['words']:
                    continue
                key = (c['bucket'] if same_bucket else '', c['words'])
                cands = [i for i in by_words.get(key, []) if i not in used]
                if len(cands) == 1:
                    out[j] = cands[0]
                    used.add(cands[0])
                    how[j] = 'words'
        # Last: a rewritten row in the same bucket citing the same email,
        # when it is the only unmatched one on both sides.
        by_src = {}
        for i, p in enumerate(prev):
            if i not in used and p['source']:
                by_src.setdefault((p['bucket'], p['source']), []).append(i)
        cur_src = {}
        for j, c in enumerate(cur):
            if j not in out and c['source']:
                cur_src.setdefault((c['bucket'], c['source']), []).append(j)
        for key, js in cur_src.items():
            cands = by_src.get(key) or []
            if len(js) == 1 and len(cands) == 1:
                out[js[0]] = cands[0]
                used.add(cands[0])
                how[js[0]] = 'source'
        return out, how

    def observe(self, step, parsed):
        cur = _snapshot(parsed)
        changes = []
        rid_of = {}
        if self._prev is None:
            for j, c in enumerate(cur):
                rid_of[j] = self._mint()
                changes.append({'row': rid_of[j], 'label': _label(c),
                                'change': 'added',
                                'fields': {f: [None, _clip(v)] for f, v in
                                           c['fields'].items()}})
        else:
            m, how = self._match(self._prev, cur)
            matched_prev = set(m.values())
            for j, c in enumerate(cur):
                if j not in m:
                    rid_of[j] = self._mint()
                    changes.append({'row': rid_of[j], 'label': _label(c),
                                    'change': 'added',
                                    'fields': {f: [None, _clip(v)] for f, v in
                                               c['fields'].items()}})
                    continue
                p = self._prev[m[j]]
                diff, full = {}, {}
                for f in sorted(set(p['fields']) | set(c['fields'])):
                    a, b = p['fields'].get(f), c['fields'].get(f)
                    if a != b:
                        diff[f] = _shown_pair(a, b)
                        full[f] = [_digest(a), _digest(b)]
                if p['bucket'] != c['bucket']:
                    diff['_bucket'] = [p['bucket'], c['bucket']]
                # The same words from a DIFFERENT email is not proof it is
                # the same row (Astra, PR 688): report a replacement, with
                # its own row id, not a change to the old one.
                replaced = (how.get(j) == 'words' and p['source']
                            and c['source'] and p['source'] != c['source'])
                if replaced:
                    rid_of[j] = self._mint()
                    changes.append({'row': rid_of[j], 'label': _label(c),
                                    'change': 'replaced',
                                    'replaces': self._rid_of.get(m[j]) or '?',
                                    'fields': diff, 'full_hash': full})
                else:
                    rid_of[j] = self._rid_of.get(m[j]) or self._mint()
                if diff and not replaced:
                    changes.append({'row': rid_of[j], 'label': _label(c),
                                    'change': 'changed', 'fields': diff,
                                    'full_hash': full,
                                    'matched_by': how.get(j, '')})
                if p['hidden'] != c['hidden']:
                    changes.append({'row': rid_of[j], 'label': _label(c),
                                    'change': 'hidden' if c['hidden']
                                    else 'unhidden', 'fields': {}})
            for i, p in enumerate(self._prev):
                if i not in matched_prev:
                    changes.append({'row': self._rid_of.get(i) or '?',
                                    'label': _label(p), 'change': 'dropped',
                                    'fields': {}})
        self.steps.append({'step': str(step), 'rows': len(cur),
                           'changes': changes})
        self._prev = cur
        self._rid_of = rid_of

    def as_dict(self):
        return {'label': self.label, 'user': self.user_email,
                'letter_day': self.letter_day, 'started': self.started,
                'complete': False, 'not_recorded': list(NOT_RECORDED),
                'steps': self.steps}

    def lines(self):
        """One readable line per change, in step order, after the line
        that says what this record cannot see."""
        out = [PARTIAL_NOTE]
        for s in self.steps:
            for ch in s['changes']:
                if ch['change'] in ('changed', 'replaced'):
                    what = '; '.join(
                        f'{f}: {a!r} -> {b!r}'
                        for f, (a, b) in ch['fields'].items())
                    if ch['change'] == 'replaced':
                        what = (f"replaces {ch.get('replaces')} (same words, "
                                f"different email)" + (f'; {what}' if what else ''))
                else:
                    what = ch['change']
                out.append(f"{s['step']}  {ch['row']} {ch['label']}  {what}")
        return out


# ------------------------------------------------------------ public API

def start(user_email='', letter_day='', label='one-brain'):
    """Open a ledger for this build. ``None`` (and nothing else happens)
    when the flag is off."""
    try:
        if not enabled():
            _current.set(None)
            return None
        led = Ledger(user_email, letter_day, label)
        _current.set(led)
        return led
    except Exception as e:  # noqa: BLE001
        print(f'[fact-ledger] start skipped (fail-open): {e}')
        return None


def open_ledger():
    """The ledger open in this context, or None. For the build wrapper."""
    return _current.get()


def restore(previous):
    """Put back what was open before a build started (normally None), so
    a build that returned early or raised cannot leave its ledger open."""
    try:
        _current.set(previous)
    except Exception:  # noqa: BLE001
        pass


def observe(step, parsed):
    """Record what ``step`` changed. Returns ``parsed`` untouched, so a
    caller may use it either way. A no-op unless a ledger is open."""
    led = _current.get()
    if led is None:
        return parsed
    try:
        led.observe(step, parsed)
    except Exception as e:  # noqa: BLE001
        print(f'[fact-ledger] observe {step} skipped (fail-open): {e}')
    return parsed


def observe_rows(step, parsed, events=None, action_items=None):
    """Record the rows a renderer chose to print for the letter built from
    ``parsed`` (the build's ledger is found by that object)."""
    led = _ledger_for(parsed)
    if led is None:
        return
    try:
        led.observe(step, {'events': list(events or []),
                           'action_items': list(action_items or [])})
    except Exception as e:  # noqa: BLE001
        print(f'[fact-ledger] observe {step} skipped (fail-open): {e}')


def _ledger_for(parsed):
    if not _by_parsed:
        return None
    for obj, led in reversed(_by_parsed):
        if obj is parsed:
            return led
    return None


def finish(parsed, save=True):
    """Close the open ledger, keep it where the renderer can find it, and
    save it to the shadow folder. Returns the ledger (or None)."""
    led = _current.get()
    if led is None:
        return None
    _current.set(None)
    try:
        _by_parsed.append((parsed, led))
        del _by_parsed[:-_KEEP_FINISHED]
        _last[:] = [led]
        if save:
            _save(led, 'build')
    except Exception as e:  # noqa: BLE001
        print(f'[fact-ledger] finish skipped (fail-open): {e}')
    return led


def finish_render(parsed, save=True):
    """After the renderer: save the ledger again, now with the printed
    rows. A no-op when the build kept no ledger."""
    led = _ledger_for(parsed)
    if led is None:
        return None
    try:
        if save:
            _save(led, 'rendered')
    except Exception as e:  # noqa: BLE001
        print(f'[fact-ledger] render save skipped (fail-open): {e}')
    return led


def last():
    return _last[0] if _last else None


def _save(led, stage):
    import oneshot_digest
    body = json.dumps(led.as_dict(), indent=1, default=str)
    lines = '\n'.join(led.lines())
    page = ('<html><body><h1>Fact change ledger</h1>'
            f'<p>{_html.escape(led.user_email)} {_html.escape(led.letter_day)}'
            f' ({_html.escape(stage)})</p>'
            f'<pre>{_html.escape(lines)}</pre>'
            f'<pre>{_html.escape(body)}</pre></body></html>')
    where = oneshot_digest.save_shadow_artifact(
        led.user_email or 'ledger',
        f'[fact ledger {stage}] {led.letter_day}', page)
    led.saved.append(where)
    return where
