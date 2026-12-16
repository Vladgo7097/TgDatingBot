"""Восстановление во временную БД; сверка с manifest самого backup, без live source."""

import argparse
import gzip
import json
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

try:
    from .backup_manifest import COMPOSE, PROJECT_DIR, load_verified_manifest, psql_command, quote_identifier
except ImportError:  # python app/scripts/restore_test.py
    from backup_manifest import COMPOSE, PROJECT_DIR, load_verified_manifest, psql_command, quote_identifier


def _compose_psql(sql: str, database: str) -> str:
    result = subprocess.run(
        psql_command(database, "-Atc", sql), cwd=PROJECT_DIR, check=True, capture_output=True,
    )
    return result.stdout.decode("utf-8").strip()


def restore_dump(backup: Path, database: str) -> None:
    with gzip.open(backup, "rb") as source, tempfile.TemporaryFile() as errors:
        with subprocess.Popen(
            psql_command(database, "-q"), cwd=PROJECT_DIR,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors,
        ) as process:
            try:
                shutil.copyfileobj(source, process.stdin, length=1024 * 1024)
                process.stdin.close()
            except BrokenPipeError:
                pass  # Report the actual SQL error below.
            except BaseException:
                process.kill()
                process.wait()
                raise
            code = process.wait()
            if code:
                errors.seek(0)
                raise RuntimeError(f"Restore failed ({code}): {errors.read(1000).decode('utf-8', 'replace')}")


def verify_snapshot(manifest: dict, database: str) -> None:
    inventory_sql = """
        SELECT COALESCE(json_agg(t ORDER BY t.schema, t.table), '[]'::json)
        FROM (
            SELECT c.table_schema AS schema, c.table_name AS table,
                   json_agg(c.column_name ORDER BY c.ordinal_position) AS columns
            FROM information_schema.columns c
            JOIN information_schema.tables t USING (table_schema, table_name)
            WHERE t.table_type = 'BASE TABLE'
              AND c.table_schema NOT IN ('pg_catalog', 'information_schema')
            GROUP BY c.table_schema, c.table_name
        ) t
    """
    inventory = json.loads(_compose_psql(inventory_sql, database))
    expected = [{key: row[key] for key in ("schema", "table", "columns")} for row in manifest["tables"]]
    if sorted(inventory, key=lambda row: (row["schema"], row["table"])) != expected:
        raise RuntimeError("Restored schema inventory does not match snapshot manifest")
    for table in manifest["tables"]:
        relation = f'{quote_identifier(table["schema"])}.{quote_identifier(table["table"])}'
        count = int(_compose_psql(f"SELECT COUNT(*) FROM {relation}", database))
        if count != table["rows"]:
            raise RuntimeError(f"Row count does not match snapshot manifest: {relation}")


def check_backup(backup: Path) -> None:
    manifest = load_verified_manifest(backup)  # Validate before any database operation.
    database = "tgdating_restore_test_" + uuid.uuid4().hex
    subprocess.run(COMPOSE + ["createdb", "-U", "tgdating", database], cwd=PROJECT_DIR, check=True)
    try:
        restore_dump(backup, database)
        verify_snapshot(manifest, database)
        print("restore test: OK")
    finally:
        subprocess.run(
            COMPOSE + ["dropdb", "--if-exists", "-U", "tgdating", database],
            cwd=PROJECT_DIR, check=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path, help="путь к .sql.gz с .manifest.json рядом")
    check_backup(parser.parse_args().backup.resolve())


if __name__ == "__main__":
    main()
