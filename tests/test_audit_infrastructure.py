"""Infrastructure regressions: all external commands/connections are mocked."""

import gzip
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table

from scripts import backup_db, backup_manifest, migrate_sqlite_to_postgres as migration
from scripts import restore_test, seed_test_data

ROOT = Path(__file__).resolve().parents[1]
DUMP = b'''-- PostgreSQL database dump
CREATE TABLE public."Cities" (
    id integer NOT NULL
);
CREATE TABLE public."Users" (
    id integer NOT NULL,
    name text
);
COPY public."Cities" (id) FROM stdin;
\\.
COPY public."Users" (id, name) FROM stdin;
1\tAlice\\nBob
2\t\\N
\\.
-- PostgreSQL database dump complete
'''


def write_backup(tmp_path, data=DUMP):
    backup = tmp_path / "snapshot.sql.gz"
    with gzip.open(backup, "wb") as output:
        output.write(data)
    manifest = backup_manifest.snapshot_manifest(backup)
    backup_manifest.manifest_path(backup).write_text(json.dumps(manifest), encoding="utf-8")
    return backup, manifest


def test_manifest_uses_dump_rows_including_empty_tables_and_escaped_newlines(tmp_path):
    backup, manifest = write_backup(tmp_path)
    assert [(row["table"], row["rows"]) for row in manifest["tables"]] == [("Cities", 0), ("Users", 2)]
    assert manifest["tables"][1]["columns"] == ["id", "name"]
    assert backup_manifest.load_verified_manifest(backup) == manifest


def test_manifest_rejects_truncated_dump(tmp_path):
    backup = tmp_path / "truncated.sql.gz"
    with gzip.open(backup, "wb") as output:
        output.write(DUMP[:DUMP.index(b"2\t")])
    with pytest.raises(ValueError, match="Incomplete"):
        backup_manifest.snapshot_manifest(backup)


def test_restore_rejects_changed_backup_before_database_commands(tmp_path, monkeypatch):
    backup, _ = write_backup(tmp_path)
    with gzip.open(backup, "wb") as output:
        output.write(DUMP.replace(b"Alice", b"Other"))
    run = MagicMock()
    monkeypatch.setattr(restore_test.subprocess, "run", run)
    with pytest.raises(ValueError, match="manifest"):
        restore_test.check_backup(backup)
    run.assert_not_called()


def mock_process(stdout=b"", code=0):
    process = MagicMock()
    process.__enter__.return_value = process
    process.stdout = io.BytesIO(stdout)
    process.wait.return_value = code
    return process


def test_backup_anchors_compose_and_writes_snapshot_manifest(tmp_path, monkeypatch):
    target = tmp_path / "backup.sql.gz"
    process = mock_process(DUMP)
    popen = MagicMock(return_value=process)
    monkeypatch.setattr(backup_db.subprocess, "Popen", popen)
    backup_db.create_backup(target)
    command = popen.call_args.args[0]
    assert command[:2] == ["docker", "compose"]
    assert command[command.index("--project-directory") + 1] == str(ROOT)
    assert command[command.index("-f") + 1] == str(ROOT / "docker-compose.yml")
    assert popen.call_args.kwargs["cwd"] == ROOT
    assert backup_manifest.load_verified_manifest(target)["tables"][1]["rows"] == 2


def test_failed_dump_never_publishes_partial_backup(tmp_path, monkeypatch):
    target = tmp_path / "backup.sql.gz"
    monkeypatch.setattr(backup_db.subprocess, "Popen", MagicMock(return_value=mock_process(DUMP, code=1)))
    with pytest.raises(RuntimeError, match="pg_dump failed"):
        backup_db.create_backup(target)
    assert list(tmp_path.iterdir()) == []


def test_dump_read_error_terminates_child_and_cleans_partial_file(tmp_path, monkeypatch):
    target = tmp_path / "backup.sql.gz"
    process = mock_process()
    process.stdout = MagicMock()
    process.stdout.read.side_effect = OSError("disk or pipe failure")
    monkeypatch.setattr(backup_db.subprocess, "Popen", MagicMock(return_value=process))
    with pytest.raises(OSError, match="disk or pipe"):
        backup_db.create_backup(target)
    process.kill.assert_called_once()
    process.wait.assert_called_once()
    assert list(tmp_path.iterdir()) == []


