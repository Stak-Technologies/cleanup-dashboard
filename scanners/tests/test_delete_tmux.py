"""IT-05: tmux kills on an isolated tmux server (TMUX_TMPDIR), never the user's."""
import json
import subprocess

import pytest
import skillrun

from cleanup_scan import delete
from cleanup_scan.config import DEFAULTS


@pytest.fixture
def server(tmp_path, monkeypatch):
    env = skillrun.tmux_env(tmp_path)
    skillrun.start_tmux_fixture(env)
    for key in ("HOME", "TMUX_TMPDIR"):
        monkeypatch.setenv(key, env[key])
    monkeypatch.delenv("TMUX", raising=False)
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg["tmux"].update(sample_secs=2, checkpoint_dir=f"{env['HOME']}/.claude/sessions", infra={"idle": "shared infra"})
    yield cfg, env
    skillrun.stop_tmux(env)


def sessions(env):
    out = subprocess.run(["tmux", "ls", "-F", "#S"], capture_output=True, text=True, env=env).stdout
    return set(out.split())


def kill(cfg, tmp_path, *names, **extra):
    return delete.remove(cfg, [{"category": "tmux", "id": n, "name": n, **extra} for n in names],
                         tmp_path / "out", tmp_path / "state")


def test_it05_orphan_and_lane_killed_busy_and_infra_refused(tmp_path, server):
    cfg, env = server
    results = {r["id"]: r for r in kill(cfg, tmp_path, "ghost-mon", "lane1", "busy", "idle", "lane1-mon")}
    assert results["ghost-mon"]["status"] == "REMOVED"
    assert results["lane1"]["status"] == "REMOVED"
    assert results["lane1"]["killed"] == ["lane1-dog", "lane1-mon", "lane1"]
    assert results["busy"]["status"] == "SKIPPED" and "working" in results["busy"]["reason"]
    assert results["idle"]["status"] == "SKIPPED" and "infrastructure" in results["idle"]["reason"]
    assert results["lane1-mon"]["status"] == "SKIPPED"
    assert sessions(env) == {"busy", "idle"}
    actions = [json.loads(line)["sessions"] for line in (tmp_path / "state/recovery.log").read_text().splitlines()]
    assert actions == [["ghost-mon"], ["lane1-dog", "lane1-mon", "lane1"]]


def test_it05_a_flagged_session_needs_the_typed_name(tmp_path, server):
    cfg, env = server
    cfg["tmux"]["infra"] = {}
    [refused] = kill(cfg, tmp_path, "idle")
    assert refused["status"] == "SKIPPED" and "type its name" in refused["reason"] and "idle" in sessions(env)
    [out] = kill(cfg, tmp_path, "idle", confirm="idle")
    assert out["status"] == "REMOVED" and "idle" not in sessions(env)
