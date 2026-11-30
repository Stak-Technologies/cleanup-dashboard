# When the pane says "prune": the proof

This is the single description of the rules; the code is `scanners/cleanup_scan/proof.py` (checks) and
`scanners/cleanup_scan/delete.py` (the delete). **Prune means proven, never guessed.** An item is prune only
when every check below passes; anything else is flag, with each unproven thing listed.

"Integration branches" are the repo's configured `integration_branches` (default `staging`, `main`), always
as the remote-tracking refs `origin/<branch>`, never local copies. Merged into some other branch (a plan or
feature branch) does not count.

**Fresh remote.** Before deleting, the repo is fetched (`git fetch --prune origin
'+refs/heads/*:refs/remotes/origin/*'`; the explicit refspec means a narrow `remote.origin.fetch` cannot leave
a stale `origin/staging`). If the fetch fails, every item in that repo is flag. Scans do not fetch; there an
`origin/<branch>` counts only if it equals the remote's live sha (`git ls-remote`).

## A worktree: checks A to F

**A. Committed work is upstream.** For the tip `T` (branch tip or detached HEAD), one of:
1. `T` is an ancestor of an integration branch `I`.
2. Patch-equivalence (`git cherry`) is never enough on its own: it ignores whitespace and merge commits. It
   needs check 3's tree test, so check 3 decides.
3. Merging `T` into `I` changes nothing: `git merge-tree --write-tree I T` exits 0 and gives `I`'s own
   tree (scratch objects go to a temporary object folder, not the repo).
4. A pull request with state MERGED, `headRefOid == T`, and its base an integration branch, from one
   `gh pr list --state all --limit 4000` per repo. If the list hits the limit, this check is unavailable.

Otherwise flag, listing each commit in `I..T` (sha, subject, files) for the closest `I`.

**B. Uncommitted tracked changes are upstream.** Any path with the assume-unchanged or skip-worktree bit is
flag (git hides edits to it). For every modified, staged, deleted or renamed path, **both** the index entry
and the file on disk must equal `I:<path>` (mode and blob); a deletion passes only if `I` lacks the path.
Unmerged entries are flag.

**C. Untracked files are upstream.** Every untracked file git does not ignore must equal `I:<path>`, whatever
its folder is called: the regenerable list does not apply to files git does not ignore.

**D. Ignored files are regenerable or have a surviving copy.** Ignored folders are walked file by file. A file
under a folder named in `PROOF_NOISE` passes:

`node_modules`, `.next`, `__pycache__`, `.gradle`, `.venv`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`

Names that sometimes hold hand-made files (`.claude`, `playwright`, `build`, `dist`, `.cache`,
`smoke-screenshots`, ...) are deliberately not on it. Any other ignored file needs a byte-identical copy at
the same path in another checkout of the repo that is not being deleted in the same batch; a copy counts only
if it is a regular file (not a symlink) whose real path is outside every item in the batch. More than 20,000 such
files (an Android `build/` folder, say) is flag "bulk local data" without comparing them one by one. A nested git
repository or submodule is flag. A symlink in the item passes (deleting a link leaves its target). A symlink
*into* the item from another checkout (top two folder levels of every checkout are looked at) is flag.

**E. Nothing is using it.** Paths are compared by real path, case-folded. No process has its working folder
inside (`lsof`), no tmux pane does, it is not the Claude session's folder, not the repo's main checkout, and
not locked with `git worktree lock`.

**F. Nothing is half-finished.** No merge, rebase, cherry-pick, revert or bisect in progress.

A worktree git still lists but whose folder or `.git` link is gone: only git's record of it goes (moved to the
backup folder, which is what `git worktree prune` would delete), and only if its index holds no staged
changes. The folder, if any, is left in place, and the branch is kept.

## A local branch with no worktree

Check A only. Never deletable: integration branches, the remote's default branch, any branch a checkout has
checked out. Remote branches are show-only.

## The delete itself

1. **Re-prove** at click time: fresh fetch, A to F, never the scan's cached result.
2. **Pin**: right before `git worktree remove`, HEAD must still be the proven `T` and the file inventory
   (`git status` records plus size, mtime and mode of every file the proof looked at) must be unchanged;
   otherwise SKIPPED. For a detached HEAD, `refs/cleanup-rescue/<T>` is written first.
3. **Recovery log**: repo, path, branch, `T` and the proofs are appended to `<state>/recovery.log` before
   acting.
4. **Flagged items**: one at a time, after the pane shows the unproven list and you type the item's name.
   First a backup in `<state>/backups/<date>/<item>/` (mode 0700): `commits.bundle` (a `git bundle` of the
   commits not on any integration branch) and `files.tar` (`worktree/<path>` for every unproven file,
   `index/<path>` for its staged version). Backups are purged after 30 days. Items failing E or F cannot be
   deleted even with a confirm. Restore: `git fetch <backup>/commits.bundle refs/heads/<b>:refs/heads/<b>`
   and `tar -xf <backup>/files.tar`.
5. **Worktree**: `git worktree remove`; `--force` only when git refuses for untracked or modified files and
   the pin, taken again, still matches what was proven (or backed up). Any other refusal is SKIPPED.
6. **Branch**: integration branches, the remote's default branch and branches checked out anywhere are kept;
   otherwise `git update-ref -d refs/heads/<b> <T>`, which git refuses if the branch moved. Never
   `git branch -D`.
7. **Plan folders**: always to the macOS Trash (`/usr/bin/trash`); top-level `*.md` never; a whole plan only
   when no recorded worktree exists, no tmux lane is live and no PR is open.
8. **tmux**: only when not attached and a fresh two-sample CPU check shows it idle; watchdog, then monitor,
   then lane; infrastructure sessions never.

## Known limits

- Commits that only a reflog keeps (amended or rebased-away versions) are not proven; removing a worktree
  drops its HEAD reflog.
- Symlinks into an item from outside the scanned checkouts, or deeper than two folder levels, are not seen
  (the data is still proven by B to D; a missed link means breakage, not loss).
- Files a process has open (as opposed to its working folder) are not checked.
