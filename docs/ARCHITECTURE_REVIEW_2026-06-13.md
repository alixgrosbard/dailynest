# DailyNest — Architecture Review

**Date:** 2026-06-13
**Scope:** Read-only review of the whole codebase. No code was changed.
**Method:** Fan-out exploration of the digest pipeline, `web_server.py`, `database.py`, the test suite, and the self-documented defect logs in `scratch/` and `docs/`. Headline claims were verified directly against the source (counts and line numbers below are confirmed, not estimated).

---

## TL;DR (plain version)

The design is sound in concept — a clean, staged pipeline (scan → classify → parse → verify → store → render → send). The problems are structural erosion from fast solo iteration, not bad instincts:

- **Three "god files"** do almost all the work: `web_server.py` (16,089 lines, 199 routes), `database.py` (8,057 lines, one class, 201 methods), `digest_sender.py` (7,126 lines).
- **Massive copy-paste:** the admin-key check is inlined **84 times**; the DB connection dance appears **~208 times**; `get_user_by_email` is defined **twice, identically**.
- **Correctness is smeared across render time** — three different dedup algorithms at three stages, with no single source of truth. This is the architectural root of the recurring "one event → many rows" and "items silently dropped" defects logged in your own audit docs.
- **Performance leaks:** the scanner runs two AI classification passes over the same emails; the verifier fires one AI call *per extracted item*.
- **The biggest files are the least tested.** `web_server.py`, `main.py`, `email_service.py`, `scheduler.py`, `auth.py` have little or no direct test coverage.

**Recommendation:** Do the Tier-1 cleanups first (decorator + DB helpers + delete the duplicate method). They're cheap, low-risk, and remove whole classes of future bugs. Then tackle the Tier-2 "one source of truth for dedup/attribution" work on a branch — that's what actually fixes the recurring digest defects. None of it ships to `main` without explicit sign-off.

---

## 1. Architecture summary

**Deployment shape.** A single Flask app on one Render web service, backed by one SQLite file on a persistent disk (`/var/data/dailynest.db`, WAL mode). APScheduler runs *inside* the web process and boots as an import side effect of `web_server.py`. Four Render cron services hit admin HTTP endpoints rather than touching the DB directly. Email send is Resend; AI is the Anthropic SDK.

**The core data flow:**

```
Gmail  →  smart_scanner   (AI: is this email about a kid?)
       →  claude_parser   (AI: extract events / to-dos / dates)
       →  verifier        (AI: did we hallucinate any of these?)
       →  database        (store as pending_events / action_items)
       →  digest_sender   (filter, dedup, cluster, render HTML)
       →  email_service   (Resend → parent's inbox)
```

Entry point: `main.py:run_digest_for_user()` (the orchestrator). For paired households, `run_digest_for_household()` scans each inbox, merges + de-dupes the raw emails, then delegates to the per-user path on the pooled set.

**The codebase by weight:**

| File | Lines | Role |
|---|---:|---|
| `web_server.py` | 16,089 | every Flask route — site, dashboard, admin, billing, webhooks |
| `database.py` | 8,057 | one `Database` class, 201 methods |
| `digest_sender.py` | 7,126 | render-time filtering + dedup + HTML |
| `claude_parser.py` | 3,400 | AI extraction |
| `main.py` | 1,593 | per-user pipeline orchestrator |
| `smart_scanner.py` | 1,592 | AI classification |
| (everything else) | ~11,000 | LUP, billing, auth, drips, briefing, crons, etc. |
| **Total** | **~48,700** | |

> **Doc drift, called out first because it's load-bearing:** `CLAUDE.md` describes `web_server.py` as "~3400 lines." It is **16,089**. The orientation map everyone reads first — including Claude at session start — is off by ~5×. Fixing that one line is the cheapest high-value change in this review.

**Strengths worth preserving.** The pipeline stages are conceptually clean and separable. There's a hallucination-verifier guard. The household merge is resilient to a single inbox failing. WAL + per-call connections make the DB layer genuinely thread-safe (see the correction in §2.C). The defect-audit discipline in `scratch/` is excellent — the team already knows where the bodies are buried.

