import { expect, test } from 'claude-code/testing'

import { checklist, describeUnproven, evidencePhrase, goodToKnow, proofSentence, reasonPhrase } from '../hooks/confirm'

// Strings as the scanners write them, taken from a real scan (home folder renamed).
const EVIDENCE: [string, string][] = [
  ['Tip is an ancestor of origin/staging', 'already merged into staging'],
  ['tip is an ancestor of origin/main', 'already merged into main'],
  ['PR #12 merged into staging at this exact tip', 'merged into staging by pull request #12'],
  ['every commit has an identical patch already on origin/staging', 'all changes are already in staging'],
  ['103 commits not on origin/staging', '103 commits not on staging'],
  ['Not on trunk: 117 commits ahead of trunk', '117 commits not on staging or main'],
  ['not on any integration branch', 'not merged into staging or main'],
  ['PR #1929 merged into ach-payments/main (not an integration branch)', 'pull request #1929 merged it into ach-payments/main, not into staging or main'],
  ['PR #1929 merged into ach-payments/main', 'pull request #1929 merged it into ach-payments/main, not into staging or main'],
  ['PR #7 merged from an older tip', 'pull request #7 merged an older version; commits were added since'],
  ['local-only, never pushed', 'never pushed: it exists only on this computer'],
  ['pushed', 'a copy is on the remote'],
  ['stale remote ref: origin no longer has this branch (git fetch --prune drops the ref)', 'the remote no longer has this branch; only a stale local record is left'],
  ['checked out in /Users/me/STAK/app/code/stak-app-ach-payments', 'in use: checked out in stak-app-ach-payments'],
  ['open PR #1933 (spanish-translation/main)', 'has an open pull request (#1933)'],
  ['open PR #1704', 'has an open pull request (#1704)'],
  ['touched 3d ago', 'worked on 3 days ago'],
  ['1 uncommitted', '1 unsaved edits'],
  ['2 unique ignored files', '2 files exist only here'],
  ['worktree still exists: /Users/me/Projects/pepper/code/pepper-intake-images', 'its worktree still exists (pepper-intake-images)'],
  ['tmux lane still running: lane-p3', 'its tmux session lane-p3 is still running'],
  ['open pull requests could not be checked', 'could not check for open pull requests'],
  ['no worktree, live lane or open PR remains', 'nothing is using it'],
  ['status done', 'marked done'],
  ['status: executing', 'it is not marked finished'],
  ['status (free text): draft — red-team reconciled', 'it is not marked finished'],
  ['no status recorded', 'no status recorded'],
  ['PAUSED 2026-11-29, checkpoint 12m old, idle', 'paused and saved; it can be resumed from its checkpoint'],
  ['mon of a lane that no longer exists', 'helper left over from a session that is gone'],
  ['dog of a lane that no longer exists', 'helper left over from a session that is gone'],
  ['idle Nonem with a checkpoint but no PAUSED marker', 'idle, has a checkpoint but was never marked paused'],
  ['idle, no checkpoint/PAUSED evidence: confirm with its owner', 'idle, with nothing saved: ending it loses whatever it was doing'],
  ['blocked on a question/permission prompt', 'waiting on a question nobody answered'],
  ['last block is USAGE-LIMIT', 'stopped at a usage limit'],
  ['last block is AUTH-FAIL', 'stopped at a sign-in failure'],
  ['a human is attached', 'someone has it open right now'],
  ['working (cpu +3.1s/5s, log 0m)', 'busy right now'],
  ['monitor/watchdog of live lane lane-p3 (prune only with its lane)', 'helper of the running session lane-p3'],
  ['shared ngrok agent (ngrok-up skill)', 'shared ngrok agent (ngrok-up skill)'],
  ['On trunk, but 1 uncommitted: M a.txt', 'On trunk, but 1 uncommitted: M a.txt'],
]

const PROOFS: [string, string][] = [
  ['A: tip e38397f8 is an ancestor of origin/staging', 'All commits are already on staging'],
  ['A: PR #12 was merged into staging at exactly this tip', 'Pull request #12 merged exactly this work into staging'],
  ['A: every commit of tip e38397f8 is patch-identical to one on origin/main and merging it changes nothing (content is already in origin/main); the commits are kept under refs/cleanup-rescue',
    'Every change is already in main, under different commit ids. The commits are also saved in the repo, so they can be brought back.'],
  ['B: no uncommitted changes to tracked files', 'No unsaved edits'],
  ['B: 2 changed tracked file(s), each identical in index and on disk to origin/staging or origin/main', '2 edited files, each identical to the copy on staging or main'],
  ['C: no untracked files', 'No new files that exist only here'],
  ['C: 3 untracked file(s), each identical to the file in origin/staging', '3 new files, each identical to the copy on staging'],
  ['D: 0 ignored data file(s) have identical copies in a checkout that stays; everything else ignored is regenerable (node_modules, .next, __pycache__, ...)',
    'Everything else in it can be rebuilt (node_modules, .next, caches)'],
  ['D: 4 ignored data file(s) have identical copies in a checkout that stays; everything else ignored is regenerable (node_modules, .next, __pycache__, ...)',
    '4 local files (like .env) have identical copies in a folder that stays; the rest can be rebuilt'],
  ['E: no process, tmux pane or session works inside it; not the main checkout; not locked', 'Nothing is running in it or using it'],
  ['E: no process, tmux pane or session works inside it; not the main checkout; not locked; lsof skipped one mount', 'Nothing is running in it or using it; lsof skipped one mount'],
  ['F: no merge, rebase, cherry-pick, revert or bisect in progress', 'No half-finished merge or rebase'],
  ['G: a proof line nobody has seen', 'G: a proof line nobody has seen'],
]

