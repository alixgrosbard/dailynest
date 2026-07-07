"""
User configuration module for DailyNest.
Loads user-specific configuration from the database.
"""

import json
import os
from typing import Dict, List, Optional
from pathlib import Path

import yaml

from database import Database

# Truthy/falsy tokens for env_flag — the two values the codebase has always used
# for feature-flag env vars. Case-insensitive, whitespace-stripped.
_ENV_TRUTHY = ('1', 'true', 'yes', 'on')
_ENV_FALSY = ('0', 'false', 'no', 'off')


def env_flag(name: str, default_on: bool = False) -> bool:
    """Read a boolean feature-flag environment variable, at CALL TIME (never
    cached — a Render env-var flip takes effect on the next call, no redeploy).

    Two house semantics, selected by ``default_on``:

    - ``default_on=False`` (a default-OFF flag): returns True only when the
      value is one of ``{'1','true','yes','on'}``. Unset, empty, or any other
      string ('garbage') is False.
    - ``default_on=True`` (a default-ON kill switch): returns True UNLESS the
      value is one of ``{'0','false','no','off'}``. Unset, empty, or any other
      string stays True (on).
    """
    raw = (os.environ.get(name) or '').strip().lower()
    if default_on:
        return raw not in _ENV_FALSY
    return raw in _ENV_TRUTHY


def load_system_config() -> Dict:
    """Load system-wide configuration from config.yaml."""
    config_path = Path(__file__).parent / "config.yaml"
    if config_path.exists():
        with open(config_path) as f:
            return yaml.safe_load(f) or {}
    return {}


def get_user_config(db: Database, user_id: str) -> Dict:
    """
    Build a complete configuration dict for a user.
    Combines user-specific settings from database with system defaults.
    """
    user = db.get_user(user_id)
    if not user:
        raise ValueError(f"User {user_id} not found")

    children = db.get_user_children(user_id)
    senders = db.get_user_watched_senders(user_id)
    system_config = load_system_config()

    return {
        # User identity
        'user_id': user_id,
        'user_email': user['email'],

        # Children configuration
        'children': [
            {
                'name': c['name'],
                'school': c.get('school'),
                'class_identifier': c.get('class_identifier'),
                'keywords': c.get('keywords', []) if isinstance(c.get('keywords'), list)
                           else json.loads(c['keywords']) if c.get('keywords') else []
            }
            for c in children
        ],

        # Watched senders from user config
        'watched_senders': [s['sender_pattern'] for s in senders],

        # Digest settings
        'digest': {
            'send_time': user.get('digest_time', '07:00'),
            'timezone': user.get('timezone', 'America/New_York')
        },

        # System-wide settings (from config.yaml)
        'watched_subjects': system_config.get('watched_subjects', []),
        'watched_body_phrases': system_config.get('watched_body_phrases', []),
        'scan_hours': system_config.get('scan_hours', 24),

        # Web server settings
        'web_server': system_config.get('web_server', {
            'base_url': 'http://localhost:5050'
        }),

        # Calendar settings
        'calendar': system_config.get('calendar', {
            'calendar_id': 'primary'
        })
    }


def get_user_children_for_parser(db: Database, user_id: str) -> List[Dict]:
    """Get children in the format expected by ClaudeParser."""
    children = db.get_user_children(user_id)
    return [
        {
            'name': c['name'],
            'school': c.get('school'),
            'class_identifier': c.get('class_identifier'),
            'keywords': c.get('keywords', []) if isinstance(c.get('keywords'), list)
                       else json.loads(c['keywords']) if c.get('keywords') else []
        }
        for c in children
    ]


def get_user_watched_patterns(db: Database, user_id: str) -> Dict[str, List[str]]:
    """Get all watched patterns for a user (for SmartScanner)."""
    senders = db.get_user_watched_senders(user_id)
    system_config = load_system_config()

    return {
        'senders': [s['sender_pattern'] for s in senders],
        'subjects': system_config.get('watched_subjects', []),
        'body_phrases': system_config.get('watched_body_phrases', [])
    }
