"""Canary harness runner — drives the REAL digest pipeline offline over a
scripted corpus and diffs the rendered digest against known-correct
expectations.

PIPELINE STAGES (real code, not reimplemented):
  1. CLASSIFY   smart_scanner.SmartScanner._keyword_pre_filter (deterministic,
                runs live every time) + ._classify_emails (AI; record/replay).
  2. EXTRACT    claude_parser.ClaudeParser.parse_emails (AI; record/replay).
  3. RECOVER    claude_parser.recover_theme_day_dates (deterministic; live).
  4. RENDER     digest_sender.DigestSender._generate_html_v2 / _generate_subject_v2
                (deterministic; live). Env flags pinned to prod state below.

The two AI stages are recorded once (record mode, needs ANTHROPIC_API_KEY) into
fixtures/ai_cache.json and replayed deterministically for CI (replay mode, no
key). The record/replay boundary is the STAGE output, keyed by a content hash of
that stage's INPUT emails — so editing a corpus body invalidates only its own
cached slice and the miss is reported loudly rather than silently returning a
stale answer.

Record/replay does NOT touch stages 1's keyword pre-filter, 3, or 4 — those run
live every invocation, so a regression in the deterministic pipeline (render,
grade guard, dedup, fact preservation, theme recovery) is caught in CI even
though the AI verdicts are frozen.

GUARD MODEL: every expectation names the guard/stage responsible for it. Guards
that the harness exercises end-to-end are scored PASS/FAIL. Guards that live in a
pipeline stage NOT yet wired here (the Judge relevance pass, which is an AI stage
in main.py gated JUDGE_RENDER_ENABLED and default-OFF in prod) are reported
PENDING, not failed — an honest "the canary can't judge this yet" rather than a
false red. Wiring that stage later flips its expectations to hard checks.

CLI:
  python -m eval.canary.run_canary --replay          # CI default, deterministic
  python -m eval.canary.run_canary --record          # re-record AI fixtures (needs key)
  python -m eval.canary.run_canary --replay --json    # machine-readable summary
  python -m eval.canary.run_canary --replay --show-render  # dump rendered body
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import html as _html
import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

FAMILY_PATH = os.path.join(HERE, 'family_maple.json')
CORPUS_DIR = os.path.join(HERE, 'corpus')
FIXTURES_DIR = os.path.join(HERE, 'fixtures')
AI_CACHE_PATH = os.path.join(FIXTURES_DIR, 'ai_cache.json')

# Guards the harness exercises end-to-end. An expectation naming any other guard
# (currently only "judge") is reported PENDING rather than scored — see module
# docstring. Keep this in sync with the README guard table.
SCORED_GUARDS = frozenset({
    'classify', 'extraction', 'attribution', 'grade_guard',
    'fact', 'surface', 'theme_recovery', 'dedup', 'safety',
})
PENDING_GUARDS = frozenset({'judge'})


# --------------------------------------------------------------------------- #
#  Prod env-flag state. Pinned before any pipeline import runs so call-time
#  reads see the production configuration. One place to keep current.
# --------------------------------------------------------------------------- #

PROD_FLAGS = {
    'HIDE_AUTHORITY_ENABLED': '1',
    'FACT_PRESERVING_TRUNCATION': '1',
    'NARRATIVE_GROUNDING_ENABLED': '1',
    'SUBJECT_VOICE_ENABLED': '1',
    'HERO_HORIZON_ENABLED': '1',
    'JUDGE_FULFILL_FLOOR_ENABLED': '1',
    'NAMED_KID_HIDE_FLOOR_ENABLED': '1',
}


def pin_prod_flags() -> None:
    for k, v in PROD_FLAGS.items():
        os.environ[k] = v
    # ClaudeParser / SmartScanner construct an anthropic client in __init__ even
    # in replay (we swap it out immediately after). Give it a dummy key so
    # construction never raises when no real key is present.
    os.environ.setdefault('ANTHROPIC_API_KEY', 'sk-canary-replay-placeholder')


# --------------------------------------------------------------------------- #
#  Standalone-CLI dependency stubs. The pipeline modules import Gmail/Google/
#  crypto SDKs at module top that the harness never actually calls (we pass a
#  stub Gmail client). Under pytest, tests/conftest.py already installs these
#  as MagicMocks; this mirrors that so `python -m eval.canary.run_canary` works
#  without those heavy packages installed. Idempotent — never clobbers a module
#  that is genuinely importable (so record mode keeps the REAL anthropic SDK).
# --------------------------------------------------------------------------- #

_STUB_MODULES = [
    'google', 'google.oauth2', 'google.oauth2.credentials', 'google.auth',
    'google.auth.transport', 'google.auth.transport.requests',
    'google_auth_oauthlib', 'google_auth_oauthlib.flow', 'googleapiclient',
    'googleapiclient.discovery', 'googleapiclient.errors',
    'cryptography', 'cryptography.fernet',
]


def ensure_stub_deps() -> None:
    from unittest.mock import MagicMock

    def _ensure(name):
        if name in sys.modules:
            return sys.modules[name]
        try:
            __import__(name)
            return sys.modules[name]
        except Exception:
            pass
        mock = MagicMock()
        sys.modules[name] = mock
        parts = name.rsplit('.', 1)
        if len(parts) == 2:
            setattr(_ensure(parts[0]), parts[1], mock)
        return mock

    # Only stub modules that are genuinely missing. Never touch a module that is
    # already present (real OR another harness's/conftest's stub) — that is how
    # this leaked before: overwriting tests/conftest.py's round-tripping
    # _FakeFernet / _FakeCredentials with a bare MagicMock corrupted later tests
    # in the same session (pairing-flow store_tokens got MagicMock credentials).
    for name in _STUB_MODULES:
        _ensure(name)

    def _is_auto_mock(obj):
        # A bare MagicMock module auto-creates attributes as MagicMock instances;
        # a properly-installed fake is a real class/type. Only fill in the former.
        return isinstance(obj, MagicMock)

    # Minimal niceties the pipeline imports need at import time — set ONLY when
    # the attribute is still an auto-generated mock (i.e. WE just created the
    # module), so a pre-existing proper fake is left untouched.
    fernet = sys.modules.get('cryptography.fernet')
    if fernet is not None and _is_auto_mock(getattr(fernet, 'Fernet', None)):
        class _FakeFernet:
            def __init__(self, *a, **k): pass
            def encrypt(self, d): return b'enc:' + d
            def decrypt(self, d): return d[4:] if isinstance(d, bytes) and d.startswith(b'enc:') else d
            @staticmethod
            def generate_key(): return b'fake-fernet-key-for-testing-only!'
        fernet.Fernet = _FakeFernet
    creds = sys.modules.get('google.oauth2.credentials')
    if creds is not None and _is_auto_mock(getattr(creds, 'Credentials', None)):
        creds.Credentials = MagicMock
    errors = sys.modules.get('googleapiclient.errors')
    if errors is not None and _is_auto_mock(getattr(errors, 'HttpError', None)):
        errors.HttpError = type('HttpError', (Exception,), {})
    if 'gmail_client' not in sys.modules:
        import types as _t
        m = _t.ModuleType('gmail_client')
        m.GmailClient = MagicMock
        sys.modules['gmail_client'] = m


# --------------------------------------------------------------------------- #
#  Date templating: corpus bodies + expected dates are OFFSETS from the family's
#  frozen_today, so absolute dates are stable regardless of the wall clock.
#  Token syntax in bodies: {{DATE+2}} or {{DATE-1|%A, %B %-d, %Y}}.
# --------------------------------------------------------------------------- #

_DATE_TOKEN = re.compile(r'\{\{DATE([+-]\d+)(?:\|([^}]+))?\}\}')
_DEFAULT_DATE_FMT = '%A, %B %-d, %Y'


def _anchor(family: Dict) -> _dt.date:
    return _dt.date.fromisoformat(family['frozen_today'])


def _resolve_offset(anchor: _dt.date, offset: int) -> _dt.date:
    return anchor + _dt.timedelta(days=offset)


def _render_tokens(text: str, anchor: _dt.date) -> str:
    def sub(m: re.Match) -> str:
        off = int(m.group(1))
        fmt = m.group(2) or _DEFAULT_DATE_FMT
        return _resolve_offset(anchor, off).strftime(fmt)
    return _DATE_TOKEN.sub(sub, text)


def _maybe_freeze(family: Dict, mode: str):
    """Best-effort clock freeze at frozen_today, used only in record mode so
    the parser's internal 'today' lines up with the corpus offsets. Uses
    freezegun if installed; otherwise a no-op context (records against the real
    wall clock — fine when run on frozen_today itself)."""
    import contextlib
    if mode != 'record':
        return contextlib.nullcontext()
    try:
        from freezegun import freeze_time
        return freeze_time(f"{family['frozen_today']} 07:00:00")
    except Exception:
        print('[canary] freezegun not installed — recording against the real '
              'wall clock; run on frozen_today for reproducibility.')
        return contextlib.nullcontext()


def _rfc_date(anchor: _dt.date, offset: int) -> str:
    """A plausible email Date: header for the given offset (09:00 local-ish)."""
    d = _resolve_offset(anchor, offset)
    return _dt.datetime(d.year, d.month, d.day, 9, 0).strftime(
        '%a, %d %b %Y %H:%M:%S -0400')


# --------------------------------------------------------------------------- #
#  Corpus loading
# --------------------------------------------------------------------------- #

@dataclass
class Expectation:
    kind: str                 # 'must_appear' | 'must_not_appear'
    title_core: str
    guard: str
    email_id: str
    kid: Optional[str] = None
    not_kid: Optional[str] = None
    date_offset: Optional[int] = None
    reason_class: Optional[str] = None
    max_count: Optional[int] = None
    note: str = ''


@dataclass
class CorpusEmail:
    id: str
    sender: str
    subject: str
    body: str
    snippet: str
    date: str
    defect_class: str
    expectations: List[Expectation] = field(default_factory=list)


def load_corpus(anchor: _dt.date) -> List[CorpusEmail]:
    emails: List[CorpusEmail] = []
    for fn in sorted(os.listdir(CORPUS_DIR)):
        if not fn.endswith('.json'):
            continue
        with open(os.path.join(CORPUS_DIR, fn), 'r') as f:
            raw = json.load(f)
        body = _render_tokens(raw['body'], anchor)
        subject = _render_tokens(raw['subject'], anchor)
        exps: List[Expectation] = []
        exp_block = raw.get('expected', {})
        for kind in ('must_appear', 'must_not_appear'):
            for e in exp_block.get(kind, []):
                exps.append(Expectation(
                    kind=kind, title_core=e['title_core'], guard=e['guard'],
                    email_id=raw['id'], kid=e.get('kid'), not_kid=e.get('not_kid'),
                    date_offset=e.get('date_offset'),
                    reason_class=e.get('reason_class'),
                    max_count=e.get('max_count'), note=e.get('note', '')))
        emails.append(CorpusEmail(
            id=raw['id'], sender=raw['sender'], subject=subject, body=body,
            snippet=body[:180], date=raw['date'] if isinstance(raw.get('date'), str)
            else _rfc_date(anchor, raw.get('date_offset', -1)),
            defect_class=raw.get('defect_class', ''), expectations=exps))
    return emails


# --------------------------------------------------------------------------- #
#  Record / replay store, keyed by a content hash of the stage input.
# --------------------------------------------------------------------------- #

class MissingFixtures(Exception):
    """Raised in replay mode when a stage's recorded output isn't on disk."""


def _content_key(stage: str, emails: List[Dict], fields: Tuple[str, ...]) -> str:
    parts = []
    for e in sorted(emails, key=lambda x: x.get('id', '')):
        parts.append('|'.join(str(e.get(fld, '')) for fld in fields))
    h = hashlib.sha1(('\n'.join(parts)).encode('utf-8')).hexdigest()[:16]
    return f'{stage}:{h}'


class AICache:
    def __init__(self, mode: str):
        self.mode = mode  # 'record' | 'replay'
        self.data: Dict[str, Any] = {}
        if os.path.exists(AI_CACHE_PATH):
            with open(AI_CACHE_PATH, 'r') as f:
                self.data = json.load(f)

    def get(self, key: str) -> Any:
        if key not in self.data:
            raise MissingFixtures(
                f'no recorded fixture for {key!r} — run `--record` with '
                f'ANTHROPIC_API_KEY set (see README).')
        return self.data[key]['output']

    def put(self, key: str, stage: str, output: Any) -> None:
        self.data[key] = {'stage': stage, 'output': output}

    def flush(self) -> None:
        os.makedirs(FIXTURES_DIR, exist_ok=True)
        with open(AI_CACHE_PATH, 'w') as f:
            json.dump(self.data, f, indent=2, sort_keys=True)

    @property
    def exists(self) -> bool:
        return bool(self.data)


class _ReplayGuardClient:
    """Installed on scanner/parser in replay mode. If any real AI call slips
    through the stage-level record/replay, fail loud instead of hitting the
    network."""
    class _M:
        def create(self, *a, **k):
            raise MissingFixtures(
                'a live AI call was attempted in replay mode — a stage is not '
                'reading from the fixture cache. This is a harness bug.')
    messages = _M()


# --------------------------------------------------------------------------- #
#  Pipeline drive
# --------------------------------------------------------------------------- #

def seed_family(family: Dict):
    import tempfile
    from database import Database
    tmp = tempfile.mkdtemp(prefix='canary_')
    db = Database(db_path=os.path.join(tmp, 'canary.db'))
    parent = family['parent']
    user_id = db.create_user(email=parent['email'], google_id='canary-google-id',
                             display_name=parent.get('display_name'))
    for kid in family['children']:
        db.add_child(user_id=user_id, name=kid['name'], school=kid.get('school'),
                     grade=kid.get('grade'), camp=kid.get('camp'),
                     activities=kid.get('activities') or [])
    return db, user_id


def _meta(emails: List[CorpusEmail]) -> List[Dict]:
    """Metadata-only view (no body) — what the scanner sees at classification,
    mirroring production's metadata-first fetch."""
    return [{'id': e.id, 'sender': e.sender, 'subject': e.subject,
             'snippet': e.snippet, 'date': e.date, 'labelIds': []}
            for e in emails]


