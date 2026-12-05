# Configuration

The pane writes `~/.config/cleanup-dashboard/config.json` from its Settings view; you can also edit it by hand.
Every key is optional. An unknown key is an error that names it.

| Key | Default | Meaning |
| --- | --- | --- |
| `repos` | `[]` | Canonical checkouts to scan: a path, or `{"path": ..., "integration_branches": [...]}` |
| `integration_branches` | `["staging", "main"]` | Branches whose `origin/` copy counts as "upstream" for every repo without its own list |
| `plan_root` | none | Folder whose sub-folders are plan folders (the Plans tab) |
| `categories` | all on | `worktrees`, `plans`, `local_branches`, `remote_branches`, `tmux`: `true` or `false` |
| `noise.extra` | `[]` | Extra regexes for the scan's legacy evidence text only. They never affect the delete proof |
| `gh_command` | `["gh"]` | How to run the GitHub CLI |
| `summary_command` | `["claude", "-p", "--model", "haiku"]` | Writes the one-sentence work summary for each worktree (always run with no tools, no MCP and no saved session); `[]` or `["false"]` turns it off |
| `tmux.infra` | `{}` | `{"session-name": "why it stays"}`: sessions never offered for deletion |
| `tmux.lane_state_dir`, `tmux.lane_sh`, `tmux.checkpoint_dir` | none | Where a lane launcher keeps state, its script, and session checkpoints (optional) |
| `tmux.sample_secs` | `20` | CPU sample window for "is this session busy"; the delete takes a fresh sample of this length |
| `tmux.idle_min` | `120` | Minutes without log output before a lane counts as idle |
| `scan_deadline_secs` | `1800` | A background scan stops after this long and says so |
| `state_dir` | `~/.cache/cleanup-dashboard/state` | `recovery.log` and flagged-item backups |

Example:

```json
{
  "repos": ["~/code/app", {"path": "~/code/api", "integration_branches": ["main"]}],
  "plan_root": "~/plans",
  "tmux": {"infra": {"dev-server": "shared dev stack"}}
}
```

Scan output and caches live in `~/.cache/cleanup-dashboard/` and can be deleted at any time; the next scan
rebuilds them.
