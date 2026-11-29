import json

import pytest

from cleanup_scan.config import CATEGORIES, ConfigError, load_config


def write(tmp_path, value):
    path = tmp_path / "c.json"
    path.write_text(json.dumps(value))
    return path


def test_missing_file_gives_pane_defaults(tmp_path):
    cfg = load_config(tmp_path / "absent.json")
    assert cfg["repos"] == [] and cfg["plan_root"] is None
    assert cfg["categories"] == {c: True for c in CATEGORIES}


def test_repo_path_is_expanded_to_absolute(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = load_config(write(tmp_path, {"repos": ["~/x"], "plan_root": "~/plans"}))
    assert cfg["repos"][0]["path"] == str((tmp_path / "x").resolve())
    assert cfg["plan_root"] == str((tmp_path / "plans").resolve())


def test_unknown_key_is_an_error_naming_it(tmp_path):
    with pytest.raises(ConfigError, match="reposs"):
        load_config(write(tmp_path, {"reposs": []}))
    with pytest.raises(ConfigError, match="branchez"):
        load_config(write(tmp_path, {"categories": {"branchez": True}}))


def test_per_repo_integration_branches_override_global(tmp_path):
    cfg = load_config(write(tmp_path, {"integration_branches": ["develop"],
                                       "repos": ["/a", {"path": "/b", "integration_branches": ["trunk"]}]}))
    assert [r["integration_branches"] for r in cfg["repos"]] == [["develop"], ["trunk"]]


def test_noise_extra_is_kept_for_appending(tmp_path):
    cfg = load_config(write(tmp_path, {"noise": {"extra": [r"ledger\.jsonl\.lock"]}}))
    assert cfg["noise"]["extra"] == [r"ledger\.jsonl\.lock"]


def test_bad_json_and_bad_types_are_errors(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(bad)
    with pytest.raises(ConfigError, match="noise.extra"):
        load_config(write(tmp_path, {"noise": {"extra": "x"}}))
