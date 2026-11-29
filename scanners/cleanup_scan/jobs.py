"""Background scans that always leave evidence: `<category>.progress.json` advances per item, and
`<category>.done` holds the exit code whatever happened (success, error or deadline). A job killed
outright leaves no marker; the pane then calls it stalled once its deadline passes."""
import json
import os
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

from . import branches, plans, tmux, worktrees
from .cache import write_json_atomic
from .config import load_config

SCANNERS = {"worktrees": worktrees.scan_category, "branches": branches.scan_category,
            "plans": plans.scan_category, "tmux": tmux.scan_category}
OUTPUT_VERSION = 1
DEADLINE_EXIT = 124


class DeadlinePassed(Exception):
    pass


class Progress:
    def __init__(self, path, category, deadline_at):
        self.path, self.n, self.m = Path(path), 0, 0
        self.doc = {"category": category, "pid": os.getpid(), "started_at": time.time(), "deadline_at": deadline_at}
        self.write()

    def total(self, m):
        self.m = m
        self.write()

    def step(self, count=1):
        self.n += count
        self.write()

    def write(self):
        write_json_atomic(self.path, {**self.doc, "n": self.n, "m": self.m, "updated_at": time.time()})


def paths(out_dir, category):
    out = Path(out_dir)
    return {"json": out / f"{category}.json", "progress": out / f"{category}.progress.json",
            "done": out / f"{category}.done", "log": out / f"{category}.log"}


def _on_deadline(signum, frame):
    raise DeadlinePassed()


def run_scan(category, config_path, out_dir):
    """Run one category scan in this process. Returns the exit code it also writes to the done marker."""
    p = paths(out_dir, category)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    if p["done"].exists():
        p["done"].unlink()
    # git status would otherwise rewrite each index it reads, moving the index mtime the cache keys on.
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"
    code, tail, deadline = 1, "", 1800
    try:
        config = load_config(config_path)
        deadline = config["scan_deadline_secs"]
        progress = Progress(p["progress"], category, time.time() + deadline)
        signal.signal(signal.SIGALRM, _on_deadline)
        signal.alarm(deadline)
        result = SCANNERS[category](config, out_dir, progress)
        signal.alarm(0)
        write_json_atomic(p["json"], {"version": OUTPUT_VERSION, "category": category,
                                      "generated_at": time.time(), **result})
        code = 0
        tail = f"{len(result['items'])} items, {result['stats']['reused']}/{result['stats']['total']} reused"
    except DeadlinePassed:
        code, tail = DEADLINE_EXIT, f"deadline of {deadline}s passed"
    except Exception:
        tail = "".join(traceback.format_exc().splitlines(True)[-3:]).strip()
    finally:
        signal.alarm(0)
        if code != 0 and not p["json"].exists():
            write_json_atomic(p["json"], {"version": OUTPUT_VERSION, "category": category,
                                          "generated_at": time.time(), "items": [], "error": tail,
                                          "stats": {"total": 0, "reused": 0}})
        write_json_atomic(p["done"], {"exit": code, "tail": tail[-500:], "finished_at": time.time()})
    return code


def running_pid(out_dir, category):
    """The pid of a scan of this category still at work (no done marker, pid alive), else None."""
    p = paths(out_dir, category)
    if p["done"].exists():
        return None
    try:
        pid = json.loads(p["progress"].read_text())["pid"]
        os.kill(pid, 0)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return pid


def start(category, config_path, out_dir):
    """Start a detached scan and return at once: {started, pid}. A scan already at work is left alone."""
    pid = running_pid(out_dir, category)
    if pid:
        return {"started": False, "pid": pid}
    p = paths(out_dir, category)
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    if p["done"].exists():
        p["done"].unlink()
    package_dir = str(Path(__file__).resolve().parent.parent)
    env = {**os.environ, "PYTHONPATH": package_dir}
    with open(p["log"], "w") as log:
        child = subprocess.Popen(
            [sys.executable, "-m", "cleanup_scan", "scan", "--category", category, "--config", str(config_path),
             "--out", str(out_dir)],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=env,
            cwd=package_dir)
    return {"started": True, "pid": child.pid}
