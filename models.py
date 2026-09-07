"""Single source of truth for Anthropic/vendor model IDs used across DailyNest.

Import a name from here instead of hardcoding a model string. Before this
file existed the same handful of model IDs were duplicated as bare string
literals in 14+ modules (a caller's fixed model constant) plus ~40 more
`config.get('claude', {}).get('model', '<literal>')` fallback sites in
main.py/web_server.py/oneshot_digest.py, all repeating whatever
config.yaml's claude.model already says. A model migration meant a grep
hunt across all of them; now it's an edit here.

config.yaml's `claude.model` stays the authoritative LIVE setting (read at
call time, so it can be changed without a redeploy in some paths) — these
constants are the fallback used when a config read fails, and the fixed
model for callers that intentionally never follow the config (the
briefing, the blog drafter, the verifier pass).
"""

# The default digest-pipeline model. Mirrors config.yaml's `claude.model`.
DEFAULT_MODEL = 'claude-sonnet-4-6'

# Cheaper/faster model for classification and verification passes.
HAIKU_MODEL = 'claude-haiku-4-5-20251001'

# Reserved for founder-facing / highest-stakes review (Chief of Staff
# briefing, blog drafting).
OPUS_MODEL = 'claude-opus-4-7'

# Cross-vendor check defaults (llm_client's writer-must-not-grade-itself
# rule: Grok writes, a different vendor checks).
DEFAULT_GROK_MODEL = 'grok-4.6'
DEFAULT_CHECK_OPENAI_MODEL = 'gpt-5.6-sol'
