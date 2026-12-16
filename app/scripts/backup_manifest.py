"""Compose paths and snapshot manifests shared by backup and restore checks."""

import gzip
import hashlib
import json
import re
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
COMPOSE = [
    "docker", "compose", "--project-directory", str(PROJECT_DIR),
    "-f", str(PROJECT_DIR / "docker-compose.yml"), "exec", "-T", "postgres",
]
IDENTIFIER = r'(?:"(?:[^"]|"")*"|[a-z_][a-z_0-9$]*)'
RELATION = rf'(?P<schema>{IDENTIFIER})\.(?P<table>{IDENTIFIER})'
CREATE = re.compile(rf'^CREATE TABLE {RELATION} \(')
COPY = re.compile(rf'^COPY {RELATION} \((?P<columns>.*)\) FROM stdin;\s*$')


def identifier(value: str) -> str:
    return value[1:-1].replace('""', '"') if value.startswith('"') else value


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def manifest_path(backup: Path) -> Path:
    return backup.with_name(backup.name + ".manifest.json")


def snapshot_manifest(backup: Path) -> dict:
    """Count COPY records in this dump, including empty tables, without live SQL.

    pg_dump's text COPY escapes embedded newlines, so each physical line is one
    row. The SHA covers *all* schema and data bytes. Restore additionally checks
    the restored relation/column inventory and executes every SQL statement with
    ON_ERROR_STOP; counts alone are never treated as proof of schema recovery.
    """
    digest = hashlib.sha256()
    tables = {}
    active = None
    complete = False
    with gzip.open(backup, "rb") as source:
        for raw in source:
            digest.update(raw)
            if active is not None:
                if raw.rstrip(b"\r\n") == b"\\.":
                    active = None
                else:
                    active["rows"] += 1
                continue
            line = raw.decode("utf-8")
            if line.startswith("-- PostgreSQL database dump complete"):
                complete = True
            match = CREATE.match(line)
            if match:
                key = (identifier(match["schema"]), identifier(match["table"]))
                tables[key] = {"schema": key[0], "table": key[1], "columns": [], "rows": 0}
            match = COPY.match(line)
            if match:
                key = (identifier(match["schema"]), identifier(match["table"]))
                if key not in tables:
                    raise ValueError(f"COPY without CREATE TABLE: {key}")
                active = tables[key]
                active["columns"] = [
                    identifier(value) for value in re.findall(IDENTIFIER, match["columns"])
                ]
    if active is not None or not complete or not tables:
        raise ValueError("Incomplete or unsupported PostgreSQL dump")
    return {"version": 1, "sql_sha256": digest.hexdigest(), "tables": [tables[key] for key in sorted(tables)]}


def load_verified_manifest(backup: Path) -> dict:
    expected = json.loads(manifest_path(backup).read_text(encoding="utf-8"))
    if expected != snapshot_manifest(backup):
        raise ValueError("Backup does not match its snapshot manifest")
    return expected


def psql_command(database: str, *arguments: str) -> list[str]:
    return COMPOSE + ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-U", "tgdating", "-d", database, *arguments]
