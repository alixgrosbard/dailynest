"""Fleet switch for durable Digest source and control identity.

Unset is ON. Set DIGEST_CONTROLS_V2=0 to restore the pre-PR MEMORY prompt
shape and persistence path. This does not restore older index-first source
resolution.

SUNSET: remove the OFF path after historical source repair and two clean weeks
of delivered-link and parent-control verification.
"""
import os


FLAG = 'DIGEST_CONTROLS_V2'


def enabled():
    return str(os.environ.get(FLAG) or '').strip().lower() not in (
        '0', 'false', 'no', 'off')
