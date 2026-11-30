import { expect, test } from 'claude-code/testing'

import { CONFIG, PANE, host, row, scanFiles } from './harness'

const proof = (verdict: 'prune' | 'flag', unproven: any[] = [], count = unproven.length, files = unproven.filter(u => u.path).length) => ({ proof: { verdict, proofs: verdict === 'prune' ? ['A: tip is an ancestor of origin/staging'] : [], unproven, unproven_count: count, file_count: files, digest: `digest-${unproven.length}` } })
const withProof = (r: any, facts: any) => ({ ...r, facts })

const ITEMS = {
  worktrees: [
    withProof(row('worktrees', 'app-a', 'prune', 1024, 'merged'), proof('prune')),
    withProof(row('worktrees', 'app-b', 'prune', 2048, 'merged'), proof('prune')),
    withProof(row('worktrees', 'app-c', 'prune', 4096, 'merged'), proof('prune')),
    withProof(row('worktrees', 'app-legacy-prune', 'prune', 512, 'legacy says prune'), proof('flag', [{ check: 'D', path: 'local.db', reason: 'unique data file' }])),
    withProof(row('worktrees', 'app-commits-only', 'flag', 256, 'unmerged'), proof('flag', [{ check: 'A', sha: 'abcdef1234', subject: 'wip', files: ['x.py'], reason: 'commit not on origin/staging' }])),
    withProof(row('worktrees', 'app-bulk', 'flag', 128, 'big'), proof('flag', [{ check: 'D', reason: 'bulk local data: 20001 ignored files; delete it by hand', hard: true }])),
    withProof(row('worktrees', 'app-long', 'flag', 64, 'long'), proof('flag', [{ check: 'A', sha: '1111111111', subject: 'one', reason: 'commit not on origin/staging' }], 60, 55)),
  ],
  branches: [],
  plans: [withProof(row('plans', 'p1', 'keep', 9000, 'open PR #5 (p1/main)', null), { largest: [{ path: 'sessions/big', size_kb: 8000 }] }),
    withProof(row('plans', 'p2', 'keep', 900, 'worktree still exists: /w/p2', null), { largest: [{ path: 'sessions', size_kb: 800 }] })],
  tmux: [],
}

async function open($: any, on: any, reply: (items: any[]) => unknown[]) {
  const calls: any[][] = []
  const files = { ...scanFiles(ITEMS), [CONFIG]: JSON.stringify({ repos: ['/r/app'] }) }
  const { runs } = host(on, files, [], {}, items => {
    calls.push(items)
    return reply(items)
  })
  await $.session.start({ cwd: '/work/here', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  return { ui, calls, runs }
}

// The row names in the current tab and filter, in drawn order.
const names = async (ui: any) => (await ui.findAll({ type: 'Button' } as any)).map((b: any) => String(b.props.key ?? ''))
  .filter((k: string) => k.startsWith('toggle-')).map((k: string) => k.slice(k.indexOf(':') + 1))

test('IT-07: a checked batch calls remove once with the checked ids, shows each result, and drops only removed rows', async ($, on) => {
  const { ui, calls, runs } = await open($, on, items => items.map(i => i.id === 'worktrees:app-b'
    ? { id: i.id, status: 'SKIPPED', reason: 'files changed since the proof' } : { id: i.id, status: 'REMOVED', reason: 'proven', branch: 'branch f/a deleted' }))
  await ui.press({ key: 'check-worktrees:app-a' } as any)
  await ui.press({ key: 'check-worktrees:app-b' } as any)
  expect((await ui.find({ type: 'Button', key: 'delete-checked' } as any))?.props.label).toBe('Delete checked (2) · 3 MB')
  await ui.press({ key: 'delete-checked' } as any)
  expect((await ui.find({ type: 'Text', text: /^Delete 2 items/ }))?.text).toBe('Delete 2 items (3 MB)?')
  const scansBefore = runs.filter(r => r.includes('start')).length
  await ui.press({ key: 'confirm-delete' } as any)
  expect(calls.length).toBe(1)
  expect(calls[0]!.map((i: any) => i.id).sort()).toEqual(['worktrees:app-a', 'worktrees:app-b'])
  expect(calls[0]!.every((i: any) => i.confirm === undefined)).toBe(true)
  const remove = runs.find(r => r.includes('remove'))!
  expect(remove.slice(remove.indexOf('--session-cwd'))).toEqual(['--session-cwd', '/work/here'])
  expect(await names(ui)).toEqual(['app-c', 'app-b'])
  await ui.press({ key: 'filter-flag' } as any)
  expect(await names(ui)).toEqual(['app-legacy-prune', 'app-commits-only', 'app-bulk', 'app-long'])
  await ui.press({ key: 'filter-prune' } as any)
  expect(await ui.find({ type: 'Text', text: 'Skipped, left alone: files changed since the proof' } as any)).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /removed app-a: proven \(branch f\/a deleted\)/ })).toBeDefined()
  expect(runs.filter(r => r.includes('start')).length).toBe(scansBefore)
  await ui.unmount()
})

