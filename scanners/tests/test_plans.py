import json

from conftest import write_config

from cleanup_scan import jobs
from cleanup_scan.plans import facts_gate


def gate(**over):
    return facts_gate({"worktrees": [], "live_lanes": [], "open_prs": [], "status": None, "status_text": None, **over})


def test_recorded_worktree_that_exists_blocks():
    assert not gate(worktrees=[{"path": "/w", "exists": True}])["allowed"]


def test_recorded_worktree_that_is_gone_does_not_block():
    assert gate(worktrees=[{"path": "/w", "exists": False}])["allowed"]


def test_live_lane_blocks():
    result = gate(live_lanes=["p1"])
    assert not result["allowed"] and "p1" in result["blockers"][0]


def test_open_pr_blocks_and_unknown_prs_block():
    assert not gate(open_prs=[{"number": 3, "headRefName": "demo/p1"}])["allowed"]
    assert not gate(open_prs=None)["allowed"]


def test_status_is_a_hint_never_the_gate():
    assert gate(status="executing")["allowed"]
    assert not gate(status="merged", live_lanes=["p1"])["allowed"]
    free = gate(status_text="done, shipped")
    assert free["allowed"] and free["hints"] == ["status (free text): done, shipped"]
    assert gate()["hints"] == ["no status recorded"]


def make_plans(root, worktree):
    merged = root / "merged-plan"
    (merged / "sessions/big").mkdir(parents=True)
    (merged / "00-context.md").write_text("---\nschema: 2\nstatus: merged\n---\n")
    (merged / "sessions/big/blob.bin").write_bytes(b"x" * 300_000)
    (merged / "sessions/decisions.md").write_text("kept\n")
    (root / "no-status").mkdir()
    (root / "no-status/notes.md").write_text("hello\n")
    (root / "free-text").mkdir()
    (root / "free-text/00-context.md").write_text("# Plan\n\n**Status:** shipped last week\n")
    live = root / "live-worktree"
    (live / "sessions").mkdir(parents=True)
    (live / "sessions/execution-log.md").write_text(f"worktree={worktree}\n")


def test_plan_scan_on_fixture(tmp_path, repo_ro):
    root = tmp_path / "plans"
    make_plans(root, repo_ro["worktrees"]["merged"])
    config, out = write_config(tmp_path, repo_ro, plan_root=str(root)), tmp_path / "out"
    assert jobs.run_scan("branches", config, out) == 0
    assert jobs.run_scan("plans", config, out) == 0
    doc = json.loads((out / "plans.json").read_text())
    rows = {i["name"]: i for i in doc["items"]}
    assert rows["merged-plan"]["verdict"] == "prune"
    assert rows["merged-plan"]["facts"]["largest"][0]["path"] == "sessions"
    assert rows["merged-plan"]["facts"]["largest"][1]["path"] == "sessions/big"
    assert rows["live-worktree"]["verdict"] == "keep"
    assert rows["no-status"]["verdict"] == "flag"
    assert "shipped last week" in rows["free-text"]["evidence"] and rows["free-text"]["verdict"] == "flag"
    assert doc["items"][0]["name"] == "merged-plan", "largest first"
    assert jobs.run_scan("plans", config, out) == 0
    stats = json.loads((out / "plans.json").read_text())["stats"]
    assert stats["reused"] == stats["total"] == 4
