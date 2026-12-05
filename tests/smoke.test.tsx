import { expect, test } from 'claude-code/testing'

import { CONFIG, PANE, host, row, scanFiles } from './harness'

// One assertion block per smoke-checklist item the pane can answer without a live app; ids are the checklist's.

const REPO = '/home/u/code/app'
const proof = (verdict: 'prune' | 'flag', unproven: any[] = []) => ({ proof: { verdict,
  proofs: verdict === 'prune' ? ['A: tip 177f5feb is an ancestor of origin/main', 'B: no uncommitted changes to tracked files'] : [],
  unproven, unproven_count: unproven.length, file_count: unproven.filter(u => u.path).length, digest: `digest-${unproven.length}` } })
const at = (r: any, extra: Record<string, unknown>) => ({ ...r, ...extra })
// Unproven entries as the scanner writes them for an untracked file and for a commit made with `commit-tree -m smoke`.
const NOTES = { check: 'C', path: 'notes.txt', reason: 'untracked file not in origin/main' }
const SMOKE_COMMIT = { check: 'A', sha: 'abcdef1234567890abcdef1234567890abcdef12', subject: 'smoke', files: [], reason: 'commit not on origin/main' }

const ITEMS = {
  worktrees: [
    at(row('worktrees', 'app-merged', 'prune', 2048, 'Tip is an ancestor of origin/main; clean; no unique ignored files.', REPO), { branch: 'feat/merged', path: '/home/u/code/app-merged', facts: { ...proof('prune'), last_commit: 'Add ledger return handling' } }),
    at(row('worktrees', 'app-notes', 'prune', 4096, 'Tip is an ancestor of origin/main; clean; no unique ignored files.', REPO), { path: '/home/u/code/app-notes', facts: proof('flag', [NOTES]) }),
    at(row('worktrees', 'app-kept', 'keep', 1024, 'touched 3d ago', REPO), { branch: 'feat/live', path: '/home/u/code/app-kept' }),
  ],
  branches: [
    at(row('local_branches', 'smoke-throwaway', 'prune', 0, 'tip is an ancestor of origin/main', REPO), { facts: proof('prune') }),
    at(row('local_branches', 'smoke-unmerged', 'flag', 0, '1 commits not on origin/main; local-only, never pushed', REPO), { facts: proof('flag', [SMOKE_COMMIT]) }),
    row('remote_branches', 'f/merged', 'prune', 0, 'tip is an ancestor of origin/main', REPO),
    row('remote_branches', 'f/open', 'keep', 0, '4 commits not on origin/main; open PR #7', REPO),
  ],
  plans: [
    at(row('plans', 'zz-smoke-cleanup', 'flag', 5124, 'no worktree, live lane or open PR remains; no status recorded', null), { path: '/home/u/plans/zz-smoke-cleanup',
      facts: { gate: { allowed: true, blockers: [], hints: ['no status recorded'] }, largest: [{ path: 'sessions', size_kb: 5120 }, { path: 'sessions/bulk', size_kb: 5120 }, { path: 'README.md', size_kb: 4 }] } }),
  ],
  tmux: [
    row('tmux', 'ngrok-agent', 'keep', 20_480, 'shared ngrok agent (ngrok-up skill); tunnels read from :4040', null),
    row('tmux', 'web-gateway', 'keep', 10_240, 'shared webhook gateway (dev-up skill)', null),
    row('tmux', 'zz-smoke-busy', 'keep', 2048, 'working (cpu +2.82s/3s, log Nonem)', null),
    row('tmux', 'zz-smoke-idle', 'flag', 1024, 'idle, no checkpoint/PAUSED evidence: confirm with its owner', null),
  ],
}
const TWO_REPOS = { settings: { repos: [{ path: REPO, integrationBranches: ['main'] }, { path: '/home/u/Projects/machine-load', integrationBranches: ['main'] }], planRoot: '/home/u/plans', searchRoots: [],
  categories: { worktrees: true, plans: true, local_branches: true, remote_branches: true, tmux: true } } }

async function open($: any, on: any, items: Record<string, unknown[]> = ITEMS, store: Record<string, unknown> = TWO_REPOS, found: string[] = []) {
  const calls: any[][] = []
  const files = { ...scanFiles(items), [CONFIG]: JSON.stringify({ repos: [REPO] }) }
  const { runs, saved } = host(on, files, found, store, sent => {
    calls.push(sent)
    return sent.map(i => ({ id: i.id, status: 'REMOVED', reason: 'flagged, deleted after confirm; backup kept 30 days' }))
  })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  const reply = await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  return { ui, runs, saved, files, calls, reply }
}