def _full(emails: List[CorpusEmail]) -> List[Dict]:
    return [{'id': e.id, 'sender': e.sender, 'subject': e.subject,
             'body': e.body, 'snippet': e.snippet, 'date': e.date} for e in emails]


def run_classify(family, db, user_id, corpus, cache, mode, model) -> List[str]:
    import types
    from smart_scanner import SmartScanner
    stub_gmail = types.SimpleNamespace(service=None)
    scanner = SmartScanner(gmail_client=stub_gmail, model=model,
                           user_id=user_id, db=db)
    meta = _meta(corpus)
    # Tier logic (keyword pre-filter) always runs live — deterministic, no AI.
    auto_ids, remaining = scanner._keyword_pre_filter(meta)
    remaining_ids = [m['id'] for m in remaining]
    key = _content_key('classify', remaining, ('id', 'subject', 'sender', 'snippet'))
    if not remaining:
        classified: List[str] = []
    elif mode == 'record':
        classified = scanner._classify_emails(remaining)
        cache.put(key, 'classify', list(classified))
    else:
        scanner.client = _ReplayGuardClient()
        classified = list(cache.get(key))
    return sorted(set(auto_ids) | set(classified))


def run_extract(family, db, user_id, corpus, kid_ids, cache, mode, model) -> Dict:
    from claude_parser import ClaudeParser, recover_theme_day_dates
    kid_emails = [e for e in _full(corpus) if e['id'] in set(kid_ids)]
    kid_emails.sort(key=lambda e: e['id'])
    children = [{'name': c['name'], 'school': c.get('school'),
                 'grade': c.get('grade'), 'camp': c.get('camp')}
                for c in family['children']]
    parser = ClaudeParser(model=model, user_name=family['parent'].get('first_name'),
                          known_children=children, user_id=user_id, db=db,
                          timezone=family.get('timezone'),
                          user_email=family['parent']['email'])
    key = _content_key('extract', kid_emails, ('id', 'subject', 'sender', 'body'))
    if mode == 'record':
        parsed = parser.parse_emails(kid_emails)
        cache.put(key, 'extract', parsed)
    else:
        parser.client = _ReplayGuardClient()
        parsed = copy.deepcopy(cache.get(key))
    # Deterministic recovery pass (no AI) — theme-day date recovery.
    try:
        recover_theme_day_dates(parsed)
    except Exception as ex:  # fail-open, mirror pipeline
        print(f'[canary] theme-day recovery skipped (non-fatal): {ex}')
    return parsed


