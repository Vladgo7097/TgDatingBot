"""Safety and registry contracts; these tests never import the application."""

import copy
import json
import runpy
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import conftest as harness
from scripts import check_audit_tree
from scripts.audit_validation import validate_audit_tree

pytestmark = pytest.mark.no_database
SAFE_URL = "postgresql+psycopg://tester:fake-password@127.0.0.1:5432/tgdating_test"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_guard_accepts_only_local_test_targets(host):
    harness._guard_test_database(f"postgresql+psycopg://tester:fake@{host}:5432/tgdating_test")


@pytest.mark.parametrize("database_url", [
    None, "", "not-a-url", "sqlite:///tgdating_test", "postgresql://localhost/tgdating",
    "postgresql://db.example.invalid/tgdating_test", "postgresql:///tgdating_test",
    "postgresql://127.0.0.2/tgdating_test", "postgresql://localhost/tgdating_test_other",
    "postgresql://localhost/%74gdating_test", "postgresql://localhost:0/tgdating_test",
    "postgresql://localhost:99999/tgdating_test", "postgresql://[invalid/tgdating_test",
    "postgresql://localhost/tgdating_test?host=db.example.invalid",
    "postgresql://localhost/tgdating_test?options=-csearch_path=public",
    "postgresql://localhost/tgdating_test#fragment",
    "postgresql://localhost,db.example.invalid/tgdating_test",
    "postgresql://tester:fake@external.invalid@localhost/tgdating_test",
    "\npostgresql://localhost/tgdating_test",
    "postgresql://localhost/tgdating_test\n",
])
def test_guard_rejects_unsafe_or_ambiguous_targets_without_secrets(database_url):
    with pytest.raises(pytest.UsageError) as error:
        harness._guard_test_database(database_url)
    assert str(error.value) == harness.DATABASE_SAFETY_ERROR


@pytest.mark.parametrize("key", ["PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"])
def test_guard_rejects_libpq_overrides(key):
    with pytest.raises(pytest.UsageError, match="Values omitted"):
        harness._guard_database_environment({"DATABASE_URL": SAFE_URL, key: "private-value"})


def test_prepare_uses_fixture_and_temporary_media_without_reading_incoming_base(tmp_path):
    environment = {"BASE_PATH": str(tmp_path / "working-config-must-not-be-read"), "BOT_TOKEN": "private-token"}
    harness._prepare_test_environment(environment, tmp_path)
    settings = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    fixture = json.loads(harness.TEST_CONFIG.read_text(encoding="utf-8"))
    harness._guard_test_database(environment["DATABASE_URL"])
    assert settings["database_url"] == environment["DATABASE_URL"] == fixture["database_url"]
    assert settings["bot_token"] == environment["BOT_TOKEN"] == harness.TEST_BOT_TOKEN
    assert Path(environment["BASE_PATH"]).resolve() == tmp_path.resolve()
    assert (tmp_path / settings["downloads_path"]).is_dir()
    assert (tmp_path / settings["db_path"]).parent.is_dir()
    assert settings["deepseek_profile_dir"] == str(tmp_path / "deepseek-profile")
    assert environment["DEEPSEEK_ENABLED"] == "false"
    assert fixture.keys() == settings.keys()
    for key in fixture:
        if "emoji" in key:
            assert settings[key] == fixture[key]


@pytest.mark.parametrize("incoming", ["", "postgresql://localhost/tgdating", "postgresql://external.invalid/tgdating_test"])
def test_prepare_fails_before_writing_config_for_unsafe_incoming_url(tmp_path, incoming):
    environment = {"DATABASE_URL": incoming, "BOT_TOKEN": "private-token"}
    before = dict(environment)
    with pytest.raises(pytest.UsageError):
        harness._prepare_test_environment(environment, tmp_path)
    assert environment == before
    assert list(tmp_path.iterdir()) == []


