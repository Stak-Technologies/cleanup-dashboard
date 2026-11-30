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

**A. Committed work is upstream.** For the tip `T` (branch tip or detached HEAD), the checks are:
1. `T` is an ancestor of an integration branch `I`.
2. Patch-identical: no merge commit in `I..T`, `git cherry I T` prints no `+` line, and its `-` lines number
   exactly `git rev-list --count I..T`.
3. Merging `T` into `I` changes nothing: `git merge-tree --write-tree I T` exits 0 and gives `I`'s own
   tree (scratch objects go to a temporary object folder, not the repo).
4. A pull request with state MERGED, `headRefOid == T`, and its base an integration branch, from one
   `gh pr list --state all --limit 4000` per repo. If the list hits the limit, this check is unavailable.

Prune needs 1, or 4, or **2 and 3 together** (for the same `I`). Neither 2 nor 3 is enough alone: `git cherry`
ignores whitespace and merge commits, and a tree test passes for any zero-net branch (a commit and its revert,
an `-s ours` merge of a side branch) whose commits exist nowhere else. So a merge commit anywhere in `I..T` is
flag, and so is a squash-merged branch of several commits unless its merged PR is found (check 4). A prune by 2
and 3 also writes `refs/cleanup-rescue/<T>` before anything is deleted, so its commits stay reachable; if that
ref cannot be written the item is SKIPPED.

Otherwise flag, listing each commit in `I..T` (sha, subject, files) for the closest `I`.

**B. Uncommitted tracked changes are upstream.** Any path with the assume-unchanged or skip-worktree bit is
flag (git hides edits to it). For every modified, staged, deleted or renamed path, **both** the index entry
and the file on disk must equal `I:<path>` (mode and blob); a deletion passes only if `I` lacks the path.
Unmerged (conflict) entries are flag; a flagged delete backs up every stage of them.

**C. Untracked files are upstream.** Every untracked file git does not ignore must equal `I:<path>`, whatever
its folder is called: the regenerable list does not apply to files git does not ignore.

**D. Ignored files are regenerable or have a surviving copy.** Ignored folders are walked file by file. A file
under a folder named in `PROOF_NOISE` passes:

