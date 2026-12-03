#!/usr/bin/env python3
"""Проверка AUDIT_TREE.json: помеченные 'fixed' места обязаны существовать в коде.

Использование:
    python scripts/check_audit_tree.py
    python scripts/check_audit_tree.py --id telegram.admin.support.ban_skip_overlap
    python scripts/check_audit_tree.py --json
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TREE = ROOT / "AUDIT_TREE.json"
ALLOWED_STATUS = {"fixed", "open", "needs_recheck"}


def norm(text: str) -> str:
    """Схлопываем пробелы/переносы: отступы и переносы строк не должны ломать проверку."""
    return re.sub(r"\s+", " ", text).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", help="проверить только один узел по id")
    parser.add_argument("--json", action="store_true", help="вывод в JSON")
    args = parser.parse_args()

    try:
        tree = json.loads(TREE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Не удалось прочитать {TREE}: {exc}", file=sys.stderr)
        return 2

    nodes = tree.get("nodes", [])
    if args.id:
        nodes = [n for n in nodes if n.get("id") == args.id]
        if not nodes:
            print(f"Узел {args.id!r} не найден", file=sys.stderr)
            return 2

    problems: list[dict] = []
    seen: set[str] = set()
    checked_fixed = 0

    for node in nodes:
        node_id = node.get("id", "<без id>")
        if node_id in seen:
            problems.append({"id": node_id, "reason": "дублирующийся id"})
        seen.add(node_id)

        status = node.get("status")
        if status not in ALLOWED_STATUS:
            problems.append({"id": node_id, "reason": f"неизвестный status: {status}"})
            continue

        rel_path = node.get("path", "")
        path = ROOT / rel_path
        if not path.is_file():
            problems.append({"id": node_id, "reason": f"файл не найден: {rel_path}"})
            continue

        fingerprint = norm(node.get("fingerprint", ""))
        if not fingerprint:
            problems.append({"id": node_id, "reason": "пустой fingerprint"})
            continue

        code = norm(path.read_text(encoding="utf-8", errors="replace"))
        if fingerprint not in code:
            problems.append(
                {
                    "id": node_id,
                    "reason": "fingerprint не найден — код изменился, место нужно перепроверить",
                    "path": rel_path,
                    "symbol": node.get("symbol"),
                }
            )

        for test in node.get("tests", []):
            if not (ROOT / test).is_file():
                problems.append({"id": node_id, "reason": f"тест не найден: {test}"})

        if status == "fixed":
            checked_fixed += 1

    if args.json:
        print(
            json.dumps(
                {"checked_fixed": checked_fixed, "problems": problems},
                ensure_ascii=False,
                indent=2,
            )
        )
    elif problems:
        print(f"Проблем: {len(problems)}")
        for item in problems:
            where = (
                f" ({item.get('path')}:{item.get('symbol')})"
                if item.get("path")
                else ""
            )
            print(f"  - {item['id']}: {item['reason']}{where}")
    else:
        print(f"OK: {checked_fixed} помеченных мест подтверждены реальным кодом.")

    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
