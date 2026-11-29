import json
import os
import shutil
import signal
import subprocess
import sys
import time

from conftest import write_config
from fixtures import short_tmux_dir

from cleanup_scan import jobs


def test_scan_writes_json_progress_and_done_then_reuses(tmp_path, repo_rw):
    config, out = write_config(tmp_path, repo_rw), tmp_path / "out"
    cmd = [sys.executable, "-m", "cleanup_scan", "scan", "--category", "worktrees", "--config", str(config),
           "--out", str(out)]
    first = subprocess.run(cmd, capture_output=True, text=True, cwd=str(jobs.Path(jobs.__file__).parent.parent))
    assert first.returncode == 0, first.stderr
    p = jobs.paths(out, "worktrees")
    assert json.loads(p["done"].read_text())["exit"] == 0
    progress = json.loads(p["progress"].read_text())
    assert progress["n"] == progress["m"] > 0
    assert len(json.loads(p["json"].read_text())["items"]) == 12
    second = subprocess.run(cmd, capture_output=True, text=True, cwd=str(jobs.Path(jobs.__file__).parent.parent))
    stats = json.loads(p["json"].read_text())["stats"]
    assert "12/12 reused" in second.stdout and stats["reused"] >= 0.9 * stats["total"]


def tmux_env(tmp_path, monkeypatch):
    sock = short_tmux_dir()
    monkeypatch.setenv("TMUX_TMPDIR", str(sock))
    monkeypatch.delenv("TMUX", raising=False)
    subprocess.run(["tmux", "new-session", "-d", "-s", "only", "sleep 600"], check=True)


def slow_config(tmp_path, sample, deadline):
    path = tmp_path / "slow.json"
    path.write_text(json.dumps({"tmux": {"sample_secs": sample}, "scan_deadline_secs": deadline}))
    return path


def wait_for(predicate, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.2)
    return False


def test_killed_job_leaves_no_marker_and_next_run_recovers(tmp_path, monkeypatch):
    tmux_env(tmp_path, monkeypatch)
    out = tmp_path / "out"
    p = jobs.paths(out, "tmux")
    try:
        started = jobs.start("tmux", slow_config(tmp_path, 30, 600), out)
        assert started["started"]
        assert wait_for(lambda: p["progress"].exists() and json.loads(p["progress"].read_text())["m"] == 1)
        assert jobs.start("tmux", slow_config(tmp_path, 30, 600), out)["started"] is False, "one scan per category"
        os.kill(started["pid"], signal.SIGKILL)
        os.waitpid(started["pid"], 0)  # the test process is the parent; outside tests `start` has exited
        assert wait_for(lambda: jobs.running_pid(out, "tmux") is None)
        before = p["progress"].read_text()
        time.sleep(1.5)
        assert not p["done"].exists(), "a killed job leaves no done marker"
        assert p["progress"].read_text() == before, "and its progress stops advancing"
        again = jobs.start("tmux", slow_config(tmp_path, 1, 600), out)
        assert again["started"]
        assert wait_for(lambda: p["done"].exists())
        assert json.loads(p["done"].read_text())["exit"] == 0
        assert [i["name"] for i in json.loads(p["json"].read_text())["items"]] == ["only"]
    finally:
        subprocess.run(["tmux", "kill-server"], capture_output=True)
        shutil.rmtree(os.environ["TMUX_TMPDIR"], ignore_errors=True)


def test_deadline_writes_a_failed_marker(tmp_path, monkeypatch):
    tmux_env(tmp_path, monkeypatch)
    out = tmp_path / "out"
    try:
        assert jobs.run_scan("tmux", slow_config(tmp_path, 5, 1), out) == jobs.DEADLINE_EXIT
        done = json.loads(jobs.paths(out, "tmux")["done"].read_text())
        assert done["exit"] == jobs.DEADLINE_EXIT and "deadline" in done["tail"]
    finally:
        subprocess.run(["tmux", "kill-server"], capture_output=True)
        shutil.rmtree(os.environ["TMUX_TMPDIR"], ignore_errors=True)


def test_failure_still_writes_marker_and_json(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"nope": 1}')
    out = tmp_path / "out"
    assert jobs.run_scan("worktrees", bad, out) == 1
    p = jobs.paths(out, "worktrees")
    assert json.loads(p["done"].read_text())["exit"] == 1 and "nope" in json.loads(p["done"].read_text())["tail"]
    assert json.loads(p["json"].read_text())["items"] == []