`node_modules`, `.next`, `__pycache__`, `.gradle`, `.venv`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`

Names that sometimes hold hand-made files (`.claude`, `playwright`, `build`, `dist`, `.cache`,
`smoke-screenshots`, ...) are deliberately not on it. Any other ignored file needs a byte-identical copy at
the same path in another checkout of the repo that is not being deleted in the same batch; a copy counts only
if it is a regular file (not a symlink) whose real path is outside every item in the batch. More than 20,000 such
files (an Android `build/` folder, say) is flag "bulk local data" without comparing them one by one, and such an
item cannot be deleted from the pane at all, even with a typed confirm: its files are not listed one by one, so
no backup of them can be promised. Delete it by hand if you are sure.

The whole item is walked once (noise folders included, links not followed) for any entry named `.git` below its
root, in any letter case (on a case-insensitive disk git hides `.GIT` and `.Git` too): a nested repository, a
submodule checkout, or a plain folder of that name. git itself never lists such entries, so `git status` cannot
see them. A folder `git status` lists on its own (`?? dir/`) is a repository to git and is flag as well. Each is flag, and each is part of the pin (below). A folder the walk
cannot read is flag too. A symlink in the item passes (deleting a link leaves its target). A symlink
*into* the item from another checkout (top two folder levels of every checkout are looked at) is flag.

**E. Nothing is using it.** Paths are compared by real path, case-folded. No process has its working folder
inside (`lsof`), no tmux pane does, it is not the Claude session's folder, not the repo's main checkout, and
not locked with `git worktree lock`. A probe that fails is never a pass: `lsof` missing or exiting non-zero, or
`tmux list-panes` failing for any reason but "no server running", is flag "could not check if in use". If tmux
is not installed at all, the tmux part passes and the proof line says so.

**F. Nothing is half-finished.** No merge, rebase, cherry-pick, revert or bisect in progress.

A worktree git still lists but whose folder or `.git` link is gone: only git's record of it goes (moved to the
backup folder, which is what `git worktree prune` would delete), and only if its index holds no staged
changes. The folder, if any, is left in place, and the branch is kept.

## A local branch with no worktree

Check A only. Never deletable: integration branches, the remote's default branch, any branch a checkout has
checked out, and any branch a worktree is rebasing or bisecting (git shows that worktree as detached; its
`rebase-merge/head-name`, `rebase-apply/head-name` or `BISECT_START` names the branch). Remote branches are
show-only.

## The delete itself

0. **One at a time per repo**: a delete holds an exclusive lock for its whole run on
   `cleanup-dashboard-remove.lock` in the common git folder of every repo it touches (and on
   a per-user lock under `~/Library/Application Support/cleanup-dashboard/locks/`, keyed by the plan root's real path, for plan folders), taken in sorted order. The lock is on the
   repo, not the state folder, so two deletes with different state folders still wait for each other. A second
   delete waits up to 30 seconds, then reports every item SKIPPED "another delete is running". (Two at once could
   each count the other's worktree as the surviving copy of the same file.) A state folder that cannot be made
   is SKIPPED for every item.
1. **Re-prove** at click time: fresh fetch, A to F, never the scan's cached result.
2. **Pin**: right before `git worktree remove`, HEAD must still be the proven `T` and the file inventory
   (`git status` records, every nested `.git`, plus size, mtime and mode of every file the proof looked at)
   must be unchanged, and every surviving copy that check D relied on must still be there and identical;
   otherwise SKIPPED. For a detached HEAD, and for a prune by checks 2 and 3, `refs/cleanup-rescue/<T>` is
   written first; if that write fails, SKIPPED.
3. **Recovery log**: repo, path, branch, `T` and the proofs are appended to `<state>/recovery.log` before
   acting.
4. **Flagged items**: one at a time, after the pane shows the unproven list and you type the item's name. The
   pane sends the unproven list it showed (and a digest of the whole list, which may be longer than the pane
   shows, and then says how many are not shown); each entry carries its content identity (blobs, or size and
   mtime for data files), so if the fresh proof finds anything not on that list, or a listed file has changed
   since, the item is SKIPPED "changed since you reviewed it". First a backup in `<state>/backups/<date>/<item>/` (mode 0700): `commits.bundle` (a `git bundle` of the
   commits not on any integration branch) and `files.tar` (`worktree/<path>` for every unproven file or folder,
   `index/<path>` for its staged version, `index/<path>~stage<N>` for each side of a conflict). The confirm
   dialog says which of these there will be, and says so when no files are backed up. Backups are purged after
   30 days. Items failing E or F, and "bulk local data", cannot be deleted even with a confirm. Restore: `git fetch <backup>/commits.bundle refs/heads/<b>:refs/heads/<b>`
   and `tar -xf <backup>/files.tar`.
5. **Worktree**: `git worktree remove`; `--force` only when git refuses for untracked or modified files and
   the pin, taken again, still matches what was proven (or backed up). Any other refusal is SKIPPED.
6. **Branch**: integration branches, the remote's default branch and branches checked out anywhere are kept;
   otherwise `git update-ref -d refs/heads/<b> <T>`, which git refuses if the branch moved. Never
   `git branch -D`.
7. **Plan folders**: always to the macOS Trash (`/usr/bin/trash`); top-level `*.md` never; a sub-folder only
   when no recorded worktree of the plan exists and none of its tmux lanes is live; a whole plan only when, in
   addition, no PR is open.
8. **tmux**: only when not attached and a fresh two-sample CPU check shows it idle; watchdog, then monitor,
   then lane; infrastructure sessions never.

## Known limits

- Commits that only a reflog keeps (amended or rebased-away versions) are not proven; removing a worktree
  drops its HEAD reflog.
- Symlinks into an item from outside the scanned checkouts, or deeper than two folder levels, are not seen
  (the data is still proven by B to D; a missed link means breakage, not loss).
- Files a process has open (as opposed to its working folder) are not checked.