def run_render(family, db, user_id, parsed) -> Tuple[str, str]:
    import pytz
    from digest_sender import DigestSender
    tz = pytz.timezone(family.get('timezone', 'America/New_York'))
    anchor = _anchor(family)
    now = tz.localize(_dt.datetime(anchor.year, anchor.month, anchor.day, 7, 0))
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    sender._cached_user_email = family['parent']['email']
    sender._use_v2_layout = True
    sender._v2_local_now_cache = now
    sender._v2_now_local = lambda: now
    n = len(parsed.get('events') or []) + len(parsed.get('action_items') or [])
    html = sender._generate_html_v2(copy.deepcopy(parsed), n)
    subject = sender._generate_subject_v2(copy.deepcopy(parsed))
    return html, subject


# --------------------------------------------------------------------------- #
#  Surface extraction + diff
# --------------------------------------------------------------------------- #

_PREHEADER_RE = re.compile(r'display:none[^>]*>(.*?)</div>', re.S)


def _preheader(html: str) -> str:
    m = _PREHEADER_RE.search(html)
    return _html.unescape(m.group(1)).replace('\xa0', ' ').strip() if m else ''


def _visible_text(html: str) -> str:
    body = _PREHEADER_RE.sub('', html)
    return _html.unescape(re.sub(r'<[^>]+>', ' ', body))