def test_restore_psql_is_strict_and_cwd_is_project(monkeypatch):
    run = MagicMock(return_value=SimpleNamespace(stdout=b"2\n"))
    monkeypatch.setattr(restore_test.subprocess, "run", run)
    assert restore_test._compose_psql("SELECT 2", "tgdating_restore_test_mock") == "2"
    command = run.call_args.args[0]
    assert "-X" in command
    assert command[command.index("-v") + 1] == "ON_ERROR_STOP=1"
    assert run.call_args.kwargs["cwd"] == ROOT
    assert run.call_args.kwargs["check"] is True


def test_restore_sql_error_is_fatal(tmp_path, monkeypatch):
    backup, _ = write_backup(tmp_path)
    process = mock_process(code=3)
    process.stdin = io.BytesIO()
    popen = MagicMock(return_value=process)
    monkeypatch.setattr(restore_test.subprocess, "Popen", popen)
    with pytest.raises(RuntimeError, match="Restore failed"):
        restore_test.restore_dump(backup, "tgdating_restore_test_mock")
    assert "ON_ERROR_STOP=1" in popen.call_args.args[0]
    assert popen.call_args.kwargs["cwd"] == ROOT


def test_restore_verifies_only_temporary_database_and_snapshot_counts(tmp_path, monkeypatch):
    _, manifest = write_backup(tmp_path)
    inventory = [{key: row[key] for key in ("schema", "table", "columns")} for row in manifest["tables"]]
    query = MagicMock(side_effect=[json.dumps(inventory), "0", "2"])
    monkeypatch.setattr(restore_test, "_compose_psql", query)
    restore_test.verify_snapshot(manifest, "tgdating_restore_test_mock")
    assert {call.args[1] for call in query.call_args_list} == {"tgdating_restore_test_mock"}
    assert 'COUNT(*) FROM "public"."Users"' in query.call_args_list[-1].args[0]


def test_restore_rejects_schema_mismatch_before_row_counts(tmp_path, monkeypatch):
    _, manifest = write_backup(tmp_path)
    query = MagicMock(return_value="[]")
    monkeypatch.setattr(restore_test, "_compose_psql", query)
    with pytest.raises(RuntimeError, match="schema inventory"):
        restore_test.verify_snapshot(manifest, "tgdating_restore_test_mock")
    assert query.call_count == 1


def test_restore_rejects_snapshot_row_mismatch(tmp_path, monkeypatch):
    _, manifest = write_backup(tmp_path)
    inventory = [{key: row[key] for key in ("schema", "table", "columns")} for row in manifest["tables"]]
    monkeypatch.setattr(restore_test, "_compose_psql", MagicMock(side_effect=[json.dumps(inventory), "0", "1"]))
    with pytest.raises(RuntimeError, match="Row count"):
        restore_test.verify_snapshot(manifest, "tgdating_restore_test_mock")


def test_restore_failure_drops_only_its_new_unique_database(tmp_path, monkeypatch):
    backup, _ = write_backup(tmp_path)
    run = MagicMock()
    monkeypatch.setattr(restore_test.subprocess, "run", run)
    monkeypatch.setattr(restore_test, "restore_dump", MagicMock(side_effect=RuntimeError("SQL failure")))
    with pytest.raises(RuntimeError, match="SQL failure"):
        restore_test.check_backup(backup)
    commands = [call.args[0] for call in run.call_args_list]
    assert len(commands) == 2
    assert "createdb" in commands[0] and "dropdb" in commands[1]
    database = commands[0][-1]
    assert database.startswith("tgdating_restore_test_")
    assert commands[1][-1] == database


def source_connection(monkeypatch, old_metadata, rows):
    reflected = MagicMock(tables=old_metadata.tables)
    monkeypatch.setattr(migration, "MetaData", MagicMock(return_value=reflected))
    connection = MagicMock()
    connection.execute.side_effect = lambda statement: SimpleNamespace(
        mappings=lambda: rows[statement.get_final_froms()[0].name]
    )
    return connection, reflected


