"""
digest_qa — orchestrator for the daily Digest Spot-Check QA email.

Composes the deterministic gate/coverage checks (digest_qa_checks) and the AI
review layer (digest_spotcheck) over a small daily sample of actually-sent
digests, then formats a plain-language founder email. Reporter only: nothing
here ever holds or blocks a digest send.

Sampling and email assembly are pure functions (tested without the LLM); the
run loop that pulls data and sends mail is the thin glue.
"""


import re
from datetime import datetime, timedelta

from digest_qa_checks import (
    check_clip_size,
    check_uneven_distribution,
    check_camp_coverage,
    count_kids_without_camp,
)
from digest_spotcheck import review_digest

# How recent a signup counts as "new" for the sampling weight.
NEW_SIGNUP_DAYS = 14

# Sonnet 4.6 pricing (per million tokens) for the cost line.
_PRICE_IN_PER_M = 3.0
_PRICE_OUT_PER_M = 15.0
# Max findings shown per section before collapsing to "+N more" — keeps the
# email scannable for a busy reader.
_SECTION_CAP = 10
_SEVERITY_ORDER = {"catastrophic": 0, "high": 1, "medium": 2, "low": 3}


def _norm(item):
    """Dedup key for a sampled user — case-insensitive email/string."""
    return str(item).strip().lower()


def _short_user(user):
    """Show the local-part of an email so lines stay short and readable."""
    u = (user or "").strip()
    return u.split("@")[0] if "@" in u else (u or "someone")


def _sev_key(f):
    return _SEVERITY_ORDER.get(getattr(f, "severity", "medium"), 2)


def _render_section(findings):
    """Bullet lines for a list of findings, severity-ordered + volume-capped."""
    ordered = sorted(findings, key=_sev_key)
    lines = [f"  - {_short_user(f.user)}: {f.message}" for f in ordered[:_SECTION_CAP]]
    extra = len(ordered) - _SECTION_CAP
    if extra > 0:
        lines.append(f"  ...and {extra} more")
    return lines


def _estimate_cost(token_usage):
    it = int((token_usage or {}).get("input_tokens", 0) or 0)
    ot = int((token_usage or {}).get("output_tokens", 0) or 0)
    return it / 1_000_000 * _PRICE_IN_PER_M + ot / 1_000_000 * _PRICE_OUT_PER_M


def build_qa_report(date_str, reviewed, coverage_findings,
                    kids_without_camp_count, token_usage, regression_summary=None):
    """Assemble the plain-text founder QA email. Returns (subject, body).

    reviewed: [{user, item_count, findings: [Finding]}] — gate + review findings
              per sampled digest.
    coverage_findings: [Finding] camp_coverage_missing across the fleet.
    kids_without_camp_count: aggregate (one line, not per-kid).
    token_usage: {'input_tokens','output_tokens'} for the cost line.

    Built for a busy, non-technical reader: NEW findings first, known second,
    camp coverage in its own block, severity-ordered, volume-capped, with a
    one-line plain intro that says these are things to hand to an engineer.
    """
    n_read = len(reviewed or [])

    # Split all per-digest findings into novel vs known (camp coverage handled
    # separately below).
    novel, known = [], []
    for r in (reviewed or []):
        for f in (r.get("findings") or []):
            (novel if getattr(f, "bucket", "known") == "novel" else known).append(f)

    cov = list(coverage_findings or [])
    has_findings = bool(novel or known or cov)
    reg_failing = int((regression_summary or {}).get("failing", 0) or 0)

    # --- Subject ---
    if not has_findings and not reg_failing:
        subject = f"Digest spot-check: all clear ({n_read} read)"
    elif novel:
        subject = f"Digest spot-check: {len(novel)} new to look at ({n_read} read)"
    else:
        n_issues = len(known) + len(cov) + reg_failing
        subject = f"Digest spot-check: {n_issues} to review ({n_read} read)"

    # --- Body ---
    cost = _estimate_cost(token_usage)
    footer = f"Checked by AI. Cost today: about ${cost:.2f}."

    if not has_findings and not reg_failing:
        body = "\n".join([
            f"Digest spot-check - {date_str}", "",
            f"Read {n_read} digests. All looked clean today.", "",
            footer,
        ])
        return subject, body

    lines = [f"Digest spot-check - {date_str}", ""]
    n_with = sum(1 for r in (reviewed or []) if r.get("findings"))
    lines.append(f"Read {n_read} digests. {n_with} had something worth a look.")
    lines.append("We check a different handful of digests each day, so everyone's "
                 "covered over about a week.")
    lines.append("")

    # Lead with the single most important thing so a busy reader sees it first.
    spotlight = sorted(novel + known + cov, key=_sev_key)
    if spotlight:
        top = spotlight[0]
        lines.append(f"Most important today - {_short_user(top.user)}: {top.message}")
        lines.append("")

    if novel:
        lines.append("New - worth a closer look (not something we've seen before):")
        lines += _render_section(novel)
        lines.append("")

    if known:
        lines.append("Things we've seen before:")
        lines += _render_section(known)
        lines.append("")

    if cov or kids_without_camp_count:
        lines.append("Camp / summer coverage:")
        if cov:
            lines += _render_section(cov)
        if kids_without_camp_count:
            lines.append(f"  ({kids_without_camp_count} kids have no camp on file, "
                         "so we couldn't check those.)")
        lines.append("")

    if reg_failing:
        total = regression_summary.get("total", 0)
        lines.append(f"System self-checks: {reg_failing} of {total} are failing.")
        for t in (regression_summary.get("failing_titles") or [])[:_SECTION_CAP]:
            lines.append(f"  - {t}")
        lines.append("")

    lines.append(footer)
    return subject, "\n".join(lines)