test('Check all + Delete checked sends safe rows only: a row the proof flags never joins', async ($, on) => {
  const { ui, calls } = await open($, on, items => items.map(i => ({ id: i.id, status: 'REMOVED', reason: 'proven' })))
  expect(await ui.find({ type: 'Button', key: 'delete-all-prune' } as any)).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'Tick items to delete several at once.' } as any)).toBeDefined()
  await ui.press({ key: 'check-all' } as any)
  await ui.press({ key: 'uncheck-all' } as any)
  expect(await ui.find({ type: 'Button', key: 'delete-checked' } as any)).toBeUndefined()
  await ui.press({ key: 'check-all' } as any)
  await ui.press({ key: 'filter-flag' } as any)
  expect(await names(ui)).toContain('app-legacy-prune')
  const keys = (await ui.findAll({ type: 'Button' } as any)).map((b: any) => String(b.props.key ?? ''))
  expect(keys.filter((k: string) => k.startsWith('check-'))).toEqual([])
  expect((await ui.find({ type: 'Button', key: 'delete-checked' } as any))?.props.label).toBe('Delete checked (3) · 7 MB')
  await ui.press({ key: 'delete-checked' } as any)
  await ui.press({ key: 'confirm-delete' } as any)
  expect(calls[0]!.map((i: any) => i.id)).toEqual(['worktrees:app-c', 'worktrees:app-b', 'worktrees:app-a'])
  await ui.unmount()
})

test('a flagged row shows what is unproven, needs its name typed, and goes alone with the confirm', async ($, on) => {
  const { ui, calls } = await open($, on, items => items.map(i => ({ id: i.id, status: 'REMOVED', reason: 'deleted after confirm', backup: 'backups/x' })))
  await ui.press({ key: 'filter-flag' } as any)
  expect(await ui.find({ type: 'Text', text: /^! Check first · 1 unsaved file · / })).toBeDefined()
  await ui.press({ key: 'toggle-worktrees:app-legacy-prune' } as any)
  expect(await ui.find({ type: 'Text', text: /· local\.db: the only copy$/ })).toBeDefined()
  await ui.press({ key: 'delete-worktrees:app-legacy-prune' } as any)
  expect(await ui.find({ type: 'Text', text: /purged after 30 days/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /a tar of the 1 unproven file\b/ })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'confirm-delete' } as any)).toBeUndefined()
  await ui.input({ key: 'confirm-name', text: 'app-wrong' } as any)
  expect(calls.length).toBe(0)
  expect(await ui.find({ type: 'Text', text: /Type app-legacy-prune exactly/ })).toBeDefined()
  await ui.input({ key: 'confirm-name', text: 'app-legacy-prune' } as any)
  expect(calls).toEqual([[{ id: 'worktrees:app-legacy-prune', category: 'worktrees', name: 'app-legacy-prune', path: null, repo: '/r/app', branch: null, confirm: 'app-legacy-prune',
    unproven: [{ check: 'D', path: 'local.db', reason: 'unique data file' }], unproven_digest: 'digest-1' }]])
  expect(await names(ui)).not.toContain('app-legacy-prune')
  await ui.unmount()
})