def test_migration_reflects_old_columns_and_orders_foreign_keys(monkeypatch):
    current = MetaData()
    # Deliberately declare child first, as in the original faulty script.
    Table("Users", current, Column("id", Integer, primary_key=True), Column("city_id", Integer, ForeignKey("Cities.id")), Column("version", Integer, nullable=False, default=1))
    Table("Cities", current, Column("id", Integer, primary_key=True))
    old = MetaData()
    Table("Users", old, Column("id", Integer, primary_key=True), Column("city_id", Integer))
    Table("Cities", old, Column("id", Integer, primary_key=True))
    connection, reflected = source_connection(monkeypatch, old, {"Cities": [{"id": 7}], "Users": [{"id": 1, "city_id": 7}]})
    plan = migration.migration_plan(connection, current)
    reflected.reflect.assert_called_once_with(bind=connection)
    assert [table.name for table, _ in plan] == ["Cities", "Users"]
    assert plan[1][1] == [{"id": 1, "city_id": 7}]
    assert "version" not in str(connection.execute.call_args_list[-1].args[0])


def test_migration_missing_required_column_fails_before_destination_transaction(monkeypatch):
    current = MetaData()
    Table("Users", current, Column("id", Integer, primary_key=True), Column("name", String, nullable=False))
    old = MetaData()
    Table("Users", old, Column("id", Integer, primary_key=True))
    connection, _ = source_connection(monkeypatch, old, {"Users": [{"id": 1}]})
    source = MagicMock()
    source.connect.return_value.__enter__.return_value = connection
    destination = MagicMock()
    destination.dialect.name = "postgresql"
    with pytest.raises(ValueError, match="missing required column name"):
        migration.migrate(source, destination, current)
    destination.begin.assert_not_called()


def test_migration_dangling_foreign_key_fails_in_preflight(monkeypatch):
    metadata = MetaData()
    Table("Cities", metadata, Column("id", Integer, primary_key=True))
    Table("Users", metadata, Column("id", Integer, primary_key=True), Column("city_id", Integer, ForeignKey("Cities.id")))
    connection, _ = source_connection(monkeypatch, metadata, {"Cities": [], "Users": [{"id": 1, "city_id": 7}]})
    with pytest.raises(ValueError, match="missing referenced row"):
        migration.migration_plan(connection, metadata)


@pytest.mark.parametrize("url,index", [
    ("postgresql://x:y@localhost/tgdating", "tgdating_test_seed"),
    ("postgresql://x:y@production.invalid/tgdating_test", "tgdating_test_seed"),
    ("postgresql://x:y@localhost/tgdating_test", "tgdating"),
    ("postgresql://x:y@localhost/tgdating_test", "tgdating_test"),
])
def test_seed_rejects_any_non_test_destination_before_store_import(url, index, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "config", SimpleNamespace(DATABASE_URL=url, ELASTIC_INDEX=index, DOWNLOADS_PATH="unused"))
    store = MagicMock()
    monkeypatch.setitem(sys.modules, "store", SimpleNamespace(Store=store))
    with pytest.raises(RuntimeError, match="Seed requires"):
        seed_test_data.seed()
    store.init_db.assert_not_called()


@pytest.fixture
def clean_seed_libpq_env(monkeypatch):
    for name in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"):
        monkeypatch.delenv(name, raising=False)


def assert_seed_rejected_before_store_import(monkeypatch, url):
    import builtins
    import sys

    monkeypatch.setitem(sys.modules, "config", SimpleNamespace(
        DATABASE_URL=url, ELASTIC_INDEX="tgdating_test_seed", DOWNLOADS_PATH="unused",
    ))
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "store" or name.startswith("store."):
            pytest.fail("Store must not be imported for an unsafe seed destination")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    with pytest.raises(RuntimeError) as error:
        seed_test_data.seed()
    assert str(error.value) == seed_test_data.TEST_TARGET_ERROR
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__ or error.value.__context__ is None


