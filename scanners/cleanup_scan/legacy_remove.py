"""worktree-prune-audit's gated removal of the PASS rows in a model-review report (remove_gated.py),
unchanged. Re-checks each worktree live right before removing. The pane never calls this.

`inspect` is passed in so the skill keeps its own noise list.
"""
import json, os, re, subprocess, shutil


def sh(cmd, cwd=None):
    r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def read_rows(report, home):
    rows = []
    for line in open(report):
        m = re.match(r"\| (\d+) \| `([^`]+)` \| ([^|]+) \| \*\*(PASS|PASS \(caveat\)|FAIL)\*\*", line)
        if m:
            rows.append((m.group(2).replace("~", home), m.group(3).strip(), m.group(4)))
        if line.startswith("## 2."):
            break
    return rows


def inbound_links(path, trunks):
    """Top-level symlinks in any other worktree of any scanned repo that point (one hop) into path."""
    hits = []
    for repo in trunks:
        _, wl = sh("git worktree list --porcelain", repo)
        for root in [l[9:] for l in wl.splitlines() if l.startswith("worktree ")]:
            if root == path or not os.path.isdir(root):
                continue
            for e in os.scandir(root):
                for cand in [e.path] + ([os.path.join(e.path, x) for x in (".venv",)] if e.is_dir(follow_symlinks=False) else []):
                    if os.path.islink(cand):
                        t = os.path.normpath(os.path.join(os.path.dirname(cand), os.readlink(cand)))
                        if t == path or t.startswith(path + "/"):
                            hits.append(cand)
    return hits


def main(argv, inspect):
    """argv: [prog, scan.json, review.md, salvage_dir]. Prints one STATUS<TAB>path<TAB>note line per row."""
    H = os.path.expanduser("~")
    REPORT, SALVAGE = argv[2], argv[3]
    rows = read_rows(REPORT, H)
    trunks = {r["repo"]: r["trunk"] for r in json.load(open(argv[1]))}
    _, cwds = sh("lsof -d cwd -Fn 2>/dev/null")
    cwd_set = [l[1:] for l in cwds.splitlines() if l.startswith("n")]

    log = []
    for path, branch, verdict in rows:
        name = os.path.basename(path)
        if verdict == "FAIL":
            log.append(("SKIP", path, "review FAIL")); continue
        if not os.path.exists(os.path.join(path, ".git")):
            common = None
            for repo in trunks:
                rc, out = sh(f"git worktree list --porcelain | grep -c '{path}'", repo)
                if out.strip() not in ("", "0"):
                    sh("git worktree prune", repo); common = repo
            log.append(("PRUNED-HUSK" if common else "GONE", path, "")); continue
        if any(c == path or c.startswith(path + "/") for c in cwd_set):
            log.append(("SKIP", path, "process cwd inside now")); continue
        links = inbound_links(path, trunks)
        if links:
            log.append(("SKIP", path, f"inbound symlinks: {links[:3]}")); continue
        _, common = sh("git rev-parse --path-format=absolute --git-common-dir", path)
        repo = os.path.dirname(common)
        trunk = trunks.get(repo)
        if not trunk:
            log.append(("SKIP", path, f"no trunk for {repo}")); continue
        on_trunk = sh(f"git merge-base --is-ancestor HEAD {trunk}", path)[0] == 0
        if not on_trunk:
            _, ch = sh(f"git cherry {trunk} HEAD", path)
            _, rem = sh("git branch -r --contains HEAD", path)
            on_trunk = ("+" not in ch.split()) or bool(rem.strip())
        if not on_trunk:
            log.append(("SKIP", path, "HEAD no longer on trunk or a pushed branch")); continue
        dirty, extra = inspect(path, repo)
        if dirty or extra:
            log.append(("SKIP", path, f"dirty={dirty[:3]} extra={extra[:3]}")); continue
        src = os.path.join(path, "smoke-screenshots/runs")  # REVIEW runs the NOISE regex hides
        if os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, f"{SALVAGE}/{name}-smoke-runs", dirs_exist_ok=True, symlinks=True)
        rc, out = sh(f"git worktree remove '{path}'", repo)
        if rc != 0:  # only noise remains (inspect passed), so force is safe
            rc, out = sh(f"git worktree remove --force '{path}'", repo)
        if rc != 0:
            log.append(("FAILED", path, out[:200])); continue
        note = ""
        if not branch.startswith("detached"):
            brc, bout = sh(f"git branch -d '{branch}'", repo)
            note = "branch deleted" if brc == 0 else "branch kept (-d refused)"
        log.append(("REMOVED", path, note))

    for s, p, n in log:
        print(f"{s}\t{p}\t{n}")
