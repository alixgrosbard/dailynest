"""
Chief of Staff briefing generator.

Pulls metrics from SQLite + Stripe, asks Claude for a one-line English
summary, and writes a new row to the briefing_snapshots table.

Entry point: generate_briefing() — called by the Render cron job (hourly)
and by the /admin/briefing/regenerate route (manual refresh).
"""

import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

import anthropic
import pytz
import stripe

from database import Database
import llm_client


# Model used for the one-line summary. Swap here to change globally.
from models import OPUS_MODEL

BRIEFING_MODEL = OPUS_MODEL

# Boundary for "customer needs attention": no successful digest in this many days.
ATTENTION_STALE_DAYS = 3

# The briefing is Alix's business view, so "today" / "this week" always mean
# what they mean in New York, regardless of where customers live. The DB
# stores created_at in UTC — we convert to UTC only at query time.
BRIEFING_TZ = pytz.timezone('America/New_York')


def generate_briefing(db: Database = None) -> Dict:
    """
    Collect metrics, ask Claude for a summary, write one row, return it.

    Always returns a dict with the inserted row fields (even if the Claude
    call fails — we fall back to a locally-generated summary so the cron
    never silently produces an empty briefing).
    """
    db = db or Database()

    metrics = _collect_metrics(db)

    try:
        metrics['summary_text'] = _generate_summary(metrics)
    except Exception as e:
        print(f"[Briefing] Claude summary failed, using fallback: {e}")
        metrics['summary_text'] = _fallback_summary(metrics)

    row_id = db.insert_briefing_snapshot(metrics)
    print(f"[Briefing] Inserted snapshot id={row_id}: {metrics['summary_text']}")

    latest = db.get_latest_briefing() or {}
    return latest


# ============ METRIC COLLECTION ============


def _collect_metrics(db: Database) -> Dict:
    """Gather every metric the briefing needs."""
    signups = _signup_counts(db)
    digests = _digest_counts_24h(db)

    # Each of the next two is allowed to fail independently — a Stripe outage
    # shouldn't blank out signup numbers, and vice versa.
    try:
        mrr_cents, active_subs = _stripe_mrr_and_subs()
    except Exception as e:
        print(f"[Briefing] Stripe metric lookup failed: {e}")
        mrr_cents, active_subs = 0, 0

    try:
        needing_attention = _customers_needing_attention(db)
    except Exception as e:
        print(f"[Briefing] Attention query failed: {e}")
        needing_attention = 0

    # Content pipeline counts. Allowed to fail silently — Notion outages
    # shouldn't break the briefing.
    pipeline = _content_pipeline_summary()

    return {
        'signups_today': signups['today'],
        'signups_this_week': signups['this_week'],
        'signups_last_week': signups['last_week'],
        'mrr_cents': mrr_cents,
        'active_subscribers': active_subs,
        'digests_sent_24h': digests['sent'],
        'digests_failed_24h': digests['failed'],
        'customers_needing_attention': needing_attention,
        'pipeline_ready_for_review': pipeline['ready_for_review'],
        'pipeline_publishing_today': pipeline['publishing_today'],
    }


def _content_pipeline_summary() -> Dict[str, int]:
    """Lightweight pipeline counts for the briefing. Returns zeros on any error."""
    try:
        from blog_drafter import get_pipeline_summary
        result = get_pipeline_summary()
        if not result.get('available'):
            return {'ready_for_review': 0, 'publishing_today': 0}
        return {
            'ready_for_review': result['counts'].get('Ready for Review', 0),
            'publishing_today': len(result.get('publishing_today', [])),
        }
    except Exception as e:
        print(f"[Briefing] Pipeline summary failed: {e}")
        return {'ready_for_review': 0, 'publishing_today': 0}


