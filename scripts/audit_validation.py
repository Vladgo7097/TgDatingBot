"""Shared, side-effect-free validation of the audit registry for CLI and pytest."""

import re
from pathlib import Path

ALLOWED_STATUS = {"fixed", "open", "needs_recheck"}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _repository_file(root: Path, value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        path = (root / value).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            return None
    except (OSError, ValueError):
        return None
    return path


def validate_audit_tree(tree, root: Path, node_id=None) -> dict:
    """Validate the complete schema, and file contents for selected nodes.

    With node_id, other nodes still undergo schema and duplicate-ID checks.
    No application modules are imported and no files are written.
    """
    problems = []
    checked_fixed = 0

    def problem(identifier, reason, **details):
        problems.append({"id": identifier, "reason": reason, **details})

    if not isinstance(tree, dict) or not isinstance(tree.get("nodes"), list) or not tree["nodes"]:
        problem("<реестр>", "nodes должен быть непустым списком")
        return {"checked_fixed": 0, "problems": problems}

    seen = set()
    selected_found = node_id is None
    for node in tree["nodes"]:
        if not isinstance(node, dict):
            problem("<без id>", "узел должен быть объектом")
            continue
        identifier = node.get("id")
        if not isinstance(identifier, str) or not identifier.strip():
            problem("<без id>", "id должен быть непустой строкой")
            continue
        if identifier in seen:
            problem(identifier, "дублирующийся id")
        seen.add(identifier)

        status = node.get("status")
        if not isinstance(status, str) or status not in ALLOWED_STATUS:
            problem(identifier, "неизвестный status")
        fingerprint = node.get("fingerprint")
        if not isinstance(fingerprint, str) or not norm(fingerprint):
            problem(identifier, "пустой или некорректный fingerprint")
            fingerprint = None
        rel_path = node.get("path")
        if not isinstance(rel_path, str) or not rel_path.strip():
            problem(identifier, "path должен быть непустой строкой")
        tests = node.get("tests", [])
        if not isinstance(tests, list) or any(not isinstance(test, str) or not test.strip() for test in tests):
            problem(identifier, "tests должен быть списком непустых путей")
            tests = []

        if node_id is not None and identifier != node_id:
            continue
        selected_found = True
        path = _repository_file(root, rel_path)
        if path is None:
            problem(identifier, "файл не найден или находится вне репозитория")
            continue
        try:
            code = norm(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            problem(identifier, "файл не удалось прочитать")
            continue
        if fingerprint is not None and norm(fingerprint) not in code:
            problem(
                identifier,
                "fingerprint не найден — код изменился, место нужно перепроверить",
                path=rel_path,
                symbol=node.get("symbol"),
            )
        for test in tests:
            if _repository_file(root, test) is None:
                problem(identifier, f"тест не найден: {test}")
        if status == "fixed":
            checked_fixed += 1

    if not selected_found:
        problem(node_id, "узел не найден")
    return {"checked_fixed": checked_fixed, "problems": problems}