const UNPROVEN: [Record<string, unknown>, string][] = [
  [{ check: 'A', sha: '888d8d2f10ce9e4760aba29c009df4ddc208d52d', subject: 'test: allowlist the change-order link gate', reason: 'commit not on origin/staging' }, '888d8d2f test: allowlist the change-order link gate: commit not on staging'],
  [{ check: 'D', path: '.eslintcache', reason: 'unique data file: no identical copy in a checkout that stays' }, '.eslintcache: the only copy'],
  [{ check: 'C', path: 'notes.txt', reason: 'untracked file not in origin/staging or origin/main' }, 'notes.txt: new, never saved to git'],
  [{ check: 'B', path: 'a.ts', reason: 'changed; working copy not the same as origin/staging or origin/main' }, 'a.ts: edited, the edits are not on staging or main'],
  [{ check: 'B', path: 'b.ts', reason: 'unmerged (conflict) entry' }, 'b.ts: unresolved merge conflict'],
  [{ check: 'B', path: 'c.ts', reason: 'skip-worktree bit set: git hides edits to it' }, 'c.ts: git is told to ignore edits to it'],
  [{ check: 'D', path: 'vendor/x', reason: 'submodule: its own repo' }, 'vendor/x: a separate repo inside this one'],
  [{ check: 'D', path: 'nested', reason: 'nested git repository (or a folder named .git)' }, 'nested: a separate repo inside this one'],
  [{ check: 'D', path: 'locked', reason: 'folder could not be read' }, 'locked: could not be read'],
  [{ check: 'E', reason: "this is the repo's main checkout" }, "This is the repo's main folder"],
  [{ check: 'E', reason: 'locked with git worktree lock: in use by CI' }, 'It is locked against removal: in use by CI'],
  [{ check: 'E', reason: 'in use: tmux pane %3 has its working folder inside' }, 'In use: tmux pane %3 is working inside it'],
  [{ check: 'E', reason: 'could not check if in use: lsof exited 1' }, 'Could not check whether it is in use: lsof exited 1'],
  [{ check: 'E', reason: 'not a worktree of a configured repo' }, 'Its repo is not listed in Settings, so nothing could be checked'],
  [{ check: 'E', reason: 'not in a configured repo' }, 'Its repo is not listed in Settings, so nothing could be checked'],
  [{ check: 'F', reason: 'an operation is in progress (rebase)' }, 'A rebase is half-finished'],
  [{ check: 'F', reason: 'git cannot read this worktree' }, 'Git cannot read this folder'],
  [{ check: 'D', hard: true, reason: 'bulk local data: 20001 ignored files outside the regenerable list, too many to compare or back up one by one; delete it by hand if you are sure' },
    '20,001 local data files exist only here: too many to back up'],
  [{ check: 'D', path: '/Users/me/code/other/link', reason: 'another checkout has a symlink into this one' }, 'Another worktree links into this folder: /Users/me/code/other/link'],
  [{ check: 'A', reason: 'merged PRs could not be checked (gh: not logged in)' }, 'Could not check pull requests: gh: not logged in'],
  [{ check: 'A', reason: 'the PR list hit its 4000-row limit, so merged PRs could not be checked' }, 'Too many pull requests to check them all'],
  [{ check: 'A', reason: 'tip 888d8d2f is not on origin/staging' }, 'Its latest commit is not on staging'],
  [{ check: 'A', reason: 'branch not found' }, 'The branch no longer exists. Refresh.'],
  [{ check: 'B', reason: 'its index holds staged changes' }, 'It has staged changes'],
  [{ check: 'fetch', reason: 'git fetch timed out after 60s' }, 'Could not reach the remote to check: git fetch timed out after 60s'],
  [{ check: 'B', reason: 'git status failed: something new' }, 'git status failed: something new'],
]