@pytest.mark.parametrize("query", [
    "host=production.invalid", "hostaddr=192.0.2.1", "service=production_secret",
    "options=-csearch_path%3Dproduction_secret", "sslmode=require", "host=", "",
])
def test_seed_rejects_all_url_query_before_store_import(query, monkeypatch, clean_seed_libpq_env):
    assert_seed_rejected_before_store_import(
        monkeypatch, "postgresql://x:secret@localhost/tgdating_test?" + query,
    )


@pytest.mark.parametrize("name", ["PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"])
@pytest.mark.parametrize("value", ["override_secret", ""])
def test_seed_rejects_libpq_override_before_store_import(name, value, monkeypatch, clean_seed_libpq_env):
    monkeypatch.setenv(name, value)
    assert_seed_rejected_before_store_import(monkeypatch, "postgresql://x:secret@localhost/tgdating_test")


@pytest.mark.parametrize("url", [
    None, "", "invalid_secret", "postgresql://x:secret@localhost:invalid/tgdating_test", 123,
])
def test_seed_invalid_url_returns_safe_runtime_error(url, monkeypatch, clean_seed_libpq_env):
    assert_seed_rejected_before_store_import(monkeypatch, url)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]", "postgres"])
def test_seed_accepts_only_dedicated_database_and_index(host, clean_seed_libpq_env):
    seed_test_data.require_test_targets(f"postgresql+psycopg://x:y@{host}/tgdating_test", "tgdating_test_seed")


def test_seed_publishes_adults_only_with_mock_store(tmp_path, monkeypatch, clean_seed_libpq_env):
    import sys

    (tmp_path / "test_image.png").write_bytes(b"test image")
    monkeypatch.setitem(sys.modules, "config", SimpleNamespace(
        DATABASE_URL="postgresql://x:y@127.0.0.1/tgdating_test",
        ELASTIC_INDEX="tgdating_test_seed", DOWNLOADS_PATH=str(tmp_path),
    ))
    store = MagicMock()
    store.media.list.return_value = []
    # Always exercise the create path, with a user returned after each create.
    store.user.get_by_user_id.side_effect = [item for user_id in range(100000001, 100000011) for item in (None, SimpleNamespace(user_id=user_id))]
    monkeypatch.setitem(sys.modules, "store", SimpleNamespace(Store=store))
    index = MagicMock()
    monkeypatch.setitem(sys.modules, "store.elastic.indexer", SimpleNamespace(index_profile=index))
    monkeypatch.setitem(sys.modules, "utilits.dt", SimpleNamespace(utc_now=lambda: None))
    monkeypatch.setattr(seed_test_data.shutil, "copyfile", MagicMock())
    seed_test_data.seed()
    store.init_db.assert_called_once()
    assert store.user.create.call_count == 10
    assert all(call.kwargs["age"] >= 18 for call in store.user.create.call_args_list)
    assert index.call_count == 10


def test_workflows_pin_tested_sha_and_delegate_deploy_to_main():
    deploy = (ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
    ops = (ROOT / ".github/workflows/server-ops.yml").read_text(encoding="utf-8")
    assert "group: tgdating-production" in deploy
    assert "ref: ${{ inputs.sha || github.sha }}" in deploy
    assert deploy.index("python -m pytest") < deploy.index("docker compose up -d --build")
    assert 'git switch --detach "$1"' in deploy
    assert 'test "$(git rev-parse HEAD)" = "$1"' in deploy
    assert 'http://127.0.0.1:9091/ready' in deploy and '/metrics' not in deploy
    assert "workflow_id: 'deploy.yml'" in ops and "ref: 'main'" in ops
    assert "inputs: { sha: commit.sha }" in ops
    assert "docker compose up" not in ops
    assert ops.count("actions: write") == 1
    for name in ("Status", "App logs", "Database stats"):
        assert f"name: {name}" in ops


def test_image_build_context_excludes_secrets_and_runtime_data():
    import fnmatch

    patterns = [line for line in (ROOT / "app/.dockerignore").read_text().splitlines() if line and not line.startswith("#")]
    for path in ("config.json", ".env", ".env.test", "deepseek-profile/", "assets/downloads/", "log/", "old.sqlite"):
        assert any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns), path
    assert not any(fnmatch.fnmatchcase("config.example.json", pattern) for pattern in patterns)
