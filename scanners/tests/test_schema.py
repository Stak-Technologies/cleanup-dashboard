"""CT-01: every category's output matches scanners/schema/output.schema.json, and the mod's row
type names the same fields."""
import json
import re
import subprocess
from pathlib import Path

import pytest
from conftest import write_config

import skillrun
from fixtures import short_tmux_dir

from cleanup_scan import jobs

SCHEMA = json.loads((Path(__file__).parent.parent / "schema/output.schema.json").read_text())
TYPES = Path(__file__).resolve().parents[2] / "types/index.d.ts"
JSON_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
              "null": type(None), "boolean": bool}


def check(value, schema, where="$"):
    """The subset of JSON Schema the file uses: type, enum, required, properties, additionalProperties, items."""
    kinds = schema.get("type")
    if kinds:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        ok = any(isinstance(value, JSON_TYPES[k]) and not (k in ("integer", "number") and isinstance(value, bool))
                 for k in kinds)
        assert ok, f"{where}: {value!r} is not {kinds}"
    if "enum" in schema:
        assert value in schema["enum"], f"{where}: {value!r} not in {schema['enum']}"
    if isinstance(value, dict):
        for key in schema.get("required", []):
            assert key in value, f"{where}: missing {key}"
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(props)
            assert not extra, f"{where}: unexpected {sorted(extra)}"
        for key, sub in props.items():
            if key in value:
                check(value[key], sub, f"{where}.{key}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            check(item, schema["items"], f"{where}[{i}]")


@pytest.fixture(scope="module")
def outputs(tmp_path_factory, repo_ro):
    tmp = tmp_path_factory.mktemp("schema")
    root = tmp / "plans"
    (root / "a/sessions").mkdir(parents=True)
    config = write_config(tmp, repo_ro, plan_root=str(root), tmux={"sample_secs": 1})
    out = tmp / "out"
    env = skillrun.tmux_env(tmp)
    skillrun.start_tmux_fixture(env)
    try:
        for category in ("worktrees", "branches", "plans"):
            assert jobs.run_scan(category, config, out) == 0
        done = subprocess.run(["python3", "-m", "cleanup_scan", "scan", "--category", "tmux", "--config", str(config),
                               "--out", str(out)], env=env, cwd=str(Path(jobs.__file__).parent.parent),
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
    finally:
        skillrun.stop_tmux(env)
    return {c: json.loads((out / f"{c}.json").read_text()) for c in ("worktrees", "branches", "plans", "tmux")}


@pytest.mark.parametrize("category", ["worktrees", "branches", "plans", "tmux"])
def test_output_matches_schema(outputs, category):
    assert outputs[category]["items"], category
    check(outputs[category], SCHEMA)


def test_mod_row_type_names_the_schema_fields():
    text = TYPES.read_text()
    body = re.search(r"export type ScanRow = \{(.*?)\n\}", text, re.S).group(1)
    fields = set(re.findall(r"^\s+(\w+)\??:", body, re.M))
    assert fields == set(SCHEMA["properties"]["items"]["items"]["properties"])
    verdicts = set(re.findall(r"'(\w+)'", re.search(r"export type Verdict = ([^\n]+)", text).group(1)))
    assert verdicts == set(SCHEMA["properties"]["items"]["items"]["properties"]["verdict"]["enum"])