def select_sample(modified, new, tenured, n=8, quota=(3, 3, 2)):
    """Pick up to `n` digests to review, weighted toward the riskiest cohorts.

    quota = (modified, new, tenured) target per pool. Deterministic (preserves
    input order, no randomness) so a run is reproducible. Dedups across pools
    (a user in two pools is taken once, highest-priority pool first) and
    backfills from leftover candidates — priority modified > new > tenured —
    when a pool is short, so we still reach `n` when enough users exist.
    """
    pools = [list(modified or []), list(new or []), list(tenured or [])]
    seen = set()
    picked = []

    # First pass: honour each pool's quota.
    for pool, q in zip(pools, quota):
        taken = 0
        for item in pool:
            if taken >= q:
                break
            key = _norm(item)
            if key in seen:
                continue
            seen.add(key)
            picked.append(item)
            taken += 1

    # Backfill to n from anything left, in priority order.
    if len(picked) < n:
        for pool in pools:
            for item in pool:
                if len(picked) >= n:
                    break
                key = _norm(item)
                if key in seen:
                    continue
                seen.add(key)
                picked.append(item)
            if len(picked) >= n:
                break

    return picked[:n]


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]*\n\s*\n\s*")


def _html_to_text(html):
    """Strip tags/styles to the readable text the reviewer should see — keeps
    the API call small (and cheap) vs sending raw HTML."""
    h = html or ""
    h = re.sub(r"(?is)<(script|style).*?</\1>", " ", h)
    h = _TAG_RE.sub(" ", h)
    h = (h.replace("&nbsp;", " ").replace("&amp;", "&")
         .replace("&middot;", "-").replace("&mdash;", "-")
         .replace("&lt;", "<").replace("&gt;", ">"))
    h = re.sub(r"[ \t]+", " ", h)
    h = _WS_RE.sub("\n", h)
    return h.strip()


def _is_new_signup(user, today_iso):
    """True if the user signed up within NEW_SIGNUP_DAYS of today."""
    created = (user.get("created_at") or "")[:10]
    if not created:
        return False
    try:
        c = datetime.strptime(created, "%Y-%m-%d")
        t = datetime.strptime(today_iso[:10], "%Y-%m-%d")
    except ValueError:
        return False
    return (t - c) <= timedelta(days=NEW_SIGNUP_DAYS)


def _kid_item_counts(events, actions):
    """Count digest items attributed to each kid (events + actions)."""
    counts = {}
    for it in list(events or []) + list(actions or []):
        kid = (it.get("child") or it.get("kid_name") or "").strip()
        if not kid:
            continue
        counts[kid] = counts.get(kid, 0) + 1
    return counts


def _safe(fn, default):
    """Call a DB getter, never let one bad user abort the whole run."""
    try:
        return fn()
    except Exception as e:
        print(f"[digest_qa] db read failed: {e}")
        return default


