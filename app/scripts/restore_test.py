"""Проверка пригодности бэкапа: восстановление во временную БД и сверка числа строк.

Запуск: python app/scripts/restore_test.py backups/tgdating_....sql.gz
Скрипт НЕ трогает рабочую базу. Требует запущенный docker compose postgres.
"""

import argparse
import gzip
import subprocess

CHECK_TABLES = ["Users", "Media", "Swipes", "Matches", "Views", "Payments"]
TEST_DB = "tgdating_restore_test"


def _compose_psql(sql: str, database: str) -> str:
    result = subprocess.run(
        [
            "docker", "compose", "exec", "-T", "postgres",
            "psql", "-U", "tgdating", "-d", database, "-Atc", sql,
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout.decode("utf-8").strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("backup", help="путь к .sql.gz")
    args = parser.parse_args()

    subprocess.run(
        [
            "docker", "compose", "exec", "-T", "postgres",
            "dropdb", "--if-exists", "-U", "tgdating", TEST_DB,
        ],
        check=True,
    )
    subprocess.run(
        [
            "docker", "compose", "exec", "-T", "postgres",
            "createdb", "-U", "tgdating", TEST_DB,
        ],
        check=True,
    )

    try:
        with gzip.open(args.backup, "rb") as backup:
            restore = subprocess.Popen(
                [
                    "docker", "compose", "exec", "-T", "postgres",
                    "psql", "-U", "tgdating", "-d", TEST_DB, "-q",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            restore.communicate(backup.read())
            if restore.returncode != 0:
                raise RuntimeError("Восстановление завершилось с ошибкой")

        for table in CHECK_TABLES:
            source = _compose_psql(f'SELECT COUNT(*) FROM "{table}"', "tgdating")
            restored = _compose_psql(f'SELECT COUNT(*) FROM "{table}"', TEST_DB)
            print(f"{table}: source={source} restored={restored}")
            if source != restored:
                raise RuntimeError(f"Несовпадение строк в таблице {table}")
        print("restore test: OK")
    finally:
        subprocess.run(
            [
                "docker", "compose", "exec", "-T", "postgres",
                "dropdb", "--if-exists", "-U", "tgdating", TEST_DB,
            ],
            check=False,
        )


if __name__ == "__main__":
    main()
