"""Run the skills' own scripts on the fixtures and normalize what they print, so the output taken
before the move (capture_goldens.py) and after it (test_skill_compat.py) compare byte for byte."""
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

import fixtures

PINNED_DATE = "2026-11-29"
CANONICAL_SCANNERS = Path.home() / "Projects/cleanup-dashboard/scanners"
SKILLS = Path(os.environ.get("CLEANUP_SKILLS_DIR") or Path.home() / ".claude/skills")


def no_gh_path(tmp):
    """A PATH whose `gh` always fails, so `gh auth status` reads the same on every machine.

    mock-justification: GitHub API, not our code."""
    bin_dir = Path(tmp) / "nogh-bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    return f"{bin_dir}{os.pathsep}{os.environ['PATH']}"


def run(argv, env=None, cwd=None):
    done = subprocess.run(argv, capture_output=True, text=True, env={**os.environ, **(env or {})}, cwd=cwd)
    return done.returncode, done.stdout, done.stderr


def normalize(text, root):
    for spelling in {str(root), str(Path(root).resolve()), os.path.realpath(root)}:
        text = text.replace(spelling, "/FIXTURE")
    return text


def scrub_scan(scan):
    """Size and mtime come from the clock and the filesystem, not from the verdict logic."""
    for repo in scan:
        for w in repo.get("worktrees", []):
            w["mtime"] = "2026-01-01"
            w["size_kb"] = 1000
            for item in w.get("local_only_data") or []:
                if "kb" in item:
                    item["kb"] = 4
    return scan


def audit(skills, tmp):
    """scan_worktrees.py + build_audit.py on a fresh fixture: (normalized scan json, html, stdout)."""
    facts = fixtures.build_repo(Path(tmp) / "audit")
    root = facts["root"]
    scripts = Path(skills) / "worktree-prune-audit/scripts"
    env = {"PATH": no_gh_path(tmp)}
    rc, out, err = run([sys.executable, str(scripts / "scan_worktrees.py"), str(facts["repo"]), "--trunk", "staging"], env)
    assert rc == 0, err
    scan = scrub_scan(json.loads(out))
    scan_file = Path(tmp) / "scan.json"
    scan_file.write_text(json.dumps(scan, indent=2))
    html_file = Path(tmp) / "audit.html"
    rc, out, err = run([sys.executable, str(scripts / "build_audit.py"), str(scan_file), str(html_file),
                        "--date", PINNED_DATE], env)
    assert rc == 0, err
    return (normalize(json.dumps(scan, indent=2, sort_keys=True), root),
            normalize(html_file.read_text(), root), normalize(out, root))


def review_md(facts):
    wt = facts["worktrees"]
    rows = [("merged", "f/merged", "PASS"), ("ahead-local", "f/ahead-local", "FAIL"), ("dirty", "f/dirty", "PASS"),
            ("noise-only", "f/noise-only", "PASS"), ("husk", "f/husk", "PASS (caveat)"),
            ("detached-pushed", "detached 2c453ae2", "PASS"), ("symlinked-into", "f/symlinked-into", "PASS"),
            ("unique-ignored", "f/unique-ignored", "PASS"), ("ahead-pushed", "f/ahead-pushed", "PASS")]
    lines = ["# review", "", "| # | worktree | branch | verdict |", "| --- | --- | --- | --- |"]
    lines += [f"| {i} | `{wt[s]}` | {b} | **{v}** |" for i, (s, b, v) in enumerate(rows, 1)]
    return "\n".join(lines + ["", "## 2. Notes", "| 99 | `/nowhere` | x | **PASS** |"]) + "\n"