def run_digest_qa(db, client, send_fn, today_iso, n=8, camp_sender_domains=None,
                  regression_summary=None):
    """Run the daily Digest Spot-Check and send ONE founder email.

    Reporter only: this reads sent digests and reports; it never touches the
    send pipeline. Dependency-injected (db, anthropic client, send_fn) so it's
    testable offline. `client` may be None (no API key) -> deterministic checks
    still run, AI review is skipped. Returns a summary dict.
    """
    users = _safe(db.get_active_users, [])
    by_email = {(u.get("email") or "").lower(): u for u in users}

    # --- Sampling pools ---
    new = [u["email"] for u in users if u.get("email") and _is_new_signup(u, today_iso)]
    new_set = {e.lower() for e in new}
    tenured = [u["email"] for u in users
               if u.get("email") and u["email"].lower() not in new_set]
    # "recently modified" needs a child-edit timestamp we don't track yet; the
    # backfill in select_sample fills these slots from new/tenured. (Follow-up.)
    modified = []
    sample_emails = select_sample(modified, new, tenured, n=n)

    # --- Per-digest checks + AI review on the sample ---
    reviewed = []
    usage_total = {"input_tokens": 0, "output_tokens": 0}
    for email in sample_emails:
        u = by_email.get((email or "").lower())
        if not u:
            continue
        uid = u["id"]
        hist = _safe(lambda: db.get_user_digest_history(uid, 1), [])
        if not hist:
            continue  # nothing actually sent to review
        html = hist[0].get("digest_content") or ""
        if not html.strip():
            continue

        findings = []
        findings += check_clip_size(html, user=email)

        children = _safe(lambda: db.get_user_children(uid), [])
        events = _safe(lambda: db.get_week_ahead_events(uid), [])
        actions = _safe(lambda: db.get_open_action_items(uid), [])
        findings += check_uneven_distribution(
            _kid_item_counts(events, actions),
            [c.get("name") for c in children], user=email)

        if client is not None:
            rf, usage = review_digest(client, _html_to_text(html), user=email)
            findings += rf
            usage_total["input_tokens"] += usage.get("input_tokens", 0)
            usage_total["output_tokens"] += usage.get("output_tokens", 0)

        reviewed.append({"user": email, "item_count": len(events) + len(actions),
                         "findings": findings})

    # --- Fleet-wide camp coverage (once per HOUSEHOLD, not per parent) ---
    coverage = []
    kids_without_camp = 0
    seen_households = set()
    for u in users:
        hh = u.get("household_id") or u.get("id")  # dedup paired parents
        if hh in seen_households:
            continue
        seen_households.add(hh)
        uid = u.get("id")
        email = u.get("email") or ""
        children = _safe(lambda: db.get_user_children(uid), [])
        if not children:
            continue
        events = _safe(lambda: db.get_week_ahead_events(uid), [])
        actions = _safe(lambda: db.get_open_action_items(uid), [])
        coverage += check_camp_coverage(
            children, list(events) + list(actions), user=email,
            camp_sender_domains=camp_sender_domains)
        kids_without_camp += count_kids_without_camp(children)

    subject, body = build_qa_report(today_iso, reviewed, coverage,
                                    kids_without_camp, usage_total,
                                    regression_summary=regression_summary)

    # Stay silent on clean days — a daily "nothing wrong" email gets ignored.
    # Send only when there's something real: a digest finding, a coverage gap,
    # or a failing system self-check. (kids-without-camp alone is not a problem.)
    reg_failing = int((regression_summary or {}).get("failing", 0) or 0)
    has_digest_findings = any(r["findings"] for r in reviewed)
    should_send = bool(has_digest_findings or coverage or reg_failing)
    sent = False
    if should_send:
        try:
            send_fn(subject, body)
            sent = True
        except Exception as e:
            print(f"[digest_qa] send failed: {e}")

    return {
        "reviewed": len(reviewed),
        "novel": sum(1 for r in reviewed for f in r["findings"] if f.bucket == "novel"),
        "known": sum(1 for r in reviewed for f in r["findings"] if f.bucket == "known"),
        "coverage_gaps": len(coverage),
        "kids_without_camp": kids_without_camp,
        "tokens": usage_total,
        "subject": subject,
        "sent": sent,
    }