def test_conftest_bootstrap_rejects_unsafe_url_before_temporary_configuration(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://tester:private-value@external.invalid/tgdating_test")

    def unexpected_directory(*args, **kwargs):
        pytest.fail("Unsafe incoming DATABASE_URL reached configuration setup")

    monkeypatch.setattr(tempfile, "TemporaryDirectory", unexpected_directory)
    original_path = list(sys.path)
    with pytest.raises(pytest.UsageError) as error:
        runpy.run_path(harness.__file__)
    assert str(error.value) == harness.DATABASE_SAFETY_ERROR
    assert sys.path == original_path


def test_fixture_rechecks_environment_before_requesting_database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/tgdating")

    def unexpected_fixture(name):
        pytest.fail("Unsafe DATABASE_URL reached database fixture")

    request = SimpleNamespace(
        node=SimpleNamespace(get_closest_marker=lambda marker: None),
        getfixturevalue=unexpected_fixture,
    )
    with pytest.raises(pytest.UsageError):
        harness._init_db.__wrapped__(request)


@pytest.mark.parametrize("unsafe_source", ["config", "store", "engine"])
def test_database_fixture_rechecks_resolved_targets_before_init(monkeypatch, unsafe_source):
    monkeypatch.setenv("DATABASE_URL", SAFE_URL)
    for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"):
        monkeypatch.delenv(key, raising=False)
    unsafe_url = "postgresql://localhost/tgdating"
    monkeypatch.setitem(sys.modules, "config", SimpleNamespace(
        DATABASE_URL=unsafe_url if unsafe_source == "config" else SAFE_URL,
    ))

    def unexpected_init():
        pytest.fail("Unsafe resolved database reached Store.init_db")

    store = SimpleNamespace(
        db_url=unsafe_url if unsafe_source == "store" else SAFE_URL,
        engine=SimpleNamespace(url=unsafe_url if unsafe_source == "engine" else SAFE_URL),
        init_db=unexpected_init,
    )
    monkeypatch.setitem(sys.modules, "store", SimpleNamespace(Store=store))
    with pytest.raises(pytest.UsageError):
        harness._test_database.__wrapped__()


@pytest.fixture
def registry(tmp_path):
    (tmp_path / "code.py").write_text("value = (\n    42\n)\n", encoding="utf-8")
    (tmp_path / "test_code.py").write_text("", encoding="utf-8")
    return {"version": 1, "nodes": [{
        "id": "example", "status": "fixed", "path": "code.py",
        "fingerprint": "value = ( 42 )", "tests": ["test_code.py"],
    }]}


def test_validator_accepts_existing_registry_schema_and_whitespace(registry, tmp_path):
    assert validate_audit_tree(registry, tmp_path) == {"checked_fixed": 1, "problems": []}


@pytest.mark.parametrize("tree", [None, [], {}, {"nodes": []}, {"nodes": {}}, {"nodes": [None]}])
def test_validator_rejects_empty_or_malformed_registry(tree, tmp_path):
    assert validate_audit_tree(tree, tmp_path)["problems"]


@pytest.mark.parametrize(("field", "value"), [
    ("id", ""), ("id", []), ("status", "unknown"), ("status", []),
    ("fingerprint", ""), ("fingerprint", " \n\t"), ("fingerprint", None),
    ("path", ""), ("path", []), ("path", "missing.py"), ("path", "\x00"),
    ("tests", "test_code.py"), ("tests", [None]), ("tests", ["missing.py"]),
])
def test_validator_rejects_broken_node_fields(registry, tmp_path, field, value):
    registry["nodes"][0][field] = value
    assert validate_audit_tree(registry, tmp_path)["problems"]


def test_validator_rejects_duplicate_ids_even_when_selecting_one(registry, tmp_path):
    registry["nodes"].append(copy.deepcopy(registry["nodes"][0]))
    assert any("id" in item["reason"] for item in validate_audit_tree(registry, tmp_path, "example")["problems"])


@pytest.mark.parametrize("status", ["fixed", "open", "needs_recheck"])
def test_validator_checks_fingerprints_for_every_status(registry, tmp_path, status):
    registry["nodes"][0].update(status=status, fingerprint="outdated code")
    assert validate_audit_tree(registry, tmp_path)["problems"]


def test_validator_rejects_paths_outside_repository(registry, tmp_path):
    registry["nodes"][0]["path"] = str(harness.TEST_CONFIG)
    assert validate_audit_tree(registry, tmp_path)["problems"]


def test_validator_reports_missing_requested_node(registry, tmp_path):
    assert validate_audit_tree(registry, tmp_path, "absent")["problems"]


@pytest.mark.parametrize("mutation", ["valid", "empty_nodes", "invalid_status", "empty_fingerprint"])
def test_cli_and_pytest_use_same_validation(registry, tmp_path, monkeypatch, capsys, mutation):
    if mutation == "empty_nodes":
        registry["nodes"] = []
    elif mutation == "invalid_status":
        registry["nodes"][0]["status"] = "unknown"
    elif mutation == "empty_fingerprint":
        registry["nodes"][0]["fingerprint"] = ""
    tree_path = tmp_path / "AUDIT_TREE.json"
    tree_path.write_text(json.dumps(registry), encoding="utf-8")
    monkeypatch.setattr(check_audit_tree, "TREE", tree_path)
    monkeypatch.setattr(check_audit_tree, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["check_audit_tree.py", "--json"])
    result = validate_audit_tree(registry, tmp_path)
    assert check_audit_tree.main() == bool(result["problems"])
    assert json.loads(capsys.readouterr().out) == result