const buttons = async (ui: any) => await ui.findAll({ type: 'Button' } as any)
const keys = async (ui: any) => (await buttons(ui)).map((b: any) => String(b.props.key ?? ''))
const texts = async (ui: any) => (await ui.findAll({ type: 'Text' } as any)).map((t: any) => t.text as string)

test('p1-open-0: /cleanup opens the pane with a tab per category; a tab counts only its safe rows and Remote branches never has a count', async ($, on) => {
  const { ui, reply } = await open($, on)
  expect((reply as any).text).toBe('Cleanup pane opened; scans refresh in the background.')
  const tabs = (await buttons(ui)).filter((b: any) => String(b.props.key).startsWith('tab-')).map((b: any) => b.props.label)
  expect(tabs).toEqual(['Worktrees · 1 safe', 'Plan folders', 'Local branches · 1 safe', 'Remote branches', 'tmux'])
  await ui.unmount()
})

test('p1-open-1: before a scan has written anything the list says it is scanning, and a scan with no total yet shows 0/?', async ($, on) => {
  const files: Record<string, string> = { [CONFIG]: JSON.stringify({ repos: [REPO] }) }
  files['/home/u/.cache/cleanup-dashboard/plans.progress.json'] = JSON.stringify({ n: 0, m: 0, updated_at: 1, started_at: 1, deadline_at: 9e12, pid: 1 })
  host(on, files)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  expect(await texts(ui)).toContain('not scanned yet')
  expect(await texts(ui)).toContain('Scanning… items appear when it finishes.')
  expect(await texts(ui)).not.toContain('Nothing here.')
  await ui.press({ key: 'tab-plans' } as any)
  expect(await texts(ui)).toContain('scanning 0/?')
  expect(await texts(ui)).toContain('Scanning… items appear when it finishes.')
  await ui.unmount()
})

test('p1-rows-0: a row shows its verdict in the verdict color, its name, size and age, and the reason on the same line', async ($, on) => {
  const { ui } = await open($, on)
  const label = async (text: string) => (await ui.findAll({ type: 'Text', text } as any)).find((t: any) => t.text === text)
  expect((await label('✓ Safe to delete'))?.props.color).toBe('success')
  expect((await ui.find({ type: 'Button', key: 'toggle-worktrees:app-merged' } as any))?.text).toContain('app-merged')
  expect(await ui.find({ type: 'Text', text: /^✓ Safe to delete · all work is on main, nothing unsaved · 2 MB · changed \d+\w ago$/ })).toBeDefined()
  expect(await texts(ui)).toContain('· app')
  expect(await texts(ui)).toContain('Branch: feat/merged · Last commit: Add ledger return handling')
  await ui.press({ key: 'toggle-worktrees:app-merged' } as any)
  expect(await texts(ui)).toContain('Branch: feat/merged')
  expect(await texts(ui)).toContain('Last commit: Add ledger return handling')
  expect(await texts(ui)).not.toContain('Branch: feat/merged · Last commit: Add ledger return handling')
  await ui.press({ key: 'filter-flag' } as any)
  expect((await label('! Check first'))?.props.color).toBe('warning')
  expect(await ui.find({ type: 'Text', text: /^! Check first · 1 unsaved file · 4 MB · changed \d+\w ago$/ })).toBeDefined()
  await ui.press({ key: 'filter-keep' } as any)
  expect(await label('– Keep')).toBeDefined()
  expect((await label('– Keep'))?.props.color).toBeUndefined()
  expect(await texts(ui)).toContain('– Keep · worked on 3 days ago · 1 MB')
  await ui.press({ key: 'tab-local_branches' } as any)
  expect(await texts(ui)).toContain('· app')
  await ui.unmount()
})

