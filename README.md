# cleanup-dashboard

A Claude Code mod: a pane beside the chat that lists your git worktrees, plan folders, local and remote
branches and tmux sessions, with each one's size, age and a **prune / flag / keep** verdict. It deletes only
what it has *proven* safe to delete. Scans run in the background from a cache, so a
refresh with nothing changed takes seconds.

The worktree scan also writes one sentence about the work in each worktree: it sends the worktree's name,
branch, PR title and recent commit subjects to Claude Haiku through your own `claude` login. That uses model
tokens, once per new or changed worktree. The model is run with no tools, no MCP servers and no saved session. To turn it off, set `summary_command` to `["false"]`.

## Install

At the prompt of a terminal session:

```
/plugin install cleanup-dashboard --marketplace Stak-Technologies/cleanup-dashboard
```

From a shell: `claude plugin install cleanup-dashboard --marketplace Stak-Technologies/cleanup-dashboard`.
In the desktop app: click + next to the prompt box, then Plugins, Add marketplace with
`Stak-Technologies/cleanup-dashboard`, then Add plugin.

Needs macOS, `python3` 3.9 or newer and `git` 2.38 or newer. `gh` (signed in) and `tmux` are optional: without
`gh` the merged-PR proof is not available and says so; without `tmux` that tab is empty.

## Use

Type `/cleanup`. The pane opens and starts a scan per category. Open **Settings** to pick repos (type a path,
or let "Find repos" list folders with two or more worktrees), set the plan folder root, and switch categories
on or off. Settings are saved to `~/.config/cleanup-dashboard/config.json`; see
[docs/configuration.md](docs/configuration.md) for every key.

## What the verdicts mean

- **prune**: proven safe to delete. Every commit is already on `origin/staging` or `origin/main` (or merged
  into one of them by a pull request at exactly this tip), every changed or new file is identical there, and
  every other data file is either regenerable (`node_modules`, `.next`, `.venv`, ...) or has an identical
  copy in a checkout that stays. Nothing is running inside it. The row says which proof passed.
- **flag**: something is not proven. The row lists exactly what (a commit, a file, a process). A flagged
  item can still be deleted, one at a time: you see the list, type its name, and a backup is written first.
- **keep**: in use or recent: a branch checked out somewhere, an open pull request, a busy tmux session,
  a plan with a live worktree. No delete button.

"Probably throwaway" is never proof. The full rules are in [docs/safety.md](docs/safety.md).

## Deleting

- **Delete** on a safe row, **Review…** on a flagged one, or tick safe rows (**Check all** ticks every one in
  the tab) and press **Delete checked**. A flagged row never joins a batch.
- Every item is proven again right before it goes (after a fresh `git fetch`), and pinned: if its HEAD or
  any of its files changed since, it is skipped and left alone. The pane reports each item as removed or
  skipped with the reason.
- Branches are deleted only by compare-and-delete on the proven commit, never with `git branch -D`.
  Integration branches, the remote's default branch and any branch checked out somewhere are never deleted.
- Plan folders go to the macOS Trash (no space is freed until you empty it); the plan's top-level markdown
  is never removed. A whole plan goes only when no recorded worktree, live tmux lane or open PR is left.
- tmux sessions are killed only when nobody is attached and a fresh CPU sample shows them idle; a lane's
  watchdog and monitor go first. Infrastructure sessions you list in the config are never killed.
- Remote branches are show-only: the pane prints the `git push origin --delete` command for you to run.
- Every delete appends a line to `~/.cache/cleanup-dashboard/state/recovery.log` (repo, path, branch, the
  commit, the proof). Backups of flagged items are in `.../state/backups/<date>/` and are purged after 30 days.

## Development

`cd scanners && python3 -m pytest tests` (the scanners, proof and deletes, on throwaway repos in temp
folders) and `claude plugin test .` (the pane).

## License

MIT
