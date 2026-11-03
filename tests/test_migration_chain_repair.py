"""Regression tests for the repaired 0046 migration chain.

The PostgreSQL cases run only when the caller supplies the URL for a fresh,
disposable local test database in ``DAILYNEST_MIGRATION_TEST_URL``.  They never
read the application's DATABASE_URL or the shared PG_TEST_URL.
"""

import os
import re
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


# The newest revision.  Bump this when a migration is added; the chain test
# below then proves it hangs off the repaired 0051 in a straight line.
HEAD = "0071"


def test_repaired_revision_graph_has_one_head_and_preserves_stamps():
    script = ScriptDirectory.from_config(_alembic_config())

    assert script.get_heads() == [HEAD]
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
    # AI-cost plan: attachment transcripts (PR #421) and claude_calls
    # telemetry (PR #427) originally both claimed 0051 too.  Agreed chain:
    # 0051 repair -> 0052 attachment_transcripts -> 0053 claude_calls.
    assert script.get_revision("0052").down_revision == "0051"
    assert script.get_revision("0053").down_revision == "0052"
    # Zip code on the family (weather line) landed after the Sept 20
    # rehearsal write-up, which still talked about 0054 as head.
    assert script.get_revision("0054").down_revision == "0053"
    assert script.get_revision("0055").down_revision == "0054"
    # Was that ZIP typed or guessed (WEATHER_CITY_DISPLAY, 2026-09-27).
    assert script.get_revision("0056").down_revision == "0055"
    # app_state: run-now tokens and day claims off the disk
    # (docs/postgres/DISK_FILES_INVENTORY.md step 2).
    assert script.get_revision("0057").down_revision == "0056"
    # Business Report tables + qa_findings worklist columns that SQLite only
    # ever created at runtime (schema parity ahead of the cutover).
    assert script.get_revision("0058").down_revision == "0057"
    # children.grade INTEGER -> TEXT (mixed "1st" / 3 values in production).
    assert script.get_revision("0059").down_revision == "0058"
    assert script.get_revision("0060").down_revision == "0059"
    assert script.get_revision("0061").down_revision == "0060"
    # Unsubscribe scopes (partner own-copy stop, address suppressions).
    assert script.get_revision("0062").down_revision == "0061"
    assert script.get_revision("0063").down_revision == "0062"
    # One permanent ID per letter item (ITEM_IDENTITY_ENABLED).
    assert script.get_revision("0064").down_revision == "0063"

    # Each stored school calendar belongs to one account.
    assert script.get_revision("0065").down_revision == "0064"
    assert script.get_revision("0066").down_revision == "0065"
    # Copied screenshot days and shared date lists come off other accounts.
    assert script.get_revision("0067").down_revision == "0066"
    # Each stored day records whether this account fetched it.
    assert script.get_revision("0068").down_revision == "0067"
    # A blank older day stays blank. A calendar address does not fill it.
    assert script.get_revision("0069").down_revision == "0068"
    # Renewal outreach follows the already-shipped calendar ownership revisions.
    assert script.get_revision("0070").down_revision == "0069"
    assert script.get_revision("0071").down_revision == "0070"



def test_rehearsal_reset_paste_expects_the_real_head():
    """The one-paste practice-database reset used to tell the operator the
    rebuild was right only if the version was 0054. Head moved. The paste
    must read the same head Alembic does, and it must do that before it
    empties anything."""
    runbook = open(
        os.path.join(ROOT, "docs", "postgres", "REHEARSAL_RUNBOOK.md"),
        encoding="utf-8",
    ).read()
    paste = runbook.split("python3 - <<'PY'", 1)[1].split("\nPY\n", 1)[0]
    assert "both should look right: version 0054" not in paste
    assert "0054" not in paste
    assert paste.index("if not expected:") < paste.index("DROP SCHEMA")
    start = paste.index("def repo_head():")
    end = paste.index("\nexpected = repo_head()")
    ns = {"os": os, "re": re}
    exec(paste[start:end], ns)
    script = ScriptDirectory.from_config(_alembic_config())
    old = os.getcwd()
    try:
        os.chdir(ROOT)
        assert ns["repo_head"]() == script.get_heads()[0]
    finally:
        os.chdir(old)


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
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == HEAD
    _assert_final_schema(engine)
    _upgrade(url)
    engine.dispose()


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
    command.upgrade(_alembic_config(url), "head")
    _assert_final_schema(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM briefing_builds")).scalar() == 0
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == HEAD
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

    command.upgrade(_alembic_config(url), "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == HEAD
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
    command.upgrade(_alembic_config(url), "head")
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
    command.upgrade(_alembic_config(url), "head")
    with engine.connect() as conn:
        after_events = conn.execute(text(
            "SELECT * FROM pending_events ORDER BY event_id"
        )).all()
        assert len(after_events) == 6
        assert after_events == before_events
        assert conn.execute(text("SELECT count(*) FROM briefing_builds")).scalar() == 0
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == HEAD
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


def _cost_plan_schema(conn):
    from sqlalchemy import text

    tables = {
        row[0]
        for row in conn.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = current_schema()"
            )
        )
    }
    columns = {
        row[0]
        for row in conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() "
                "AND table_name = 'claude_calls'"
            )
        )
    }
    return tables, columns


_COST_PLAN_COLUMNS = {
    "provider", "requested_model", "outcome", "duration_ms",
    "cache_read_tokens", "cache_write_tokens", "reasoning_tokens",
    "billed_usd", "job_id", "attempt", "source_kind", "error_class",
}


def test_fresh_upgrade_adds_cost_plan_tables_and_columns(migration_schema):
    """0052 (attachment_transcripts) and 0053 (claude_calls telemetry)
    land on a fresh database and are repeat-safe."""
    url, _ = migration_schema
    _upgrade(url)
    engine = _connect(url)
    with engine.connect() as conn:
        tables, columns = _cost_plan_schema(conn)
    assert "attachment_transcripts" in tables
    assert _COST_PLAN_COLUMNS <= columns
    _upgrade(url)
    engine.dispose()


def test_stamped_0050_upgrade_reaches_cost_plan_head_without_data_loss(
    migration_schema,
):
    """A database already stamped 0050 (the newest revision on main before
    this stack) walks 0051 -> 0052 -> 0053 and keeps its claude_calls rows."""
    url, _ = migration_schema
    from alembic import command
    from sqlalchemy import text

    _upgrade(url, "0050")
    engine = _connect(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO claude_calls (caller, model, input_tokens, "
                "output_tokens) VALUES ('oneshot_writer', 'grok-4.6', 10, 5)"
            )
        )
        tables, columns = _cost_plan_schema(conn)
        assert "attachment_transcripts" not in tables
        assert not (_COST_PLAN_COLUMNS & columns)
    command.upgrade(_alembic_config(url), "head")
    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar() == HEAD
        tables, columns = _cost_plan_schema(conn)
        assert "attachment_transcripts" in tables
        assert _COST_PLAN_COLUMNS <= columns
        row = conn.execute(
            text(
                "SELECT caller, model, input_tokens, provider, billed_usd "
                "FROM claude_calls"
            )
        ).one()
        assert row[:3] == ("oneshot_writer", "grok-4.6", 10)
        assert row[3] is None and row[4] is None
    engine.dispose()