test('p1-rows-1, p2-br-1: an opened Check first row names what is not saved (the commit subject, the file path) and offers Review, not Delete', async ($, on) => {
  const { ui } = await open($, on)
  await ui.press({ key: 'filter-flag' } as any)
  await ui.press({ key: 'toggle-worktrees:app-notes' } as any)
  expect(await texts(ui)).toContain('Not proven safe: what would be lost')
  expect(await ui.find({ type: 'Text', text: /^✗ 1 file here is not saved anywhere else$/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /· notes\.txt: new, never saved to git$/ })).toBeDefined()
  await ui.press({ key: 'tab-local_branches' } as any)
  await ui.press({ key: 'filter-flag' } as any)
  expect(await ui.find({ type: 'Text', text: /^! Check first · 1 commit not on main, never pushed/ })).toBeDefined()
  expect((await ui.find({ type: 'Button', key: 'delete-local_branches:smoke-unmerged' } as any))?.text).toBe('Review…')
  await ui.press({ key: 'toggle-local_branches:smoke-unmerged' } as any)
  expect(await ui.find({ type: 'Text', text: /^✗ 1 commit is not on main$/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /· smoke$/ })).toBeDefined()
  await ui.unmount()
})

test('p1-rows-2, p2-plans-0: an opened plan lists its biggest folders with sizes and a trash button each; a .md entry gets none', async ($, on) => {
  const { ui } = await open($, on)
  await ui.press({ key: 'tab-plans' } as any)
  expect((await keys(ui)).filter((k: string) => k.startsWith('trash-'))).toEqual([])
  await ui.press({ key: 'toggle-plans:zz-smoke-cleanup' } as any)
  expect(await texts(ui)).toContain('Biggest folders inside')
  expect(await texts(ui)).toContain('🗑️ moves a folder and everything in it to the macOS Trash. The plan and its notes stay.')
  for (const name of ['README.md', 'sessions', '  bulk']) expect(await texts(ui)).toContain(name)
  expect((await texts(ui)).filter(t => t === '5 MB').length).toBe(2)
  expect((await keys(ui)).filter((k: string) => k.startsWith('trash-'))).toEqual(['trash-plans:zz-smoke-cleanup/sessions', 'trash-plans:zz-smoke-cleanup/sessions/bulk'])
  await ui.unmount()
})

test('p1-rows-3: a merged remote branch reads Merged, has no delete or checkbox, and its opened row gives the push --delete command; a kept one gives none', async ($, on) => {
  const { ui } = await open($, on)
  await ui.press({ key: 'tab-remote_branches' } as any)
  expect((await keys(ui)).some((k: string) => k.startsWith('delete') || k.startsWith('check'))).toBe(false)
  expect(await ui.find({ type: 'Text', text: /^• Merged · already merged into main/ })).toBeDefined()
  await ui.press({ key: 'toggle-remote_branches:f/merged' } as any)
  expect(await texts(ui)).toContain(`git -C ${REPO} push origin --delete f/merged`)
  await ui.press({ key: 'filter-keep' } as any)
  await ui.press({ key: 'toggle-remote_branches:f/open' } as any)
  expect(await texts(ui)).toContain('A branch on the remote (origin) of app.')
  expect(await ui.find({ type: 'Text', text: /push origin --delete/ })).toBeUndefined()
  await ui.unmount()
})

test('p1-rows-4, p2-tmux-1: shared infra sessions and a busy session sit under Keep with no way to end them; an idle one is Check first with Review', async ($, on) => {
  const { ui } = await open($, on)
  await ui.press({ key: 'tab-tmux' } as any)
  const rows = async () => (await keys(ui)).filter((k: string) => k.startsWith('toggle-')).map((k: string) => k.slice('toggle-tmux:'.length))
  expect(await ui.find({ type: 'Button', key: 'filter-prune' } as any)).toBeUndefined()
  expect(await rows()).toEqual(['zz-smoke-idle'])
  expect((await ui.find({ type: 'Button', key: 'delete-tmux:zz-smoke-idle' } as any))?.text).toBe('Review…')
  expect(await ui.find({ type: 'Text', text: /^! Check first · idle, with nothing saved: ending it loses whatever it was doing/ })).toBeDefined()
  await ui.press({ key: 'filter-keep' } as any)
  expect((await rows()).sort()).toEqual(['ngrok-agent', 'web-gateway', 'zz-smoke-busy'])
  expect((await keys(ui)).some((k: string) => k.startsWith('delete-') || k.startsWith('check'))).toBe(false)
  expect((await texts(ui)).filter(t => t === 'kept').length).toBe(3)
  expect(await ui.find({ type: 'Text', text: /^– Keep · busy right now/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /^– Keep · shared ngrok agent/ })).toBeDefined()
  await ui.unmount()
})

