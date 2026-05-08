"""Drop-in helper for logging Anthropic .messages.create() responses
to claude_calls. Used by every Claude caller in the codebase
(claude_parser, smart_scanner, briefing_generator, blog_drafter,
kid_discovery, calendar_pdf_parser, digest_sender). Pulls
input_tokens + output_tokens off response.usage, persists to the
DB. Never raises — telemetry must not break a real Claude call.

Usage:
    from claude_usage import log as log_claude_call
    response = client.messages.create(model=..., messages=...)
    log_claude_call(response, caller='parser_batch', model=model, user_id=user_id)

caller is a free-form short string used to slice spend on /admin
(e.g. 'parser_batch', 'parser_verify', 'scanner_classify',
'briefing', 'blog_drafter', 'hero_compose'). Keep it consistent
across calls so the rollup actually rolls up.
"""

from typing import Optional


def log(response, caller: str, model: str = '', user_id: Optional[str] = None) -> None:
    """Record one Claude call's token usage. Fail-soft.

    response: anthropic.types.Message (or any object with a .usage
    attribute that has .input_tokens + .output_tokens).
    caller:   short identifier for /admin slicing.
    model:    model name string passed to messages.create. If empty,
              we'll try response.model.
    user_id:  optional — set when the call was made on behalf of a
              specific user (parser, scanner, hero compose). Leave
              None for system-level callers (briefing, blog drafter)."""
    try:
        usage = getattr(response, 'usage', None)
        if not usage:
            return
        from database import Database
        db = Database()
        db.record_claude_call(
            caller=caller,
            model=model or getattr(response, 'model', '') or '',
            input_tokens=getattr(usage, 'input_tokens', 0) or 0,
            output_tokens=getattr(usage, 'output_tokens', 0) or 0,
            user_id=user_id,
        )
    except Exception as e:
        print(f"[claude_usage] log failed: {e}")
