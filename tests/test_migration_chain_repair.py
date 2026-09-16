"""Regression tests for the repaired 0046 migration chain.

The PostgreSQL cases run only when the caller supplies the URL for a fresh,
disposable local test database in ``DAILYNEST_MIGRATION_TEST_URL``.  They never
read the application's DATABASE_URL or the shared PG_TEST_URL.
"""

import os
import uuid
from io import StringIO

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _alembic_config(url=None):
    config = Config(os.path.join(ROOT, "alembic.ini"))
    if url is not None:
        # ConfigParser treats percent-encoded URL query bytes as interpolation;
        # doubling here stores the literal percent for SQLAlchemy to decode.
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def test_repaired_revision_graph_has_one_head_and_preserves_stamps():
    script = ScriptDirectory.from_config(_alembic_config())

    assert script.get_heads() == ["0054"]
    assert script.get_revision("0046").down_revision == "0045"
    assert script.get_revision(
        "0046_school_calendar_event_scope"
    ).down_revision == "0046"
    assert script.get_revision("0047").down_revision == (
        "0046_school_calendar_event_scope"
    )
    for revision in ("0047", "0048", "0049", "0050"):
        assert script.get_revision(revision) is not None
    assert script.get_revision("0051").down_revision == "0050"


def test_reconciliation_offline_sql_is_duplicate_column_safe():
    from alembic import command

    config = _alembic_config("postgresql://ledger_test@127.0.0.1/ledger_migration_repair")
    output = StringIO()
    config.output_buffer = output
    command.upgrade(config, "head", sql=True)
    rendered = output.getvalue()

    assert "ALTER TABLE digest_jobs ADD COLUMN IF NOT EXISTS checkpoint_build_id" in rendered
    assert "ALTER TABLE digest_jobs ADD COLUMN IF NOT EXISTS checkpoint_lease_token" in rendered


def test_reconciliation_downgrade_explicitly_refuses_data_collapsing_rollback():
    import importlib

    migration = importlib.import_module(
        "migrations.versions.0051_migration_reconciliation"
    )
    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        migration.downgrade()


def _migration_url():
    from sqlalchemy.engine import make_url

    url = os.environ.get("DAILYNEST_MIGRATION_TEST_URL")
    if not url or not url.startswith(("postgresql://", "postgres://")):
        pytest.skip(
            "set DAILYNEST_MIGRATION_TEST_URL to a disposable localhost "
            "PostgreSQL URL to run migration execution tests"
        )
    if make_url(url).host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("DAILYNEST_MIGRATION_TEST_URL must target localhost")
    return url


