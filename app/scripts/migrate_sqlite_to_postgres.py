"""Одноразовый перенос данных из старой SQLite-базы в PostgreSQL."""

from sqlalchemy import create_engine, inspect, text

from config import DATABASE_URL, DB_PATH
from store.models import BaseTable

TABLES = [
    "Users",
    "Admins",
    "Cities",
    "Media",
    "Complaints",
    "Swipes",
    "Views",
    "Payments",
    "Matches",
    "Blocks",
    "FsmStates",
    "Metrics",
    "Consents",
    "Outbox",
]


def main() -> None:
    src = create_engine(f"sqlite:///{DB_PATH}")
    dst = create_engine(DATABASE_URL)

    BaseTable.metadata.create_all(dst)
    source_tables = set(inspect(src).get_table_names())

    for name in TABLES:
        if name not in source_tables:
            print(f"{name}: нет в исходной SQLite, пропущено")
            continue
        table = BaseTable.metadata.tables[name]
        with src.connect() as sconn, dst.begin() as dconn:
            rows = [dict(row) for row in sconn.execute(table.select()).mappings()]
            existing = dconn.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar()
            if existing:
                print(f"{name}: пропущено, уже {existing} записей")
                continue
            if rows:
                dconn.execute(table.insert(), rows)
            print(f"{name}: перенесено {len(rows)}")


if __name__ == "__main__":
    main()