test('p1-settings-0: each repo in Settings is a gray chip holding its path and a × button', async ($, on) => {
  const { ui } = await open($, on)
  await ui.press({ key: 'open-settings' } as any)
  const chips = (await ui.findAll({ type: 'Box' } as any)).filter((b: any) => b.props.backgroundColor === 'gray')
  expect(chips.map((c: any) => c.text)).toEqual(['~/code/app×', '~/Projects/machine-load×'])
  const removers = (await buttons(ui)).filter((b: any) => b.props.label === '×').map((b: any) => b.props.key)
  expect(removers).toEqual([`x-${REPO}`, 'x-/home/u/Projects/machine-load'])
  await ui.unmount()
})

const chipLabels = async (ui: any) => (await ui.findAll({ type: 'Box' } as any)).filter((b: any) => b.props.backgroundColor === 'gray').map((c: any) => c.text.replace(/×$/, ''))

test('p1-settings-1: a repo removed with × is still gone after Done and reopening Settings; adding it by path brings the chip back', async ($, on) => {
  const { ui, saved } = await open($, on)
  await ui.press({ key: 'open-settings' } as any)
  await ui.press({ key: 'x-/home/u/Projects/machine-load' } as any)
  await ui.press({ key: 'close-settings' } as any)
  await ui.press({ key: 'open-settings' } as any)
  expect(await chipLabels(ui)).toEqual(['~/code/app'])
  expect((saved.settings as any).repos.map((r: any) => r.path)).toEqual([REPO])
  await ui.input({ key: 'manual-repo', text: '~/Projects/machine-load' } as any)
  expect(await chipLabels(ui)).toEqual(['~/code/app', '~/Projects/machine-load'])
  await ui.unmount()
})

test('p1-settings-2: Find repos searches the folder given, expanding ~; a repo already a chip is not offered again and a pick becomes one chip', async ($, on) => {
  const { ui, runs, saved } = await open($, on, ITEMS, TWO_REPOS, [REPO, '/home/u/Projects/other'])
  await ui.press({ key: 'open-settings' } as any)
  await ui.input({ key: 'search-roots', text: '~/Projects' } as any)
  await ui.press({ key: 'find-repos' } as any)
  const call = runs.find(argv => argv.includes('find-repos'))!
  expect(call.slice(call.indexOf('find-repos'))).toEqual(['find-repos', '--root', '/home/u/Projects'])
  expect(await texts(ui)).toContain('2 repos with 2 or more worktrees')
  const offered = async () => ((await ui.find({ type: 'Select', key: 'pick-repo' } as any))?.props.options as { value: string }[] | undefined)?.map(o => o.value)
  expect(await offered()).toEqual(['/home/u/Projects/other'])
  await ui.select({ key: 'pick-repo', value: '/home/u/Projects/other' } as any)
  expect(await chipLabels(ui)).toEqual(['~/code/app', '~/Projects/machine-load', '~/Projects/other'])
  expect(await offered()).toBeUndefined()
  expect((saved.settings as any).repos.length).toBe(3)
  await ui.unmount()
})

test('p1-settings-3: switching the tmux category off removes its tab and stops its scan; switching it on brings both back', async ($, on) => {
  const { ui, runs } = await open($, on)
  const scanned = (from: number) => runs.slice(from).filter(argv => argv.includes('start')).map(argv => argv[argv.indexOf('--category') + 1]).sort()
  await ui.press({ key: 'open-settings' } as any)
  await ui.press({ key: 'cat-tmux' } as any)
  expect((await ui.find({ type: 'Button', key: 'cat-tmux' } as any))?.props.label).toBe('☐ tmux')
  let mark = runs.length
  await ui.press({ key: 'close-settings' } as any)
  expect(await keys(ui)).not.toContain('tab-tmux')
  expect(scanned(mark)).toEqual(['branches', 'plans', 'worktrees'])
  await ui.press({ key: 'open-settings' } as any)
  await ui.press({ key: 'cat-tmux' } as any)
  expect((await ui.find({ type: 'Button', key: 'cat-tmux' } as any))?.props.label).toBe('☑ tmux')
  mark = runs.length
  await ui.press({ key: 'close-settings' } as any)
  expect(await keys(ui)).toContain('tab-tmux')
  expect(scanned(mark)).toEqual(['branches', 'plans', 'tmux', 'worktrees'])
  await ui.unmount()
})