@pytest.fixture
def migration_schema(monkeypatch):
    """Yield a unique search-path schema on the explicitly supplied server."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    base_url = make_url(_migration_url())
    schema = "dn_migration_" + uuid.uuid4().hex[:12]
    engine = create_engine(base_url)
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    test_url = base_url.set(
        query={**base_url.query, "options": f"-csearch_path={schema},public"}
    )
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("PG_TEST_URL", raising=False)
    try:
        yield test_url.render_as_string(hide_password=False), schema
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def _upgrade(url, revision="head"):
    from alembic import command

    command.upgrade(_alembic_config(url), revision)


def _connect(url):
    from sqlalchemy import create_engine

    return create_engine(url)


def _apply_sql_file(conn, filename):
    from sqlalchemy import text

    path = os.path.join(ROOT, "migrations", "sql", filename)
    with open(path) as handle:
        sql = "".join(line.split("--", 1)[0] + "\n" for line in handle)
    for statement in sql.split(";"):
        if statement.strip():
            conn.execute(text(statement.strip()))


def _assert_final_schema(engine):
    from sqlalchemy import text

    with engine.connect() as conn:
        columns = {
            (row[0], row[1])
            for row in conn.execute(
                text(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name IN ('digest_jobs', 'pending_events')"
                )
            )
        }
        assert {("digest_jobs", "checkpoint_build_id"),
                ("digest_jobs", "checkpoint_lease_token"),
                ("pending_events", "school_calendar_key"),
                ("pending_events", "school_calendar_audience")} <= columns
        index = conn.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema() "
                "AND indexname = 'idx_pending_events_dedup'"
            )
        ).scalar()
        assert "start_time" in index and "child_name" in index


def test_fresh_upgrade_reaches_final_schema_and_is_repeat_safe(migration_schema):
    url, _ = migration_schema
    from sqlalchemy import text

    _upgrade(url)
    engine = _connect(url)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0054"
        admission_columns = {
            row[0] for row in conn.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=current_schema() AND "
                "table_name='briefing_memory_source_admissions'"))
        }
        assert {"source_version", "manifest_checksum", "manifest_digest",
                "manifest_schema"} <= admission_columns
    _assert_final_schema(engine)
    _upgrade(url)
    engine.dispose()


def test_populated_upgrade_to_context_controls_preserves_legacy_rows(migration_schema):
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text

    _upgrade(url, "0052")
    engine = _connect(url)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id,email,google_id) VALUES ('pop-owner','pop@example.com','pop-google')"))
        conn.execute(text(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) "
            "VALUES ('pop-event','pop-owner','Pop event','2026-09-20')"))
        conn.execute(text(
            "INSERT INTO parent_item_decisions "
            "(decision_id,user_id,item_kind,item_id,title_normalized) "
            "VALUES ('pop-parent','pop-owner','event','pop-event','pop event')"))
        conn.execute(text(
            "INSERT INTO parent_decision_targets "
            "(decision_id,item_kind,item_id) VALUES ('pop-parent','event','pop-event')"))
        conn.execute(text(
            "INSERT INTO briefing_context_facts "
            "(user_id,context_id,revision,accepted_fields_json,source_mailbox_user_id,"
            "source_email_id,source_timestamp,source_version,evidence_records_json,"
            "relationships_json,lifecycle_status,originating_build_id,created_at,updated_at) "
            "VALUES ('pop-owner','pop-context',0,'{\"description\":\"Keep\"}',"
            "'pop-owner','pop-mail','2026-09-14 12:00:00',"
            "'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',"
            "'{\"description\":{}}','[]','active','pop-build',"
            "'2026-09-14 15:00:00','2026-09-14 15:00:00')"))
    with engine.connect() as conn:
        legacy_indexes = conn.execute(text(
            "SELECT indexname,indexdef FROM pg_indexes "
            "WHERE schemaname=current_schema() AND tablename IN "
            "('parent_item_decisions','parent_decision_targets','briefing_context_facts') "
            "ORDER BY indexname")).fetchall()
        legacy_parent_rows = conn.execute(text(
            "SELECT * FROM parent_item_decisions ORDER BY sequence_id")).fetchall()
        legacy_target_rows = conn.execute(text(
            "SELECT * FROM parent_decision_targets ORDER BY decision_id,item_kind,item_id")).fetchall()
        legacy_context_rows = conn.execute(text(
            "SELECT * FROM briefing_context_facts ORDER BY user_id,context_id")).fetchall()
        sequence_name = conn.execute(text(
            "SELECT pg_get_serial_sequence('parent_item_decisions','sequence_id')")).scalar()
        legacy_sequence_state = conn.execute(
            text(f"SELECT last_value,is_called FROM {sequence_name}")).fetchone()
    _upgrade(url)
    _upgrade(url)
    with engine.connect() as conn:
        current_indexes = conn.execute(text(
            "SELECT indexname,indexdef FROM pg_indexes "
            "WHERE schemaname=current_schema() AND tablename IN "
            "('parent_item_decisions','parent_decision_targets','briefing_context_facts') "
            "AND indexname NOT IN ('idx_briefing_context_parent_item','idx_briefing_context_parent_active') "
            "ORDER BY indexname")).fetchall()
        assert current_indexes == legacy_indexes
        assert conn.execute(text(
            "SELECT * FROM parent_item_decisions ORDER BY sequence_id"
        )).fetchall() == legacy_parent_rows
        assert conn.execute(text(
            "SELECT * FROM parent_decision_targets ORDER BY decision_id,item_kind,item_id"
        )).fetchall() == legacy_target_rows
        assert conn.execute(text(
            "SELECT * FROM briefing_context_facts ORDER BY user_id,context_id"
        )).fetchall() == legacy_context_rows
        assert conn.execute(
            text(f"SELECT last_value,is_called FROM {sequence_name}")).fetchone() == legacy_sequence_state
        assert conn.execute(text(
            "SELECT count(*) FROM briefing_context_parent_decisions"
        )).scalar() == 0
        assert conn.execute(text(
            "SELECT indexname FROM pg_indexes WHERE schemaname=current_schema() "
            "AND indexname IN ('idx_briefing_context_parent_item','idx_briefing_context_parent_active')"
        )).fetchall() == [('idx_briefing_context_parent_item',),
                          ('idx_briefing_context_parent_active',)]
    with pytest.raises(Exception, match="Cannot safely downgrade"):
        command.downgrade(_alembic_config(url), "0052")
    engine.dispose()


def test_populated_sqlite_reinitialization_preserves_pre0053_rows(tmp_path):
    """The inline SQLite head upgrade must be additive on a populated store."""
    from database import Database
    import sqlite3

    path = tmp_path / "pre0053.db"
    db = Database(db_path=str(path))
    owner = "sqlite-pop-owner"
    with db._connection() as conn:
        conn.execute("INSERT INTO users (id,email,google_id) VALUES (?,?,?)",
                     (owner, "sqlite-pop@example.com", "sqlite-pop-google"))
        conn.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) "
            "VALUES (?,?,?,?)",
            ("sqlite-pop-event", owner, "School event", "2026-09-20"))
        conn.execute(
            "INSERT INTO parent_item_decisions "
            "(decision_id,user_id,item_kind,item_id,title_normalized) "
            "VALUES (?,?,?,?,?)",
            ("sqlite-pop-parent", owner, "event", "sqlite-pop-event", "school event"))
        conn.execute(
            "INSERT INTO parent_decision_targets (decision_id,item_kind,item_id) "
            "VALUES (?,?,?)",
            ("sqlite-pop-parent", "event", "sqlite-pop-event"))
        conn.execute(
            "INSERT INTO briefing_context_facts "
            "(user_id,context_id,revision,accepted_fields_json,source_mailbox_user_id,"
            "source_email_id,source_timestamp,source_version,evidence_records_json,"
            "relationships_json,lifecycle_status,originating_build_id,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (owner, "sqlite-pop-context", 0, '{"description":"Keep"}', owner,
             "sqlite-pop-mail", "2026-09-14 12:00:00", "a" * 64,
             '{"description":{}}', "[]", "active", "sqlite-pop-build",
             "2026-09-14 15:00:00", "2026-09-14 15:00:00"))
        conn.execute("DROP TABLE briefing_context_parent_decisions")

        legacy_sequence = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='parent_item_decisions'").fetchone()[0]
        legacy_indexes = conn.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='index' AND "
            "tbl_name IN ('parent_item_decisions','parent_decision_targets',"
            "'briefing_context_facts') ORDER BY name").fetchall()
        legacy_parent_rows = conn.execute(
            "SELECT * FROM parent_item_decisions ORDER BY sequence_id").fetchall()
        legacy_target_rows = conn.execute(
            "SELECT * FROM parent_decision_targets ORDER BY decision_id,item_kind,item_id").fetchall()
        legacy_context_rows = conn.execute(
            "SELECT * FROM briefing_context_facts ORDER BY user_id,context_id").fetchall()

    Database._initialized_dbs.discard(str(path.resolve()))
    reinitialized = Database(db_path=str(path))
    Database._initialized_dbs.discard(str(path.resolve()))
    Database(db_path=str(path))

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT seq FROM sqlite_sequence "
                           "WHERE name='parent_item_decisions'").fetchone()[0] == legacy_sequence
        assert conn.execute("SELECT * FROM parent_item_decisions ORDER BY sequence_id").fetchall() == legacy_parent_rows
        assert conn.execute("SELECT * FROM parent_decision_targets ORDER BY decision_id,item_kind,item_id").fetchall() == legacy_target_rows
        assert conn.execute("SELECT * FROM briefing_context_facts ORDER BY user_id,context_id").fetchall() == legacy_context_rows
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND "
                           "name='briefing_context_parent_decisions'").fetchone()
        assert conn.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='index' AND "
            "tbl_name IN ('parent_item_decisions','parent_decision_targets',"
            "'briefing_context_facts') AND name NOT LIKE 'idx_briefing_context_parent_%' "
            "ORDER BY name").fetchall() == legacy_indexes
    assert reinitialized.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"]


def test_stamped_0046_checkpoint_only_gets_school_branch(migration_schema):
    url, _ = migration_schema
    from sqlalchemy import text

    _upgrade(url, "0046")
    engine = _connect(url)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0046"
        assert conn.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = current_schema() "
                "AND table_name = 'briefing_builds'"
            )
        ).scalar() == 1
    _upgrade(url)
    _assert_final_schema(engine)
    engine.dispose()


def test_stamped_0046_school_only_gets_checkpoint_branch(migration_schema):
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text

    _upgrade(url, "0045")
    engine = _connect(url)
    with engine.begin() as conn:
        # 0045 still carries the original 0001 date/title-only non-calendar
        # index.  Recreate the exact 0046 partial predicate to model the
        # deployed school-only payload, which must upgrade without losing rows.
        for statement in (
            "ALTER TABLE pending_events ADD COLUMN school_calendar_key TEXT",
            "ALTER TABLE pending_events ADD COLUMN school_calendar_audience TEXT",
        ):
            conn.execute(text(statement))
        conn.execute(text("DROP INDEX idx_pending_events_dedup"))
        conn.execute(text(
            """CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events(
                user_id,
                substr(coalesce(start_time, ''), 1, 10),
                lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' '))
            ) WHERE school_calendar_key IS NULL"""
        ))
        conn.execute(text(
            """CREATE UNIQUE INDEX idx_pending_events_school_calendar ON pending_events(
                user_id, school_calendar_key,
                substr(coalesce(start_time, ''), 1, 10),
                lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' ')),
                coalesce(school_calendar_audience, '')
            ) WHERE school_calendar_key IS NOT NULL"""
        ))
        conn.execute(text("UPDATE alembic_version SET version_num = '0046'"))
    command.upgrade(_alembic_config(url), "0051")
    _assert_final_schema(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM briefing_builds")).scalar() == 0
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0051"
    engine.dispose()


def test_both_0046_payloads_survive_ambiguous_0046_stamp(migration_schema):
    """A database with both payloads applied must be unchanged by repair."""
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text

    # Apply both original 0046 payloads, but leave later revisions unapplied.
    _upgrade(url, "0046_school_calendar_event_scope")
    engine = _connect(url)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id, email, google_id) "
            "VALUES ('both-u', 'both@example.com', 'google-both')"
        ))
        conn.execute(text(
            "INSERT INTO briefing_builds (build_id, owner_id, slot_key, purpose, "
            "generation, input_manifest, input_digest, pipeline_version, status, "
            "created_at, updated_at) VALUES "
            "('both-build', 'both-u', 'slot', 'scheduled', 1, :manifest, "
            "'both-digest', 'v1', 'complete', '2026-09-14 09:00', '2026-09-14 09:01')"
        ), {"manifest": '{"source":"both"}'})
        conn.execute(text(
            "INSERT INTO briefing_checkpoints (build_id, stage_key, input_digest, "
            "schema_version, payload, checksum, completed_at) VALUES "
            "('both-build', 'gather', 'both-digest', 1, :payload, 'both-checksum', "
            "'2026-09-14 09:00')"
        ), {"payload": '{"items":["kept"]}'})
        conn.execute(text(
            "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name, "
            "school_calendar_key, school_calendar_audience) VALUES "
            "('both-event', 'both-u', 'School closed', '2099-01-02 09:00', 'Jack', "
            "'north', '[\"Jack\"]')"
        ))
        conn.execute(text("UPDATE alembic_version SET version_num = '0046'"))
        before_builds = conn.execute(text(
            "SELECT * FROM briefing_builds ORDER BY build_id"
        )).all()
        before_checkpoints = conn.execute(text(
            "SELECT * FROM briefing_checkpoints ORDER BY build_id, stage_key"
        )).all()
        before_events = conn.execute(text(
            "SELECT event_id, user_id, title, start_time, child_name, "
            "school_calendar_key, school_calendar_audience "
            "FROM pending_events ORDER BY event_id"
        )).all()

    command.upgrade(_alembic_config(url), "0051")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0051"
        assert conn.execute(text("SELECT * FROM briefing_builds ORDER BY build_id")).all() == before_builds
        assert conn.execute(text("SELECT * FROM briefing_checkpoints ORDER BY build_id, stage_key")).all() == before_checkpoints
        after_events = conn.execute(text(
            "SELECT event_id, user_id, title, start_time, child_name, "
            "school_calendar_key, school_calendar_audience "
            "FROM pending_events ORDER BY event_id"
        )).all()
        assert after_events == before_events
    engine.dispose()


@pytest.mark.parametrize("stamped_revision", ["0047", "0048", "0049"])
def test_stamped_later_revision_gets_school_columns_before_0050(
    migration_schema, stamped_revision
):
    """A pre-repair stamp must not make 0050 reference missing columns."""
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text

    _upgrade(url, "0046")
    engine = _connect(url)
    with engine.begin() as conn:
        _apply_sql_file(conn, "0047_classroom_opening_receipts.sql")
        if stamped_revision in {"0048", "0049"}:
            _apply_sql_file(conn, "0048_submitted_sources.sql")
        if stamped_revision == "0049":
            _apply_sql_file(conn, "0049_native_email_sources.sql")
        conn.execute(
            text("UPDATE alembic_version SET version_num = :revision"),
            {"revision": stamped_revision},
        )
    command.upgrade(_alembic_config(url), "0051")
    _assert_final_schema(engine)
    engine.dispose()


def test_stamped_0050_reconciliation_adds_missing_branch_without_data_loss(
    migration_schema,
):
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text

    _upgrade(url, "0045")
    engine = _connect(url)
    with engine.begin() as conn:
        # Simulate a database stamped 0050 before the duplicate 0046 was
        # repaired.  Drop the historical identity so rows can demonstrate
        # the final index's sibling/time distinctions.
        conn.execute(text("DROP INDEX idx_pending_events_dedup"))
        conn.execute(
            text(
                "ALTER TABLE pending_events ADD COLUMN school_calendar_key TEXT"
            )
        )
        conn.execute(
            text(
                "ALTER TABLE pending_events ADD COLUMN school_calendar_audience TEXT"
            )
        )
        conn.execute(text(
            "ALTER TABLE pending_events ADD COLUMN source_mailbox_user_id TEXT"
        ))
        conn.execute(
            text(
                "INSERT INTO users (id, email, google_id) "
                "VALUES ('u', 'u@example.com', 'google-u')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name) "
                "VALUES ('jack-09', 'u', 'Same title', '2099-01-01 09:00', 'Jack')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name) "
                "VALUES ('lucie-09', 'u', 'Same title', '2099-01-01 09:00', 'Lucie')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name) "
                "VALUES ('jack-10', 'u', 'Same title', '2099-01-01 10:00', 'Jack')"
            )
        )
        conn.execute(text(
            "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name, "
            "school_calendar_key, school_calendar_audience) VALUES "
            "('north-09', 'u', 'Same title', '2099-01-01 09:00', 'Jack', 'north', '[\"Jack\"]'), "
            "('north-other-audience', 'u', 'Same title', '2099-01-01 09:00', 'Jack', 'north', '[\"Lucie\"]'), "
            "('south-09', 'u', 'Same title', '2099-01-01 09:00', 'Jack', 'south', '[\"Jack\"]')"
        ))
        conn.execute(text("UPDATE alembic_version SET version_num = '0050'"))
    with engine.connect() as conn:
        before_events = conn.execute(text(
            "SELECT * FROM pending_events ORDER BY event_id"
        )).all()
    command.upgrade(_alembic_config(url), "0051")
    with engine.connect() as conn:
        after_events = conn.execute(text(
            "SELECT * FROM pending_events ORDER BY event_id"
        )).all()
        assert len(after_events) == 6
        assert after_events == before_events
        assert conn.execute(text("SELECT count(*) FROM briefing_builds")).scalar() == 0
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0051"
        assert conn.execute(
            text(
                "SELECT count(*) FROM pg_indexes "
                "WHERE schemaname = current_schema() "
                "AND indexname = 'idx_pending_events_school_calendar'"
            )
        ).scalar() == 1
        assert {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = current_schema() "
                    "AND table_name IN ('briefing_builds', 'briefing_checkpoints')"
                )
            )
        } == {"briefing_builds", "briefing_checkpoints"}
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name) "
                "VALUES ('duplicate-email', 'u', 'Same title', '2099-01-01 09:00', 'Jack')"
            ))
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name, "
                "school_calendar_key, school_calendar_audience) VALUES "
                "('duplicate-school', 'u', 'Same title', '2099-01-01 09:00', 'Jack', "
                "'north', '[\"Jack\"]')"
            ))
    command.upgrade(_alembic_config(url), "head")
    engine.dispose()


def test_stamped_0050_preserves_existing_checkpoint_payload_during_repair(
    migration_schema,
):
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text

    # This is the checkpoint-only shape that could have been stamped 0050
    # before the school branch was discovered.
    _upgrade(url, "0046")
    engine = _connect(url)
    with engine.begin() as conn:
        _apply_sql_file(conn, "0047_classroom_opening_receipts.sql")
        _apply_sql_file(conn, "0048_submitted_sources.sql")
        _apply_sql_file(conn, "0049_native_email_sources.sql")
        conn.execute(text(
            "INSERT INTO briefing_builds (build_id, owner_id, slot_key, purpose, "
            "generation, input_manifest, input_digest, pipeline_version, status, "
            "created_at, updated_at) VALUES "
            "('build-1', 'owner-1', 'slot-1', 'scheduled', 4, :manifest, "
            "'digest-1', 'v1', 'complete', '2026-09-14 09:00', '2026-09-14 09:01')"
        ), {"manifest": '{"a":1}'})
        conn.execute(text(
            "INSERT INTO briefing_checkpoints (build_id, stage_key, input_digest, "
            "schema_version, payload, checksum, completed_at) VALUES "
            "('build-1', 'gather', 'digest-1', 2, :payload, "
            "'checksum-1', '2026-09-14 09:00')"
        ), {"payload": '{"items": [1]}'})
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '0050'"))

    command.upgrade(_alembic_config(url), "head")
    with engine.connect() as conn:
        before_builds = conn.execute(text(
            "SELECT * FROM briefing_builds ORDER BY build_id"
        )).all()
        before_checkpoints = conn.execute(text(
            "SELECT * FROM briefing_checkpoints ORDER BY build_id, stage_key"
        )).all()
        build = conn.execute(text(
            "SELECT build_id, owner_id, slot_key, purpose, generation, "
            "input_manifest, input_digest, pipeline_version, status "
            "FROM briefing_builds"
        )).one()
        checkpoint = conn.execute(text(
            "SELECT build_id, stage_key, input_digest, schema_version, payload, "
            "checksum FROM briefing_checkpoints"
        )).one()
        assert tuple(build) == (
            "build-1", "owner-1", "slot-1", "scheduled", 4, '{"a":1}',
            "digest-1", "v1", "complete"
        )
        assert tuple(checkpoint) == (
            "build-1", "gather", "digest-1", 2, '{"items": [1]}', "checksum-1"
        )
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '0050'"))
    # Re-stamp only the version row in this disposable schema to exercise the
    # reconciliation revision itself a second time, not Alembic's no-op path.
    command.upgrade(_alembic_config(url), "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT * FROM briefing_builds ORDER BY build_id")).all() == before_builds
        assert conn.execute(text("SELECT * FROM briefing_checkpoints ORDER BY build_id, stage_key")).all() == before_checkpoints
    engine.dispose()


def test_conflicting_identity_rolls_back_reconciliation_without_deleting_rows(
    migration_schema,
):
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    _upgrade(url, "0045")
    engine = _connect(url)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX idx_pending_events_dedup"))
        conn.execute(text(
            "ALTER TABLE pending_events ADD COLUMN school_calendar_key TEXT"
        ))
        conn.execute(text(
            "ALTER TABLE pending_events ADD COLUMN school_calendar_audience TEXT"
        ))
        conn.execute(text(
            "INSERT INTO users (id, email, google_id) "
            "VALUES ('u', 'u@example.com', 'google-u')"
        ))
        conn.execute(text(
            "INSERT INTO pending_events (event_id, user_id, title, start_time, child_name) "
            "VALUES ('one', 'u', 'Same title', '2099-01-01 09:00', 'Jack'), "
            "('two', 'u', 'Same title', '2099-01-01 09:00', 'Jack')"
        ))
        conn.execute(text(
            """CREATE INDEX idx_pending_events_dedup ON pending_events
            (user_id, substr(coalesce(start_time, ''), 1, 10),
             lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' ')))"""
        ))
        legacy_indexdef = conn.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() "
            "AND indexname = 'idx_pending_events_dedup'"
        )).scalar()
        conn.execute(text("UPDATE alembic_version SET version_num = '0050'"))

    with pytest.raises(IntegrityError):
        command.upgrade(_alembic_config(url), "head")

    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT count(*) FROM pending_events WHERE event_id IN ('one', 'two')"
        )).scalar() == 2
        assert conn.execute(text(
            "SELECT version_num FROM alembic_version"
        )).scalar() == "0050"
        assert conn.execute(text(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() "
            "AND indexname = 'idx_pending_events_dedup'"
        )).scalar() == legacy_indexdef
        assert conn.execute(text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = current_schema() "
            "AND table_name = 'briefing_builds'"
        )).scalar() is None
    engine.dispose()
