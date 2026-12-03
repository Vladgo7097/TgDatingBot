"""Реестр исправленных мест не должен расходиться с реальным кодом."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_audit_tree_fixed_spots_match_code():
    tree = json.loads((ROOT / "AUDIT_TREE.json").read_text(encoding="utf-8"))
    nodes = tree.get("nodes", [])
    assert nodes, "реестр пуст"

    ids = set()
    for node in nodes:
        node_id = node["id"]
        assert node_id not in ids, f"дублирующийся id: {node_id}"
        ids.add(node_id)

        if node["status"] != "fixed":
            continue
        path = ROOT / node["path"]
        assert path.is_file(), f"{node_id}: файл не найден"
        code = re.sub(r"\s+", " ", path.read_text(encoding="utf-8")).strip()
        assert node["fingerprint"] in code, (
            f"{node_id}: fingerprint не найден — место изменилось, перепроверь"
        )
        for test in node.get("tests", []):
            assert (ROOT / test).is_file(), f"{node_id}: тест не найден {test}"