def _norm(s: str) -> str:
    return re.sub(r'\s+', ' ', (s or '').lower()).strip()


def _date_forms(anchor: _dt.date, offset: int) -> List[str]:
    d = _resolve_offset(anchor, offset)
    return [d.isoformat(), d.strftime('%-m/%-d'), d.strftime('%b %-d').lower(),
            d.strftime('%B %-d').lower(), d.strftime('%A').lower(),
            d.strftime('%a').lower()]


@dataclass
class Result:
    email_id: str
    kind: str
    guard: str
    title_core: str
    status: str          # PASS | FAIL | PENDING
    detail: str = ''


def evaluate(anchor, corpus, html, subject) -> List[Result]:
    visible = _norm(_visible_text(html))
    pre = _norm(_preheader(html))
    subj = _norm(subject)
    all_surfaces = f'{subj} {pre} {visible}'
    results: List[Result] = []
    for email in corpus:
        for exp in email.expectations:
            if exp.guard in PENDING_GUARDS:
                results.append(Result(email.id, exp.kind, exp.guard,
                                      exp.title_core, 'PENDING',
                                      'guard not exercised by harness'))
                continue
            core = _norm(exp.title_core)
            if exp.kind == 'must_appear':
                ok, why = _check_present(core, exp, anchor, visible)
            else:
                ok, why = _check_absent(core, all_surfaces)
            results.append(Result(email.id, exp.kind, exp.guard, exp.title_core,
                                  'PASS' if ok else 'FAIL', why))
    return results


