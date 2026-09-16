"""Shared SQLite fixtures for persistence integration tests."""

import uuid

import pytest

from database import Database


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / "test.db"))


def _make_user(db, **overrides):
    kwargs = {
        "email": f"{uuid.uuid4().hex}@example.com",
        "google_id": uuid.uuid4().hex,
        "display_name": "Test Parent",
    }
    kwargs.update(overrides)
    return db.create_user(**kwargs)