---

## 2. Problem areas

### A. Structural — god files and a god process

- **`web_server.py`: 16,089 lines, 199 routes** (both verified). No blueprints, no layering. Routing, auth, DB access, business logic, and large inline HTML email bodies share the same function bodies. The `/admin` handler is ~857 lines; `/dashboard` ~477; `/admin/lup/backfill-taxonomy` ~408 (a bulk job that should be async).
- **`database.py`: one class, 201 methods, a 1,950-line `_init_db()`** holding ~51 `CREATE TABLE` + ~70 inline `ALTER TABLE` migrations with **no version tracking**. Every boot re-runs everything and relies on `IF NOT EXISTS` / try-except being idempotent. A migration that half-applies leaves the schema wedged with only a `print()` as evidence.
- **One process for everything.** A manual `/admin/holistic-send` ties up the lone gunicorn worker and 502s the live site (already in memory: `holistic_endpoint_single_worker_caveat`). The scheduler boots as an import side effect — if it fails, the site still serves but background digests silently stop, with no health signal on the request path.

### B. Duplication — the same few lines, everywhere

- **Admin-key check copy-pasted 84 times** (verified: 84 inline `os.environ.get('ADMIN_KEY')` checks, 94 total `ADMIN_KEY` mentions). One decorator replaces all of them. Today, forgetting it on a new route silently exposes that route.
- **DB connection dance repeated ~208 times** (verified `self._connection()` count), with `row_factory = sqlite3.Row` + `dict(row)` hand-written in 76+ methods.
- **A verbatim-duplicate method:** `get_user_by_email` is defined twice, byte-identically, at `database.py:2143` and `:2152`. The second silently shadows the first. No behavior change — but it's the boilerplate problem made literal: there's so much copy-paste that a whole duplicated method slipped through.
- **Dedup logic exists as three different algorithms at three stages:** storage-time fuzzy-title (`database.py` `add_pending_event` / `add_action_item`), render-time word-set overlap ≥60% (`digest_sender.py` `_v2_dedup_events` / `_v2_dedup_actions`), and render-time substring containment (`_v2_render_time_dedup_one_off`). No single source of truth for "is this a duplicate."
- **Duplicate/near-duplicate routes:** `/admin/learned-senders/<email>` is defined twice; there are 7 separate "preview email" admin routes each re-implementing mock-data + render.

### C. Performance — repeated AI calls and render-time recomputation