def remove_gated(skills, tmp):
    """remove_gated.py on its own fixture (it removes worktrees): normalized REMOVED/SKIP lines."""
    facts = fixtures.build_repo(Path(tmp) / "remove")
    root = facts["root"]
    scan = [{"repo": str(facts["repo"]), "trunk": "origin/staging", "worktrees": []}]
    scan_file, review, salvage = Path(tmp) / "rm-scan.json", Path(tmp) / "review.md", Path(tmp) / "salvage"
    scan_file.write_text(json.dumps(scan))
    review.write_text(review_md(facts))
    salvage.mkdir()
    script = Path(skills) / "worktree-prune-audit/scripts/remove_gated.py"
    rc, out, err = run([sys.executable, str(script), str(scan_file), str(review), str(salvage)])
    assert rc == 0, err
    return normalize(out, root)


def tmux_env(tmp):
    home = Path(tmp) / "home"
    (home / ".claude/sessions").mkdir(parents=True, exist_ok=True)
    (home / ".claude/sessions/lane1.md").write_text("checkpoint\n")
    sock = fixtures.short_tmux_dir()
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    # HOME is faked for the audit, so the skill cannot find the package by its default path.
    env.update(HOME=str(home), TMUX_TMPDIR=str(sock), CLEANUP_SCAN_PATH=str(CANONICAL_SCANNERS))
    return env


def start_tmux_fixture(env):
    """idle, busy, an orphan monitor, and a PAUSED lane with its watchdog and monitor."""
    sessions = [("idle", "sleep 600"), ("busy", "yes > /dev/null"), ("ghost-mon", "sleep 600"),
                ("lane1", "echo PAUSED lane1 abcdef12; sleep 600"), ("lane1-dog", "sleep 600"),
                ("lane1-mon", "sleep 600")]
    for name, cmd in sessions:
        done = subprocess.run(["tmux", "new-session", "-d", "-s", name, cmd], env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
    time.sleep(0.5)


def stop_tmux(env):
    import shutil
    subprocess.run(["tmux", "kill-server"], env=env, capture_output=True)
    shutil.rmtree(env["TMUX_TMPDIR"], ignore_errors=True)


def tmux_audit(skills, tmp):
    """audit_tmux.py --json keys + verdicts, and the table's kill lines, on an isolated tmux server."""
    env = tmux_env(tmp)
    start_tmux_fixture(env)
    script = str(Path(skills) / "tmux-prune-audit/scripts/audit_tmux.py")
    try:
        done = subprocess.run([sys.executable, script, "--json", "--sample", "2"], env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        rows = json.loads(done.stdout)
        table = subprocess.run([sys.executable, script, "--sample", "2"], env=env, capture_output=True, text=True)
        assert table.returncode == 0, table.stderr
    finally:
        stop_tmux(env)
    shape = {"keys": sorted({k for r in rows for k in r}),
             "verdicts": {r["name"]: r["verdict"] for r in rows},
             "kill_lines": [l for l in table.stdout.splitlines() if l.startswith("tmux kill-session")]}
    return json.dumps(shape, indent=1, sort_keys=True)


def legacy_defaults(skills):
    """DEFAULT_REPOS, INFRA and the trunk order as the skills hold them."""
    code = (
        "import json, sys, re\n"
        f"sys.path.insert(0, {str(Path(skills) / 'worktree-prune-audit/scripts')!r})\n"
        "import scan_worktrees\n"
        f"src = open({str(Path(skills) / 'tmux-prune-audit/scripts/audit_tmux.py')!r}).read()\n"
        "ns = {}\n"
        "exec(compile(src.replace(\"if __name__ == '__main__': main()\", ''), 'audit_tmux', 'exec'), ns)\n"
        "import inspect\n"
        "trunk = re.search(r'for candidate in (\\[.*?\\])', inspect.getsource(scan_worktrees.resolve_trunk)).group(1)\n"
        "print(json.dumps({'DEFAULT_REPOS': scan_worktrees.DEFAULT_REPOS, 'INFRA': ns['INFRA'], 'trunk_order': trunk}, indent=1))\n"
    )
    rc, out, err = run([sys.executable, "-c", code])
    assert rc == 0, err
    return out
