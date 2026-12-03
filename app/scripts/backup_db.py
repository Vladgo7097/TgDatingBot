"""Резервная копия PostgreSQL в каталог backups/.

Запуск: python app/scripts/backup_db.py
Оставляет копии за последние 7 дней.
"""

import gzip
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

BACKUP_DIR = Path(__file__).resolve().parents[2] / "backups"
KEEP_DAYS = 7


def main() -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = BACKUP_DIR / f"tgdating_{stamp}.sql.gz"

    command = [
        "docker", "compose", "exec", "-T", "postgres",
        "pg_dump", "-U", "tgdating", "-d", "tgdating",
    ]
    # Потоковая запись: дамп не грузится целиком в память
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as process:
        with gzip.open(target, "wb") as output:
            for chunk in iter(lambda: process.stdout.read(1024 * 1024), b""):
                output.write(chunk)
        _, stderr = process.communicate()
        if process.returncode != 0:
            target.unlink(missing_ok=True)
            raise RuntimeError(
                f"pg_dump завершился с кодом {process.returncode}: "
                f"{stderr.decode('utf-8', 'replace')[:1000]}"
            )
    print(f"backup saved: {target}")

    cutoff = datetime.now() - timedelta(days=KEEP_DAYS)
    for old in BACKUP_DIR.glob("tgdating_*.sql.gz"):
        created = datetime.fromtimestamp(old.stat().st_mtime)
        if created < cutoff:
            old.unlink()
            print(f"old backup removed: {old}")


if __name__ == "__main__":
    main()
