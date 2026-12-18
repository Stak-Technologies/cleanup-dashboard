"""python3 -m cleanup_scan scan|start --category worktrees|branches|plans|tmux --config <f> --out <dir>
python3 -m cleanup_scan find-repos --root <dir> [--root <dir> ...]
python3 -m cleanup_scan remove --config <f> --items <json file, or - for stdin> [--out <dir>] [--state <dir>]"""
import argparse
import json
import sys

from . import delete, jobs
from .config import DEFAULT_PATH, load_config
from .worktrees import find_repos


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cleanup_scan", description=__doc__)
    ap.add_argument("action", choices=["scan", "start", "find-repos", "remove"],
                    help="scan: run here and wait; start: run detached and return at once; "
                         "find-repos: list repos with 2 or more worktrees under --root; "
                         "remove: re-prove and delete the given items, print one result per item")
    ap.add_argument("--category", choices=sorted(jobs.SCANNERS))
    ap.add_argument("--config", default=str(DEFAULT_PATH))
    ap.add_argument("--out", help="cache folder the pane reads")
    ap.add_argument("--root", action="append", default=[])
    ap.add_argument("--items", help="remove: JSON list of scan rows (id, category, path/repo/branch/name, confirm)")
    ap.add_argument("--state", help="remove: folder for recovery.log and backups (default: config state_dir)")
    ap.add_argument("--session-cwd", help="remove: the Claude session's folder, never deleted")
    a = ap.parse_args(argv)
    if a.action == "remove":
        if not a.items:
            ap.error("remove needs --items")
        config = load_config(a.config)
        items = json.loads(sys.stdin.read() if a.items == "-" else open(a.items).read())
        out = a.out or str(jobs.Path(a.config).parent / "cache")
        state = a.state or config["state_dir"]
        print(json.dumps({"results": delete.remove(config, items, out, state, a.session_cwd)}))
        return 0
    if a.action == "find-repos":
        print(json.dumps(find_repos(a.root)))
        return 0
    if not a.category or not a.out:
        ap.error(f"{a.action} needs --category and --out")
    if a.action == "start":
        print(json.dumps(jobs.start(a.category, a.config, a.out)))
        return 0
    code = jobs.run_scan(a.category, a.config, a.out)
    print(json.dumps(json.loads(jobs.paths(a.out, a.category)["done"].read_text())))
    return code


if __name__ == "__main__":
    sys.exit(main())