def _signup_counts(db: Database) -> Dict[str, int]:
    """
    Count user signups in three windows, anchored to New York local time:
      - today:     since 00:00 ET today
      - this_week: since Monday 00:00 ET of current week
      - last_week: Monday 00:00 ET previous week through Sunday 23:59 ET

    DB stores created_at in UTC, so we compute boundaries in ET then
    convert each to UTC for the SQL comparison.
    """
    now_ny = datetime.now(BRIEFING_TZ)
    today_start_ny = now_ny.replace(hour=0, minute=0, second=0, microsecond=0)
    # Monday of current week (Mon=0 … Sun=6)
    this_week_start_ny = today_start_ny - timedelta(days=now_ny.weekday())
    last_week_start_ny = this_week_start_ny - timedelta(days=7)
    last_week_end_ny = this_week_start_ny  # exclusive

    def _to_utc_sql(dt_ny: datetime) -> str:
        return dt_ny.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

    with db._connection() as conn:
        cursor = conn.cursor()

        def _count(sql: str, args: tuple) -> int:
            cursor.execute(sql, args)
            row = cursor.fetchone()
            return row[0] if row else 0

        today = _count(
            "SELECT COUNT(*) FROM users WHERE created_at >= ?",
            (_to_utc_sql(today_start_ny),),
        )
        this_week = _count(
            "SELECT COUNT(*) FROM users WHERE created_at >= ?",
            (_to_utc_sql(this_week_start_ny),),
        )
        last_week = _count(
            "SELECT COUNT(*) FROM users WHERE created_at >= ? AND created_at < ?",
            (_to_utc_sql(last_week_start_ny), _to_utc_sql(last_week_end_ny)),
        )

    return {'today': today, 'this_week': this_week, 'last_week': last_week}


def _digest_counts_24h(db: Database) -> Dict[str, int]:
    """Count digest_jobs in the last 24h, split by success/fail."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(sep=' ')
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT status, COUNT(*) FROM digest_jobs
               WHERE created_at >= ? GROUP BY status""",
            (cutoff,),
        )
        by_status = {row[0]: row[1] for row in cursor.fetchall()}

    sent = by_status.get('success', 0)
    # Treat anything that isn't "success" or still-"running" as a failure.
    failed = sum(v for k, v in by_status.items() if k not in ('success', 'running'))
    return {'sent': sent, 'failed': failed}


def _customers_needing_attention(db: Database) -> int:
    """
    Count onboarded+active users whose most recent digest_job is either
    a failure, or a success older than ATTENTION_STALE_DAYS ago.

    Users with no digest_jobs at all are skipped (they may be brand new
    or just onboarded — the catch-up loop in scheduler.py handles them).
    """
    stale_cutoff = (
        datetime.now(timezone.utc) - timedelta(days=ATTENTION_STALE_DAYS)
    ).isoformat(sep=' ')

    sql = """
        WITH latest AS (
            SELECT j.user_id, j.status, j.created_at,
                   ROW_NUMBER() OVER (PARTITION BY j.user_id ORDER BY j.created_at DESC) AS rn
            FROM digest_jobs j
            JOIN users u ON u.id = j.user_id
            WHERE u.is_active = 1 AND u.onboarding_complete = 1
        )
        SELECT COUNT(*) FROM latest
        WHERE rn = 1
          AND (status != 'success' OR created_at < ?)
    """
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, (stale_cutoff,))
        row = cursor.fetchone()
        return row[0] if row else 0


def _stripe_mrr_and_subs() -> (int, int):
    """
    Return (mrr_cents, active_subscriber_count) by walking Stripe's
    active subscriptions. Annual subs are normalized to monthly.
    """
    api_key = os.environ.get('STRIPE_SECRET_KEY', '')
    if not api_key:
        print("[Briefing] STRIPE_SECRET_KEY not set; reporting MRR as 0")
        return 0, 0

    stripe.api_key = api_key

    total_cents = 0
    active_count = 0

    # status='active' excludes trialing/canceled. Paginate until exhausted.
    for sub in stripe.Subscription.list(status='active', limit=100).auto_paging_iter():
        active_count += 1
        for item in sub['items']['data']:
            price = item.get('price') or {}
            amount = price.get('unit_amount') or 0
            qty = item.get('quantity') or 1
            interval = (price.get('recurring') or {}).get('interval', 'month')
            interval_count = (price.get('recurring') or {}).get('interval_count', 1) or 1

            months = _interval_to_months(interval, interval_count)
            if months > 0:
                total_cents += int(round((amount * qty) / months))

    return total_cents, active_count


def _interval_to_months(interval: str, interval_count: int) -> float:
    """Approximate months in a Stripe billing interval."""
    mapping = {'day': 1 / 30, 'week': 1 / 4.345, 'month': 1.0, 'year': 12.0}
    return mapping.get(interval, 1.0) * interval_count


# ============ CLAUDE SUMMARY ============


