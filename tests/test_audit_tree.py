"""Реестр исправленных мест не должен расходиться с реальным кодом."""

import json
from pathlib import Path

import pytest

from scripts.audit_validation import validate_audit_tree

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.no_database


def test_audit_tree_fixed_spots_match_code():
    tree = json.loads((ROOT / "AUDIT_TREE.json").read_text(encoding="utf-8"))
    result = validate_audit_tree(tree, ROOT)
    assert not result["problems"], result["problems"]
