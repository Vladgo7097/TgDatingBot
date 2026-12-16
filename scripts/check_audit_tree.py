#!/usr/bin/env python3
"""Проверка AUDIT_TREE.json: помеченные 'fixed' места обязаны существовать в коде.

Использование:
    python scripts/check_audit_tree.py
    python scripts/check_audit_tree.py --id telegram.admin.support.ban_skip_overlap
    python scripts/check_audit_tree.py --json
"""

import argparse
import json
import sys
from pathlib import Path

if __package__:
    from .audit_validation import validate_audit_tree
else:
    from audit_validation import validate_audit_tree

ROOT = Path(__file__).resolve().parent.parent
TREE = ROOT / "AUDIT_TREE.json"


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

    result = validate_audit_tree(tree, ROOT, node_id=args.id)
    checked_fixed = result["checked_fixed"]
    problems = result["problems"]

    if args.json:
        print(
            json.dumps(
                result,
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