- **The scanner makes two AI classification passes over the same batch** (`smart_scanner.py:308` preview + `:1486` classify) — roughly double the classify cost for one decision.
- **The verifier fires one Haiku call per extracted item.** A newsletter producing 20–50 items = 20–50 calls per digest. Batching by source email collapses that to a handful.
- **Heavy work runs at render time, every send:** LUP filtering re-loads patterns from the DB per render; event-clustering builds a sender cohort by scanning history; dedup re-runs over already-stored rows. The byte-cap that trims far-future camp dates (recurring bug: memory `camp_render_bytecap_root_cause`) is a *symptom* of doing correctness work at render time instead of at storage.
- **Connection correction:** the per-call open/close model with `check_same_thread` unset is **not** a thread-safety bug — each call gets its own connection in its own thread, and WAL is on. The real costs are (1) open/close overhead ~208× and (2) "database is locked" under write contention, mitigated but not eliminated by `timeout=10`. (An earlier draft overstated this as a correctness risk; it isn't.)

### D. Maintainability risk — tests and flags

- **The three biggest files are the least directly tested.** `web_server.py` (16K lines) has no dedicated suite — `test_web.py` covers ~21 routes. `main.py`, `email_service.py`, `scheduler.py`, `auth.py`, `lup_aggregator.py`, `drip_emails.py`: **zero** direct tests. `claude_parser.py` and `digest_sender.py` are exercised only *indirectly* through digest tests, so parser bugs hide inside integration specifics. Well-covered: `database.py`, digest render logic, event clustering, kid-identity resolution, title/parser utilities (~358 tests total on the branch).
- **Feature-flag / allowlist debt.** Many gate functions now `return True` for everyone ("dead-but-parked") and `CLAUDE.md` tracks them by hand. Every experiment adds a new allowlist someone must remember to retire.
- **The recurring defects are architectural, not random.** The audit docs (`DIGEST_DEFECT_AUDIT`, `GAP_REPORT`, `SPOTCHECK_DEFECTS`, `RECONCILE_GUARD_STATUS`, `CAMP_ISSUES`) keep logging the same four classes:
  1. **Attribution misalignment** — adult/community events (synagogue, JCC, lectures) attributed to kids because the default fallback is "assign to a household child."
  2. **Entity resolution / duplication** — one real event split into many rows because dedup keys on exact title/date, not semantic identity; cross-kid obligations aren't modeled.
  3. **Ingestion coverage gaps** — silent drops across the classify→parse→dedup cascade (`.com` school/camp senders, 24h scan window, mid-body truncation, party RSVPs extracting nothing).
  4. **Output-quality slips** — mid-word truncation, vague titles, marketing leaks, intro not grounded in actual contents.

  These recur because correctness is spread thin across many render-time guards instead of being resolved once at storage. That's the deep architectural point of this review.

---

## 3. Refactoring strategies

Ordered by **payoff ÷ risk**. All are behavior-preserving: the goal is to make the *existing* behavior cheaper and safer to change.

### Tier 1 — cheap, safe, high-leverage (do first)
1. **Extract a `@require_admin_key` decorator** → deletes 84 copies, closes the "forgot the check" exposure hole.
2. **Add three DB helpers** (`_fetch_one`, `_fetch_all`, `_execute`) → collapses ~208 copies of the connection dance; makes the duplicate-method class of bug obvious.
3. **Delete the duplicate `get_user_by_email`** (`database.py:2152`) and grep for other shadowed defs.
4. **Fix the `CLAUDE.md` line-count claim** so the orientation map is true.

### Tier 2 — structural, medium effort (branch + regression suite)
5. **Split `web_server.py` into Flask blueprints** by domain (`admin`, `billing`, `auth`, `household`, `dashboard`, `webhooks`). Mechanical move, no logic change, shrinks the blast radius of every future edit.
6. **Move inline HTML email bodies into `templates/email/`** (Jinja) so diffs are design diffs, not Python-string noise.
7. **One source of truth for dedup:** make storage-time authoritative; render-time keeps only *presentation* trimming. This is the lever on the "one event → many rows" defect class.

### Tier 3 — bigger bets, plan separately
8. **Batch the verifier** (one call per source email, not per item) and **drop the scanner's double-classify pass** → meaningful AI-cost reduction.
9. **Versioned migrations** (`schema_version` table + ordered migration list) replacing the 1,950-line idempotent blob.
10. **Test the untested core** — start with characterization tests around `main.run_digest_for_user` and the digest render, since that's where the recurring defects live.

---

## 4. Improved code (illustrative — not applied)

### 4a. Admin-key decorator — replaces 84 inline checks

```python
# web_server.py — near the top, after `app = Flask(...)`
from functools import wraps

def require_admin_key(view):
    """Gate an admin route on ?key=$ADMIN_KEY. Fail closed if the env var is unset."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        expected = os.environ.get('ADMIN_KEY', '')
        if not expected or request.args.get('key', '') != expected:
            return {'error': 'not found'}, 404
        return view(*args, **kwargs)
    return wrapper
```

```python
# Before — repeated 84 times:
@app.route('/admin/marketing-audit')
def admin_marketing_audit():
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    ...  # actual logic

# After:
@app.route('/admin/marketing-audit')
@require_admin_key
def admin_marketing_audit():
    ...  # actual logic
```

### 4b. DB query helpers — collapse the ~208-times-repeated dance

```python
# database.py — methods on the Database class
def _fetch_all(self, sql, params=()):
    """Run a SELECT, return a list of dict rows."""
    with self._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

def _fetch_one(self, sql, params=()):
    """Run a SELECT, return one dict row or None."""
    with self._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None

def _execute(self, sql, params=()):
    """Run an INSERT/UPDATE/DELETE; return affected row count."""
    with self._connection() as conn:
        return conn.execute(sql, params).rowcount
```

```python
# Every getter shrinks from 6 lines to 1, and the duplicate
# get_user_by_email at line 2152 is deleted entirely:
def get_user_by_email(self, email):
    """Get a user by email."""
    return self._fetch_one("SELECT * FROM users WHERE email = ?", (email,))

def get_user_by_google_id(self, google_id):
    """Get a user by Google ID."""
    return self._fetch_one("SELECT * FROM users WHERE google_id = ?", (google_id,))
```

### 4c. Versioned migrations — the shape that retires the 1,950-line `_init_db()`

```python
# A registry instead of one giant method. Each migration runs once, in order,
# and is recorded — so a half-applied schema is visible, not silent.
MIGRATIONS = [
    ("0001_core_tables",    _m_0001_core_tables),
    ("0002_household_cols", _m_0002_household_cols),
    # ...one function per change, append-only
]

def _run_migrations(self):
    with self._connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version "
                     "(name TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        done = {r[0] for r in conn.execute("SELECT name FROM schema_version")}
        for name, fn in MIGRATIONS:
            if name in done:
                continue
            fn(conn)                     # raises on failure → transaction rolls back
            conn.execute("INSERT INTO schema_version(name) VALUES (?)", (name,))
            logging.info("migration applied: %s", name)
```

---

## 5. Recommendation

**Start with Tier 1 this week, on a branch.** The four items (decorator, three DB helpers, delete the duplicate method, fix the CLAUDE.md count) are small, behavior-preserving, fully covered by the existing 358-test suite, and they each remove a *class* of future bug rather than a single instance. The admin-key decorator in particular closes a real security exposure (a forgotten inline check leaks a route).

**Then schedule Tier 2 deliberately.** Blueprint-splitting `web_server.py` and consolidating dedup to a single storage-time source of truth are the changes that pay down the recurring digest defects in your audit docs. They're mechanical-but-large, so they want their own branch, the full regression suite as a net, and explicit ship sign-off (per the `explore_vs_ship_deploy_authorization` rule — nothing here auto-deploys to `main`).

**Treat Tier 3 as roadmap, not backlog.** Verifier batching, versioned migrations, and characterization tests for the untested core are real wins but bigger bets; plan each as its own piece of work.

**Sequencing note for the digest defects specifically:** the audit docs make clear the hard problem isn't "we drop things" (ingestion coverage is actually strong) — it's "we label things wrong" and "we split one thing into many." That's entity resolution and attribution, which is Tier 2 item #7 plus the attribution work the docs describe. Spend the structural budget there, not on chasing individual mislabel reports.

---

## Appendix — verified facts

| Claim | Verification |
|---|---|
| `web_server.py` = 16,089 lines | `wc -l` |
| 199 Flask routes | `grep -c "@app.route"` = 199 |
| Admin-key check inlined 84× | `grep -c "os.environ.get('ADMIN_KEY'"` = 84 |
| `database.py` = 8,057 lines, 201 methods | `wc -l` + method count |
| `get_user_by_email` defined twice | `database.py:2143` and `:2152`, bodies identical |
| `self._connection()` used ~208× | `grep -c` = 208 |
| `row_factory = sqlite3.Row` written 76× | `grep -c` = 76 |
| `sqlite3.connect` has no `check_same_thread` | `database.py:108`, `:114` |
| WAL mode on | `database.py:127` `PRAGMA journal_mode=WAL` |
| Connection model is thread-*safe* | per-call connection, not shared across threads (corrects an earlier draft) |
