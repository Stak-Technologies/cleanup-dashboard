"""UT-08 (which paths a plan delete may touch) and IT-04 (a plan sub-folder really goes to the macOS Trash)."""
import json
import os
import uuid
from pathlib import Path

from cleanup_scan import delete
from cleanup_scan.config import load_config

OPEN = {"allowed": True, "blockers": [], "hints": []}
SHUT = {"allowed": False, "blockers": ["worktree still exists: /w"], "hints": []}


def plan(tmp_path):
    root = tmp_path / "plans"
    p = root / "my-plan"
    (p / "sessions/big-run").mkdir(parents=True)
    (p / "sessions/big-run/out.bin").write_bytes(b"x" * 10)
    (p / "sessions/decisions.md").write_text("kept unless picked\n")
    (p / "00-context.md").write_text("---\nschema: 2\nstatus: merged\n---\n")
    (p / "fixtures").mkdir()
    return root, p


def test_ut08_sub_folder_pick_is_only_that_path_and_needs_its_gate(tmp_path):
    root, p = plan(tmp_path)
    assert delete.plan_delete_targets(root, p, "sessions/big-run", OPEN) == {
        "targets": [str(p / "sessions/big-run")], "refused": None}
    assert delete.plan_delete_targets(root, p, "sessions/big-run", SHUT)["refused"] == "worktree still exists: /w"


def test_ut08_whole_folder_needs_the_gate_and_keeps_top_level_markdown(tmp_path):
    root, p = plan(tmp_path)
    assert delete.plan_delete_targets(root, p, None, SHUT)["refused"] == "worktree still exists: /w"
    found = delete.plan_delete_targets(root, p, None, OPEN)
    assert found["targets"] == [str(p / "fixtures"), str(p / "sessions")]
    assert not any(t.endswith(".md") for t in found["targets"])


def test_ut08_top_level_markdown_and_escapes_are_refused(tmp_path):
    root, p = plan(tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (p / "link-out").symlink_to(outside)
    for pick in ("00-context.md", "../other-plan", "link-out", "sessions/decisions.md", "", "."):
        assert delete.plan_delete_targets(root, p, pick or ".", OPEN)["refused"], pick
    assert delete.plan_delete_targets(root, root, None, OPEN)["refused"]
    assert delete.plan_delete_targets(root, tmp_path / "not-under-root", None, OPEN)["refused"]


def test_it04_sub_folder_goes_to_the_trash_and_there_is_no_hard_delete(tmp_path):
    root, p = plan(tmp_path)
    name = f"cleanup-dashboard-it04-{uuid.uuid4().hex[:12]}"
    sub = p / "sessions" / name
    sub.mkdir()
    (sub / "f.txt").write_text("to the trash\n")
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"plan_root": str(root)}))
    cfg = load_config(cfg_path)
    trashed = Path.home() / ".Trash" / name
    try:
        [out] = delete.remove(cfg, [{"category": "plans", "id": str(p), "path": str(p), "sub": f"sessions/{name}"}],
                              tmp_path / "out", tmp_path / "state")
        assert out["status"] == "REMOVED", out
        assert not sub.exists() and trashed.is_dir() and (trashed / "f.txt").read_text() == "to the trash\n"
        assert (p / "00-context.md").exists() and (p / "sessions/big-run").exists()
    finally:
        if trashed.is_dir() and name.startswith("cleanup-dashboard-it04-"):
            import shutil
            shutil.rmtree(trashed)
    text = (Path(delete.__file__)).read_text()
    plan_code = text[text.index("# --- plan folders"):text.index("# --- tmux")]
    assert "rmtree" not in plan_code and "unlink" not in plan_code and "os.remove" not in plan_code


def test_it04_whole_plan_refused_while_a_recorded_worktree_exists(tmp_path):
    root, p = plan(tmp_path)
    wt = tmp_path / "still-here"
    wt.mkdir()
    (p / "sessions/execution-log.md").write_text(f"worktree={wt}\n")
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"plan_root": str(root), "repos": []}))
    [out] = delete.remove(load_config(cfg_path), [{"category": "plans", "id": str(p), "path": str(p)}],
                          tmp_path / "out", tmp_path / "state")
    assert out["status"] == "SKIPPED" and "worktree still exists" in out["reason"] and (p / "sessions").exists()


def test_it04_m3_sub_folder_refused_while_a_recorded_worktree_exists(tmp_path):
    root, p = plan(tmp_path)
    wt = tmp_path / "still-here"
    wt.mkdir()
    (p / "sessions/execution-log.md").write_text(f"worktree={wt}\n")
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"plan_root": str(root), "repos": []}))
    [out] = delete.remove(load_config(cfg_path), [{"category": "plans", "id": str(p), "path": str(p), "sub": "sessions/big-run"}],
                          tmp_path / "out", tmp_path / "state")
    assert out["status"] == "SKIPPED" and "worktree still exists" in out["reason"] and (p / "sessions/big-run").exists()


def test_it04_m3_sub_folder_refused_while_its_tmux_lane_is_live(tmp_path, monkeypatch):
    import subprocess
    import fixtures
    root, p = plan(tmp_path)
    sock = fixtures.short_tmux_dir()
    monkeypatch.setenv("TMUX_TMPDIR", str(sock))
    monkeypatch.delenv("TMUX", raising=False)
    lanes = tmp_path / "lanes"
    lanes.mkdir()
    (lanes / "plan-lane.json").write_text(json.dumps({"session": "plan-lane", "log": str(p / "sessions/plan-lane.log")}))
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"plan_root": str(root), "repos": [], "tmux": {"lane_state_dir": str(lanes)}}))
    assert subprocess.run(["tmux", "new-session", "-d", "-s", "plan-lane", "sleep 600"]).returncode == 0
    try:
        [out] = delete.remove(load_config(cfg_path), [{"category": "plans", "id": str(p), "path": str(p), "sub": "sessions/big-run"}],
                              tmp_path / "out", tmp_path / "state")
    finally:
        subprocess.run(["tmux", "kill-server"], capture_output=True)
        import shutil
        shutil.rmtree(sock, ignore_errors=True)
    assert out["status"] == "SKIPPED" and "tmux lane still running" in out["reason"] and (p / "sessions/big-run").exists()


def test_plan_root_lock_is_outside_the_plan_root_and_keyed_by_its_real_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "Plans"
    root.mkdir()
    lock = delete._plan_root_lock(str(root))
    assert not lock.startswith(str(root))
    assert lock == delete._plan_root_lock(str(tmp_path / "plans" / ".." / "Plans"))
    assert Path(lock).parent.is_dir()