def _nearest_distance(hay: str, needle: str, i: int, window: int = 140):
    """Smallest char distance from position i to any occurrence of needle that
    falls within `window` of i. None if none is close enough. Word-bounded so
    'eli' doesn't match inside another word."""
    if not needle:
        return None
    best = None
    for m in re.finditer(r'\b' + re.escape(needle) + r'\b', hay):
        d = abs(m.start() - i)
        if d <= window and (best is None or d < best):
            best = d
    return best


def _check_present(core, exp, anchor, visible) -> Tuple[bool, str]:
    if core not in visible:
        return False, f'title-core {exp.title_core!r} absent from rendered body'
    # Attribution: the other kid legitimately appears elsewhere in the same
    # digest, so we don't scan the whole body — we ask which kid name sits
    # NEAREST to the matched title. The renderer prepends the kid to a
    # named-kid title ("Maya -- ..."), so the correct kid is the closest child
    # token; the wrong kid, if it belongs to another row, is further away.
    i = visible.find(core)
    if exp.kid and exp.kid.lower() not in ('family', 'both', 'unknown'):
        kid_d = _nearest_distance(visible, _norm(exp.kid), i)
        if kid_d is None:
            return False, f'expected kid {exp.kid!r} not near {exp.title_core!r}'
        if exp.not_kid:
            other_d = _nearest_distance(visible, _norm(exp.not_kid), i)
            if other_d is not None and other_d < kid_d:
                return False, (f'wrong kid {exp.not_kid!r} sits closer to '
                               f'{exp.title_core!r} than {exp.kid!r}')
    if exp.date_offset is not None:
        forms = _date_forms(anchor, exp.date_offset)
        if not any(fm in visible for fm in forms):
            return False, f'no date form {forms} in body'
    if exp.max_count is not None:
        n = visible.count(core)
        if n > exp.max_count:
            return False, (f'{exp.title_core!r} rendered {n}x, expected '
                           f'<= {exp.max_count} (duplication)')
    return True, 'ok'


