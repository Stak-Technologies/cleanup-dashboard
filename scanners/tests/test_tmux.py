import json
import os
import subprocess

import skillrun
from fixtures import short_tmux_dir

from cleanup_scan.config import DEFAULTS
from cleanup_scan.tmux import scan_category

GOLDEN = skillrun.Path(__file__).parent / "golden"


def test_audit_tmux_json_keys_verdicts_and_kill_order_unchanged(tmp_path):
    assert skillrun.tmux_audit(skillrun.SKILLS, tmp_path) == (GOLDEN / "tmux-before.json").read_text()


class Steps:
    def __init__(self):
        self.n = self.m = 0

    def total(self, m):
        self.m = m

    def step(self, count=1):
        self.n += count


def test_scan_category_rows_and_kill_order(tmp_path, monkeypatch):
    env = skillrun.tmux_env(tmp_path)
    skillrun.start_tmux_fixture(env)
    for key in ("HOME", "TMUX_TMPDIR"):
        monkeypatch.setenv(key, env[key])
    monkeypatch.delenv("TMUX", raising=False)
    home = env["HOME"]
    config = json.loads(json.dumps(DEFAULTS))
    config["tmux"].update(sample_secs=2, checkpoint_dir=f"{home}/.claude/sessions", infra={"idle": "shared infra"})
    try:
        result = scan_category(config, tmp_path, Steps())
    finally:
        skillrun.stop_tmux(env)
    rows = {i["name"]: i for i in result["items"]}
    assert rows["idle"]["verdict"] == "keep" and rows["idle"]["evidence"] == "shared infra"
    assert rows["lane1"]["verdict"] == "prune"
    assert rows["lane1"]["facts"]["kill_order"] == ["lane1-dog", "lane1-mon", "lane1"]
    assert rows["ghost-mon"]["facts"]["kill_order"] == ["ghost-mon"]
    assert rows["busy"]["facts"]["kill_order"] == []
    assert all(isinstance(i["mtime"], int) for i in result["items"])