def _generate_summary(metrics: Dict) -> str:
    """Ask Claude for a brief, calm status update (max 20 words)."""
    client = llm_client.make_client(timeout=llm_client.client_timeout(30.0))

    mrr_dollars = metrics['mrr_cents'] / 100
    total_digests = metrics['digests_sent_24h'] + metrics['digests_failed_24h']
    delivery_pct = (
        100 * metrics['digests_sent_24h'] / total_digests
        if total_digests else None
    )
    delivery_line = (
        f"{delivery_pct:.0f}% delivery ({metrics['digests_sent_24h']} sent, "
        f"{metrics['digests_failed_24h']} failed)"
        if delivery_pct is not None else "no digests ran"
    )

    pipeline_line = _pipeline_line_for_prompt(metrics)

    prompt = f"""You are writing a brief status update for Alix, founder of DailyNest. Think of it as a competent chief of staff giving a 30-second verbal update. Calm, factual, useful. Not a marketing email. Not a doom forecast. Not a pep talk.

Context about the business:
DailyNest is in pre-launch. CASA verification (Google's production review for Gmail apps) is not yet complete. Signups, MRR, and active subscriber counts are EXPECTED to be low. Do not flag low signups, low MRR, or low active subs as problems unless they regress meaningfully from prior baselines.

Style rules (strict):
- Maximum 20 words.
- Never use em dashes. Use periods or commas instead.
- No exclamation points.
- No editorializing about whether numbers are good or bad.
- State what happened, not how to feel about it.
- Use specific numbers from the metrics provided.
- Do not invent customer names or details that are not in the data.
- If everything is healthy, say so plainly.
- If something is genuinely broken (failed digests, payment errors, stale customers), name it specifically with the count.
- Mention the content pipeline ONLY if there is a draft ready for review or a post publishing today. Otherwise skip the pipeline entirely.

Examples of the right tone (match the style, do not copy the specifics):
- "1 signup today, 2 on waitlist. Digest delivery 100%. No issues."
- "Quiet day. 0 signups, no failed digests. Allison Rothbart's last digest was 3 hours late."
- "2 customers need attention: failed digests for Sarah M. and Mike K. Otherwise normal."
- "0 signups today. Digest delivery 100%. 1 blog draft ready for review."

Today's metrics:
- Signups today: {metrics['signups_today']}
- Signups this week: {metrics['signups_this_week']} (last week: {metrics['signups_last_week']})
- MRR: ${mrr_dollars:,.0f}
- Active subscribers: {metrics['active_subscribers']}
- Digests in last 24h: {delivery_line}
- Customers needing attention: {metrics['customers_needing_attention']}
{pipeline_line}
Write the update. Just the update text, no preamble."""

    response = client.messages.create(
        model=BRIEFING_MODEL,
        max_tokens=120,
        messages=[{"role": "user", "content": prompt}],
    )
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='briefing', model=BRIEFING_MODEL)
    except Exception:
        pass

    text = llm_client.response_text(response).strip()
    # Strip quotes if Claude wraps the sentence
    if text.startswith('"') and text.endswith('"'):
        text = text[1:-1]
    return text


def _pipeline_line_for_prompt(metrics: Dict) -> str:
    """
    Only include a pipeline line in the prompt when there is something to say.
    If both counts are 0, return empty string so the model isn't tempted to
    talk about it.
    """
    ready = metrics.get('pipeline_ready_for_review', 0) or 0
    today = metrics.get('pipeline_publishing_today', 0) or 0
    if ready == 0 and today == 0:
        return ''
    parts = []
    if ready:
        parts.append(f"{ready} blog draft(s) ready for review")
    if today:
        parts.append(f"{today} post(s) publishing today")
    return f"- Content pipeline: {'; '.join(parts)}\n"


def _fallback_summary(metrics: Dict) -> str:
    """Deterministic summary used when the Claude call fails."""
    parts = [f"{metrics['signups_today']} signup(s) today"]
    parts.append(f"${metrics['mrr_cents'] / 100:,.0f} MRR")
    parts.append(f"{metrics['active_subscribers']} active")
    if metrics['digests_failed_24h'] > 0:
        parts.append(f"{metrics['digests_failed_24h']} digest failures")
    if metrics['customers_needing_attention'] > 0:
        parts.append(f"{metrics['customers_needing_attention']} need attention")
    return "; ".join(parts) + "."


if __name__ == '__main__':
    result = generate_briefing()
    print(result)
