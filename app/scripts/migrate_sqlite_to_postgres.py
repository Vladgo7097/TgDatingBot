"""Одноразовый перенос SQLite в пустую PostgreSQL с проверкой до записи."""

import os
import sys
from pathlib import Path

from sqlalchemy import Integer, MetaData, create_engine, func, inspect, select, text
from sqlalchemy.engine import URL

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
os.environ.setdefault("BASE_PATH", str(APP_DIR) + os.sep)


def migration_plan(source_connection, metadata):
    """Reflect the historical schema; never SELECT new model columns from SQLite."""
    source = MetaData()
    source.reflect(bind=source_connection)
    plan = []
    for target in metadata.sorted_tables:
        if target.name not in source.tables:
            continue
        old_table = source.tables[target.name]
        shared = [column.name for column in target.columns if column.name in old_table.c]
        for column in target.columns:
            generated_id = (
                column.primary_key and isinstance(column.type, Integer)
                and column.autoincrement is not False
            )
            if (
                column.name not in shared and not column.nullable
                and column.default is None and column.server_default is None
                and not generated_id
            ):
                raise ValueError(f"{target.name}: missing required column {column.name}")
        rows = [
            {name: row[name] for name in shared}
            for row in source_connection.execute(select(old_table)).mappings()
        ]
        for row in rows:
            for name, value in row.items():
                if value is None and not target.c[name].nullable:
                    raise ValueError(f"{target.name}.{name}: unexpected NULL")
        plan.append((target, rows))

    # Check all referenced source keys before creating tables or inserting rows.
    rows_by_table = {table.name: rows for table, rows in plan}
    for table, rows in plan:
        for constraint in table.foreign_key_constraints:
            elements = list(constraint.elements)
            parent = elements[0].column.table
            parent_keys = {
                tuple(row.get(fk.column.name) for fk in elements)
                for row in rows_by_table.get(parent.name, [])
            }
            for row in rows:
                key = tuple(row.get(fk.parent.name) for fk in elements)
                if all(value is not None for value in key) and key not in parent_keys:
                    raise ValueError(f"{table.name}: missing referenced row in {parent.name}")
    return plan


def migrate(source_engine, destination_engine, metadata) -> None:
    if destination_engine.dialect.name != "postgresql":
        raise ValueError("Destination must be PostgreSQL")
    with source_engine.connect() as source:
        plan = migration_plan(source, metadata)
    with destination_engine.begin() as destination:
        existing_tables = set(inspect(destination).get_table_names())
        for table, _ in plan:
            if table.name in existing_tables:
                count = destination.execute(select(func.count()).select_from(table)).scalar_one()
                if count:
                    raise ValueError(f"{table.name}: destination must be empty")
        metadata.create_all(destination)
        for table, rows in plan:
            if rows:
                destination.execute(table.insert(), rows)
            # Explicit primary keys from SQLite must not collide with the next INSERT.
            for column in table.primary_key.columns:
                if isinstance(column.type, Integer) and column.autoincrement is not False:
                    quoted = destination.dialect.identifier_preparer.format_table(table)
                    field = destination.dialect.identifier_preparer.quote(column.name)
                    destination.execute(
                        text(
                            f"SELECT setval(pg_get_serial_sequence(:table, :column), "
                            f"COALESCE(MAX({field}), 1), COUNT(*) > 0) FROM {quoted}"
                        ),
                        {"table": quoted, "column": column.name},
                    )
            print(f"{table.name}: перенесено {len(rows)}")


def main() -> None:
    from config import DATABASE_URL, DB_PATH
    from store.models import BaseTable

    source_path = Path(DB_PATH).resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    source = create_engine(URL.create(
        "sqlite", database=f"file:{source_path.as_posix()}",
        query={"mode": "ro", "uri": "true"},
    ))
    destination = create_engine(DATABASE_URL)
    try:
        migrate(source, destination, BaseTable.metadata)
    finally:
        source.dispose()
        destination.dispose()


if __name__ == "__main__":
    main()
