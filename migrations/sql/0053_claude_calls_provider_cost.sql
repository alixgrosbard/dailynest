-- 0053_claude_calls_provider_cost
--
-- Accounting accuracy (AI-cost plan Step G, 2026-09-15). `claude_calls`
-- only ever stored the model name the CALLER passed, even when the
-- request was actually served by Grok (llm_client._RemapClient) or
-- OpenAI (llm_client._OpenAICheckClient), so the /admin spend card
-- priced non-Claude traffic at Claude list prices and showed the wrong
-- model. Failed calls (timeouts, 5xx, rate limits) were never recorded
-- at all, so their real cost/latency was invisible. Cache-read,
-- cache-write and reasoning tokens were dropped.
--
-- Mirrors the inline SQLite migration in database.py:_init_db (one
-- ALTER TABLE ADD COLUMN per column, matching the try/except-per-column
-- house pattern). See claude_usage.py for how these get filled in and
-- llm_pricing.py for how they turn into a dollar estimate at read time.
--
-- Additive + nullable, so existing rows are unaffected (read as
-- "unknown", never as a wrong guess) and no backfill is needed.
-- IF NOT EXISTS keeps this idempotent if re-applied.
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS provider TEXT;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS requested_model TEXT;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS outcome TEXT;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS duration_ms INTEGER;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS cache_read_tokens INTEGER;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS cache_write_tokens INTEGER;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS reasoning_tokens INTEGER;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS billed_usd DOUBLE PRECISION;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS job_id TEXT;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS attempt INTEGER;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS source_kind TEXT;
ALTER TABLE claude_calls ADD COLUMN IF NOT EXISTS error_class TEXT;
CREATE INDEX IF NOT EXISTS idx_claude_calls_provider ON claude_calls(provider, called_at);