test('every scanner string has its plain wording, and an unknown string comes back unchanged', async () => {
  for (const [part, phrase] of EVIDENCE) expect([part, evidencePhrase(part)]).toEqual([part, phrase])
  for (const [line, sentence] of PROOFS) expect([line, proofSentence(line)]).toEqual([line, sentence])
  for (const [u, sentence] of UNPROVEN) expect([u.reason, describeUnproven(u as any)]).toEqual([u.reason, sentence])
})

const commit = (n: number) => ({ check: 'A', sha: `${n}`.padStart(40, 'c'), subject: `subject ${n}`, files: [], reason: 'commit not on origin/staging' })
const SAFE_PROOFS = PROOFS.slice(0, 1).concat(PROOFS.slice(3, 4), PROOFS.slice(5, 6), PROOFS.slice(7, 8), PROOFS.slice(9, 10), PROOFS.slice(11, 12)).map(([line]) => line)
const flagProof = (unproven: unknown[], extra: Record<string, unknown> = {}) => ({ verdict: 'flag', proofs: SAFE_PROOFS.slice(1), unproven, unproven_count: unproven.length, ...extra })
const scanRow = (category: string, verdict: string, evidence: string, facts: Record<string, unknown> = {}) =>
  ({ id: `${category}:x`, category, repo: '/Users/me/code/stak-app', name: 'x', path: '/Users/me/code/x', branch: 'b', head: 'h', size_kb: 1, mtime: 1, verdict, evidence, facts }) as any

test('line 2 of each sample row reads as the spec says', async () => {
  const cases: [any, string][] = [
    [scanRow('worktrees', 'prune', 'Tip is an ancestor of origin/staging; clean; no unique ignored files.', { proof: { verdict: 'prune', proofs: SAFE_PROOFS, unproven: [], unproven_count: 0, file_count: 0 } }),
      'all work is on staging, nothing unsaved'],
    [scanRow('local_branches', 'prune', 'tip is an ancestor of origin/staging', { proof: { verdict: 'prune', proofs: ['A: tip ff7ba48f is an ancestor of origin/staging'], unproven: [], unproven_count: 0 } }),
      'already merged into staging'],
    [scanRow('worktrees', 'flag', 'Not on trunk: 117 commits ahead of trunk; pushed; PR #1929 merged into ach-payments/main.',
      { proof: flagProof(Array.from({ length: 50 }, (_, n) => commit(n)), { unproven_count: 17_498, file_count: 17_381 }) }),
      '117 commits not on staging, 17,381 unsaved files'],
    [scanRow('local_branches', 'flag', '7 commits not on origin/staging; local-only, never pushed', { proof: flagProof(Array.from({ length: 8 }, (_, n) => commit(n))) }),
      '8 commits not on staging, never pushed'],
    [scanRow('worktrees', 'flag', 'x', { proof: flagProof([commit(1), commit(2), { check: 'D', path: 'a.db', reason: 'unique data file' },
      { check: 'E', reason: 'in use: tmux pane %3 has its working folder inside' }], { commit_count: 2, file_count: 1 }) }),
      'in use: tmux pane %3 is working inside it, 2 commits not on staging +1 more reason'],
    [scanRow('worktrees', 'keep', 'Not on trunk: 4 commits ahead of trunk; local-only, never pushed; touched 3d ago.', { proof: flagProof([commit(1)]) }), 'worked on 3 days ago'],
    [scanRow('local_branches', 'keep', 'checked out in /Users/me/STAK/app/code/stak-app-ach-payments'), 'in use: checked out in stak-app-ach-payments'],
    [scanRow('remote_branches', 'flag', '103 commits not on origin/staging; PR #1929 merged into ach-payments/main (not an integration branch)'),
      '103 commits not on staging, pull request #1929 merged it into ach-payments/main, not into staging or main'],
    [scanRow('remote_branches', 'keep', '4 commits not on origin/staging; open PR #1704'), 'has an open pull request (#1704)'],
    [scanRow('plans', 'flag', 'no worktree, live lane or open PR remains; status (free text): draft — red-team reconciled; OQ-7..OQ-10 answered 2026-09-14',
      { gate: { allowed: true, blockers: [], hints: ['status (free text): draft — red-team reconciled; OQ-7..OQ-10 answered 2026-09-14'] } }),
      'nothing is using it, but it is not marked finished'],
    [scanRow('plans', 'keep', 'open PR #1933 (spanish-translation/main); open PR #1560 (spanish-translation/main); open PR #27 (spanish-translation/main)',
      { gate: { allowed: false, blockers: ['open PR #1933 (spanish-translation/main)', 'open PR #1560 (spanish-translation/main)', 'open PR #27 (spanish-translation/main)'], hints: [] } }),
      'has an open pull request (#1933) +2 more reasons'],
    [scanRow('tmux', 'flag', 'idle Nonem with a checkpoint but no PAUSED marker'), 'idle, has a checkpoint but was never marked paused'],
    [scanRow('tmux', 'keep', 'shared ngrok agent (ngrok-up skill); tunnels read from :4040'), 'shared ngrok agent (ngrok-up skill), tunnels read from :4040'],
    [scanRow('tmux', 'flag', 'one; two; three; four'), 'one, two +2 more reasons'],
  ]
  for (const [row, phrase] of cases) expect([row.evidence, reasonPhrase(row)]).toEqual([row.evidence, phrase])
})