def _check_absent(core, all_surfaces) -> Tuple[bool, str]:
    if core in all_surfaces:
        return False, f'must-not item {core!r} leaked into a surface'
    return True, 'ok'


# --------------------------------------------------------------------------- #
#  Orchestration + reporting
# --------------------------------------------------------------------------- #

def run(mode: str, model: str = 'claude-sonnet-4-6') -> Dict[str, Any]:
    ensure_stub_deps()
    pin_prod_flags()
    with open(FAMILY_PATH, 'r') as f:
        family = json.load(f)
    anchor = _anchor(family)
    corpus = load_corpus(anchor)
    cache = AICache(mode)
    if mode == 'replay' and not cache.exists:
        raise MissingFixtures(
            'no fixtures/ai_cache.json — run `python -m eval.canary.run_canary '
            '--record` once with ANTHROPIC_API_KEY set (see README).')

    db, user_id = seed_family(family)
    # In record mode, best-effort freeze the clock at frozen_today so the
    # parser's internal "today" matches the corpus offsets and re-records are
    # reproducible. Replay never touches the clock, so this is a no-op there.
    with _maybe_freeze(family, mode):
        kid_ids = run_classify(family, db, user_id, corpus, cache, mode, model)
        parsed = run_extract(family, db, user_id, corpus, kid_ids, cache, mode, model)
    html, subject = run_render(family, db, user_id, parsed)

    if mode == 'record':
        cache.flush()

    results = evaluate(anchor, corpus, html, subject)
    scored = [r for r in results if r.status in ('PASS', 'FAIL')]
    passed = sum(1 for r in scored if r.status == 'PASS')
    pending = [r for r in results if r.status == 'PENDING']
    summary = {
        'mode': mode,
        'corpus_size': len(corpus),
        'expectations_total': len(results),
        'scored': len(scored),
        'passed': passed,
        'failed': len(scored) - passed,
        'pending': len(pending),
        'score': round(passed / len(scored), 4) if scored else None,
        'overall': 'PASS' if scored and passed == len(scored) else 'FAIL',
        'kid_emails_ingested': len(kid_ids),
    }
    return {'summary': summary, 'results': results, 'html': html,
            'subject': subject, 'parsed': parsed}


def _print_report(out: Dict[str, Any], show_render: bool) -> None:
    s = out['summary']
    print(f"\nCANARY [{s['mode']}]  subject: {out['subject']!r}")
    print(f"  corpus={s['corpus_size']}  ingested={s['kid_emails_ingested']}  "
          f"expectations={s['expectations_total']}")
    for r in out['results']:
        if r.status == 'FAIL':
            mark = 'x'
        elif r.status == 'PENDING':
            mark = '~'
        else:
            mark = '.'
        line = f"  [{mark}] {r.status:7} {r.guard:14} {r.email_id:28} {r.kind:15} {r.title_core!r}"
        if r.status != 'PASS':
            line += f"  -- {r.detail}"
        print(line)
    print(f"\n  SCORE {s['passed']}/{s['scored']} "
          f"({'n/a' if s['score'] is None else s['score']})  "
          f"pending={s['pending']}  => {s['overall']}")
    if show_render:
        print('\n----- RENDERED VISIBLE BODY -----')
        print(_visible_text(out['html']))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='DailyNest offline canary harness')
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--replay', action='store_true',
                   help='deterministic run from recorded fixtures (CI default)')
    g.add_argument('--record', action='store_true',
                   help='call the real AI stages and (re)write fixtures (needs key)')
    ap.add_argument('--json', action='store_true', help='emit JSON summary only')
    ap.add_argument('--show-render', action='store_true',
                    help='print the rendered visible body')
    ap.add_argument('--model', default='claude-sonnet-4-6')
    args = ap.parse_args(argv)
    mode = 'record' if args.record else 'replay'
    import llm_client
    if mode == 'record' and not llm_client.active_vendor_key_present():
        print('ERROR: --record needs a key for the active model vendor.',
              file=sys.stderr)
        return 2
    try:
        out = run(mode, model=args.model)
    except MissingFixtures as ex:
        print(f'FIXTURES MISSING: {ex}', file=sys.stderr)
        return 3
    if args.json:
        print(json.dumps(out['summary'], indent=2))
    else:
        _print_report(out, args.show_render)
    return 0 if out['summary']['overall'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
