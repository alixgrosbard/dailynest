"""Small model API capability checks shared by active callers."""


def model_accepts_temperature(model_id):
    """Return False for Opus models, whose API rejects temperature."""
    return 'opus' not in (model_id or '').lower()
