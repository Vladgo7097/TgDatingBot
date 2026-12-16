"""Резервная копия PostgreSQL и manifest одного snapshot в backups/."""

import gzip
import json
import subprocess
import tempfile
from datetime import datetime, timedelta

try:
    from .backup_manifest import COMPOSE, PROJECT_DIR, manifest_path, snapshot_manifest
except ImportError:  # python app/scripts/backup_db.py
    from backup_manifest import COMPOSE, PROJECT_DIR, manifest_path, snapshot_manifest

BACKUP_DIR = PROJECT_DIR / "backups"
KEEP_DAYS = 7


def create_backup(target) -> None:
    partial = target.with_name(target.name + ".partial")
    manifest = manifest_path(target)
    manifest_partial = manifest.with_name(manifest.name + ".partial")
    command = COMPOSE + ["pg_dump", "-U", "tgdating", "-d", "tgdating", "--encoding=UTF8"]
    try:
        # stderr must not fill a pipe while stdout is being streamed.
        with tempfile.TemporaryFile() as errors:
            with subprocess.Popen(command, cwd=PROJECT_DIR, stdout=subprocess.PIPE, stderr=errors) as process:
                try:
                    with gzip.open(partial, "wb") as output:
                        for chunk in iter(lambda: process.stdout.read(1024 * 1024), b""):
                            output.write(chunk)
                except BaseException:
                    process.kill()
                    process.wait()
                    raise
                code = process.wait()
                if code:
                    errors.seek(0)
                    raise RuntimeError(f"pg_dump failed ({code}): {errors.read(1000).decode('utf-8', 'replace')}")
        snapshot = snapshot_manifest(partial)
        manifest_partial.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        partial.replace(target)
        manifest_partial.replace(manifest)
    finally:
        partial.unlink(missing_ok=True)
        manifest_partial.unlink(missing_ok=True)


def main() -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    target = BACKUP_DIR / f"tgdating_{stamp}.sql.gz"
    create_backup(target)
    print(f"backup saved: {target} (manifest: {manifest_path(target)})")

    cutoff = datetime.now() - timedelta(days=KEEP_DAYS)
    for old in BACKUP_DIR.glob("tgdating_*.sql.gz"):
        if datetime.fromtimestamp(old.stat().st_mtime) < cutoff:
            old.unlink()
            manifest_path(old).unlink(missing_ok=True)
            print(f"old backup removed: {old}")


if __name__ == "__main__":
    main()