test('p2-wt-2, p2-wt-3: a worktree with an unsaved file has no checkbox and stays out of Check all; Review lists the file, names the backup and needs the exact name', async ($, on) => {
  const { ui, calls } = await open($, on)
  expect((await ui.find({ type: 'Button', key: 'check-all' } as any))?.props.label).toBe('Check all (1)')
  expect((await keys(ui)).filter((k: string) => k.startsWith('check-worktrees:'))).toEqual(['check-worktrees:app-merged'])
  await ui.press({ key: 'check-all' } as any)
  expect((await ui.find({ type: 'Button', key: 'delete-checked' } as any))?.text).toBe('Delete 1 checked (2 MB)…')
  await ui.press({ key: 'filter-flag' } as any)
  expect((await keys(ui)).filter((k: string) => k.startsWith('check'))).toEqual([])
  expect((await ui.find({ type: 'Button', key: 'delete-worktrees:app-notes' } as any))?.text).toBe('Review…')
  await ui.press({ key: 'delete-worktrees:app-notes' } as any)
  expect(await texts(ui)).toContain('Delete worktree app-notes (4 MB)?')
  expect(await ui.find({ type: 'Text', text: /· notes\.txt: new, never saved to git$/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /^A backup is written first: .* a tar of the 1 unproven file\. .* purged after 30 days\.$/ })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'confirm-delete' } as any)).toBeUndefined()
  await ui.input({ key: 'confirm-name', text: 'app-note' } as any)
  expect(calls.length).toBe(0)
  expect(await texts(ui)).toContain('Type app-notes exactly to delete it.')
  await ui.input({ key: 'confirm-name', text: 'app-notes' } as any)
  expect(calls.map(batch => batch.map((i: any) => [i.id, i.confirm, i.unproven]))).toEqual([[['worktrees:app-notes', 'app-notes', [NOTES]]]])
  await ui.unmount()
})

test('p2-tmux-0: ending an idle session asks for its name and sends it alone with the typed confirm', async ($, on) => {
  const { ui, calls } = await open($, on)
  await ui.press({ key: 'tab-tmux' } as any)
  await ui.press({ key: 'delete-tmux:zz-smoke-idle' } as any)
  expect(await texts(ui)).toContain('End tmux session zz-smoke-idle?')
  expect(await ui.find({ type: 'Button', key: 'confirm-delete' } as any)).toBeUndefined()
  await ui.input({ key: 'confirm-name', text: 'zz-smoke' } as any)
  expect(calls.length).toBe(0)
  await ui.input({ key: 'confirm-name', text: 'zz-smoke-idle' } as any)
  expect(calls.map(batch => batch.map((i: any) => [i.id, i.category, i.confirm]))).toEqual([[['tmux:zz-smoke-idle', 'tmux', 'zz-smoke-idle']]])
  expect(await ui.find({ type: 'Text', text: /^Ended 1 · Left alone 0\n/ })).toBeDefined()
  await ui.unmount()
})

test('a worktree with no branch says None with its commit, and merge-only history says so', async ($, on) => {
  const wt = { ...row('worktrees', 'app-scratch', 'prune', 10, 'clean', REPO), branch: null, head: 'abcdef1234567890', path: '/home/u/code/app-scratch', facts: proof('prune') }
  const { ui } = await open($, on, { worktrees: [wt] })
  expect(await texts(ui)).toContain('Branch: None (scratch copy at commit abcdef12) · Last commit: merge commits only')
  await ui.unmount()
})

const noBranch = { ...row('worktrees', 'ev498', 'prune', 10, 'clean', REPO), branch: null, head: 'abcdef1234567890', path: '/home/u/code/ev498' }

test('an opened worktree leads with the sentence about its work', async ($, on) => {
  const { ui } = await open($, on, { worktrees: [{ ...noBranch, facts: { ...proof('prune'), work_summary: 'Fixing a failed CI check before the merge to main.' } }] })
  await ui.press({ key: 'toggle-worktrees:ev498' } as any)
  expect(await texts(ui)).toContain('Fixing a failed CI check before the merge to main. (AI summary)')
  await ui.unmount()
})

test('with no sentence yet, an opened worktree names its repo and last commit', async ($, on) => {
  const { ui } = await open($, on, { worktrees: [{ ...noBranch, facts: { ...proof('prune'), last_commit: 'Add ledger return handling' } }] })
  await ui.press({ key: 'toggle-worktrees:ev498' } as any)
  expect(await texts(ui)).toContain('A worktree of app. Last commit: Add ledger return handling.')
  await ui.unmount()
})
