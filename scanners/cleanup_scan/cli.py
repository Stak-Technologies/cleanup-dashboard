"""python3 -m cleanup_scan scan|start --category worktrees|branches|plans|tmux --config <f> --out <dir>"""
import argparse
import json
import sys

from . import jobs
from .config import DEFAULT_PATH


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cleanup_scan", description=__doc__)
    ap.add_argument("action", choices=["scan", "start"],
                    help="scan: run here and wait; start: run detached and return at once")
    ap.add_argument("--category", required=True, choices=sorted(jobs.SCANNERS))
    ap.add_argument("--config", default=str(DEFAULT_PATH))
    ap.add_argument("--out", required=True, help="cache folder the pane reads")
    a = ap.parse_args(argv)
    if a.action == "start":
        print(json.dumps(jobs.start(a.category, a.config, a.out)))
        return 0
    code = jobs.run_scan(a.category, a.config, a.out)
    print(json.dumps(json.loads(jobs.paths(a.out, a.category)["done"].read_text())))
    return code


if __name__ == "__main__":
    sys.exit(main())
