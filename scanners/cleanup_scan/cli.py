"""python3 -m cleanup_scan scan|start --category worktrees|branches|plans|tmux --config <f> --out <dir>
python3 -m cleanup_scan find-repos --root <dir> [--root <dir> ...]"""
import argparse
import json
import sys

from . import jobs
from .config import DEFAULT_PATH
from .worktrees import find_repos


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cleanup_scan", description=__doc__)
    ap.add_argument("action", choices=["scan", "start", "find-repos"],
                    help="scan: run here and wait; start: run detached and return at once; "
                         "find-repos: list repos with 2 or more worktrees under --root")
    ap.add_argument("--category", choices=sorted(jobs.SCANNERS))
    ap.add_argument("--config", default=str(DEFAULT_PATH))
    ap.add_argument("--out", help="cache folder the pane reads")
    ap.add_argument("--root", action="append", default=[])
    a = ap.parse_args(argv)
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