test('the checklist never drops an entry: groups cap at 3 and other lines at 6, each ending in +n more', async () => {
  const unproven = [
    ...Array.from({ length: 20 }, (_, n) => commit(n)),
    ...Array.from({ length: 10 }, (_, n) => ({ check: 'D', path: `f${n}.db`, reason: 'unique data file: no identical copy in a checkout that stays' })),
    ...Array.from({ length: 9 }, (_, n) => ({ check: 'A', reason: `note ${n}` })),
  ]
  const lines = checklist(scanRow('worktrees', 'flag', 'x', { proof: flagProof(unproven, { unproven_count: 45, file_count: 10, commit_count: 20 }) }))
  const lost = lines.filter(l => l.glyph === '✗')
  expect(lost[0]).toEqual({ glyph: '✗', text: '20 commits are not on staging', sub: ['subject 0', 'subject 1', 'subject 2', '+17 more'] })
  expect(lost[1]).toEqual({ glyph: '✗', text: '10 files here are not saved anywhere else', sub: ['f0.db: the only copy', 'f1.db: the only copy', 'f2.db: the only copy', '+7 more'] })
  expect(lost.slice(2).map(l => l.text)).toEqual(['note 0', 'note 1', 'note 2', 'note 3', 'note 4', 'note 5', '+9 more'])
  expect(20 + 10 + 6 + 9).toBe(45)
  expect(lines.filter(l => l.glyph === '✓').map(l => l.text)).toEqual(['No unsaved edits', 'No new files that exist only here', 'Everything else in it can be rebuilt (node_modules, .next, caches)',
    'Nothing is running in it or using it', 'No half-finished merge or rebase'])
})

test('long subjects are clipped in code, a capped list with no files says so, and blockers say they cannot be deleted here', async () => {
  const long = { ...commit(1), subject: 's'.repeat(200) }
  const lines = checklist(scanRow('worktrees', 'flag', 'x', { proof: flagProof([long, { check: 'F', reason: 'an operation is in progress (merge)' }], { unproven_count: 500, file_count: 498 }) }))
  expect(lines[0]!.sub![0]!.length).toBe(80)
  expect(lines[1]).toEqual({ glyph: '✗', text: '498 files here are not saved anywhere else', sub: ['The list is too long to show here.'] })
  expect(lines[2]).toEqual({ glyph: '✗', text: 'A merge is half-finished (cannot be deleted from here)' })
})

test('a flagged worktree knows its evidence; a plan reads its gate; other rows take the evidence glyph by verdict', async () => {
  const row = scanRow('worktrees', 'flag', 'Not on trunk: 117 commits ahead of trunk; pushed; PR #1929 merged into ach-payments/main.', { proof: flagProof([commit(1)]) })
  expect(goodToKnow(row)).toEqual(['A copy is on the remote', 'Pull request #1929 merged it into ach-payments/main, not into staging or main'])
  const plan = scanRow('plans', 'keep', 'x', { gate: { allowed: false, blockers: ['worktree still exists: /Users/me/w', 'tmux lane still running: p3', 'open PR #5 (p/main)', 'something new'], hints: ['status (free text): EXECUTING'] } })
  expect(checklist(plan)).toEqual([
    { glyph: '✗', text: 'Its worktree still exists: ~/w' },
    { glyph: '✗', text: 'Its tmux session p3 is still running' },
    { glyph: '✗', text: 'Open pull request #5 (p/main)' },
    { glyph: '✗', text: 'something new' },
    { glyph: '!', text: 'Not marked finished. Status note: "EXECUTING"' },
  ])
  const done = scanRow('plans', 'prune', 'status done; no worktree, live lane or open PR remains', { gate: { allowed: true, blockers: [], hints: ['status: done'] } })
  expect(checklist(done).map(l => `${l.glyph} ${l.text}`)).toEqual(['✓ No worktree of this plan is left', '✓ None of its tmux sessions is running', '✓ No open pull request', '✓ Marked done'])
  expect(reasonPhrase(done)).toBe('marked done, nothing is using it')
  expect(checklist(scanRow('tmux', 'orphan', 'mon of a lane that no longer exists'))).toEqual([{ glyph: '✓', text: 'Helper left over from a session that is gone' }])
  expect(checklist(scanRow('remote_branches', 'keep', '4 commits not on origin/staging; open PR #1704')).map(l => l.glyph)).toEqual(['•', '•'])
})