test('a plan sub-folder goes to the Trash on its own; cancel sends nothing', async ($, on) => {
  const { ui, calls } = await open($, on, items => items.map(i => ({ id: i.id, status: 'REMOVED', reason: 'moved to the Trash' })))
  await ui.press({ key: 'tab-plans' } as any)
  await ui.press({ key: 'toggle-plans:p1' } as any)
  await ui.press({ key: 'trash-plans:p1/sessions/big' } as any)
  expect(await ui.find({ type: 'Text', text: /frees no space until the Trash is emptied/ })).toBeDefined()
  await ui.press({ key: 'cancel-delete' } as any)
  expect(calls.length).toBe(0)
  await ui.press({ key: 'trash-plans:p1/sessions/big' } as any)
  await ui.press({ key: 'confirm-delete' } as any)
  expect(calls[0]).toEqual([{ id: 'plans:p1', category: 'plans', name: 'p1', path: null, repo: null, branch: null, sub: 'sessions/big' }])
  expect(await names(ui)).toEqual(['p1', 'p2'])
  expect(await ui.find({ type: 'Button', key: 'trash-plans:p1/sessions/big' } as any)).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /removed p1\/sessions\/big: moved to the Trash/ })).toBeDefined()
  await ui.unmount()
})

test('a plan whose worktree or tmux session is live offers no sub-folder to trash', async ($, on) => {
  const { ui, calls } = await open($, on, items => items.map(i => ({ id: i.id, status: 'REMOVED', reason: 'moved to the Trash' })))
  await ui.press({ key: 'tab-plans' } as any)
  await ui.press({ key: 'expand-all' } as any)
  expect(await ui.find({ type: 'Button', key: 'trash-plans:p1/sessions/big' } as any)).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'trash-plans:p2/sessions' } as any)).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: "These cannot be trashed while the plan's worktree or tmux session is live." } as any)).toBeDefined()
  expect(calls.length).toBe(0)
  await ui.unmount()
})

test('DL-4: the dialog never promises a file backup it cannot make, and a hard-blocked row has no delete control', async ($, on) => {
  const { ui, calls } = await open($, on, items => items.map(i => ({ id: i.id, status: 'REMOVED', reason: 'deleted after confirm' })))
  await ui.press({ key: 'filter-flag' } as any)
  await ui.press({ key: 'delete-worktrees:app-commits-only' } as any)
  expect(await ui.find({ type: 'Text', text: /git bundle/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /tar of/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /No files are backed up/ })).toBeDefined()
  await ui.press({ key: 'cancel-delete' } as any)
  expect(await ui.find({ type: 'Button', key: 'delete-worktrees:app-bulk' } as any)).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: "can't delete here" } as any)).toBeDefined()
  await ui.press({ key: 'toggle-worktrees:app-bulk' } as any)
  expect(await ui.find({ type: 'Text', text: /20,001 local data files exist only here: too many to back up \(cannot be deleted from here\)$/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'This cannot be deleted from here.' } as any)).toBeDefined()
  expect(calls.length).toBe(0)
  await ui.unmount()
})

test('a list longer than the pane shows says how many are not shown, and the backup counts all unproven files', async ($, on) => {
  const { ui, calls } = await open($, on, items => items.map(i => ({ id: i.id, status: 'REMOVED', reason: 'deleted after confirm' })))
  await ui.press({ key: 'filter-flag' } as any)
  expect(await ui.find({ type: 'Text', text: /^! Check first · 5 commits not on staging, 55 unsaved files · / })).toBeDefined()
  await ui.press({ key: 'delete-worktrees:app-long' } as any)
  expect(await ui.find({ type: 'Text', text: /\+59 more not shown/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /a tar of the 55 unproven files/ })).toBeDefined()
  await ui.press({ key: 'cancel-delete' } as any)
  expect(calls.length).toBe(0)
  await ui.unmount()
})
