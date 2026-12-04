import { expect, test } from 'claude-code/testing'

import { CONFIG, PANE, host, row, scanFiles } from './harness'

const ITEMS = {
  worktrees: [row('worktrees', 'app-merged', 'prune', 2048, 'Tip is an ancestor of origin/staging; clean; no unique ignored files.'),
    row('worktrees', 'app-dirty', 'flag', 4096, 'On trunk, but 1 uncommitted: M a.txt.')],
  branches: [row('local_branches', 'f/old', 'prune', 0, 'tip is an ancestor of origin/staging'),
    row('remote_branches', 'f/gone', 'flag', 0, 'stale remote ref: origin no longer has this branch')],
  plans: [row('plans', 'big-plan', 'keep', 1_048_576 * 3, 'worktree still exists: /w', null)],
  tmux: [row('tmux', 'ghost-mon', 'orphan', 10_240, 'mon of a lane that no longer exists', null)],
}

async function openPane($: any, on: any) {
  const files = { ...scanFiles(ITEMS), [CONFIG]: JSON.stringify({ repos: ['/r/app'], plan_root: '/plans' }) }
  const { runs } = host(on, files)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  return runs
}

const buttonKeys = async (ui: any) => (await ui.findAll({ type: 'Button' } as any)).map((b: any) => String(b.props.key ?? ''))

test('the pane shows each category from the scan files, on every surface', async ($, on) => {
  await openPane($, on)
  for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface } as any)
    expect((await ui.find({ type: 'Text', text: /safe to delete now/ }))?.text).toBe('2 MB safe to delete now')
    expect(await ui.find({ type: 'Text', text: '3 safe · 2 to check first · 1 kept' } as any)).toBeDefined()
    expect(await buttonKeys(ui)).toContain('toggle-worktrees:app-merged')
    expect((await ui.find({ type: 'Text', text: /^✓ Safe to delete · already merged into staging/ }))?.text).toContain('· 2 MB · changed')
    expect(await ui.find({ type: 'Text', text: /uncommitted: M a.txt/ })).toBeUndefined()
    await ui.press({ key: 'filter-flag' } as any)
    expect(await ui.find({ type: 'Text', text: /^! Check first · On trunk, but 1 uncommitted: M a.txt/ })).toBeDefined()
    for (const [key, id, reason] of [['tab-local_branches', 'local_branches:f/old', /already merged into staging/],
      ['tab-remote_branches', 'remote_branches:f/gone', /the remote no longer has this branch/],
      ['tab-plans', 'plans:big-plan', /its worktree still exists \(w\)/], ['tab-tmux', 'tmux:ghost-mon', /^✓ Safe to end · helper left over from a session that is gone/]] as const) {
      await ui.press({ key } as any)
      expect(await buttonKeys(ui)).toContain(`toggle-${id}`)
      expect(await ui.find({ type: 'Text', text: reason })).toBeDefined()
    }
    expect(await ui.find({ type: 'Text', text: /· 10 MB memory · started/ })).toBeDefined()
    await ui.press({ key: 'tab-worktrees' } as any)
    await ui.unmount()
  }
})

test('the verdict filter shows one kind of row at a time; Keep stays out of sight until asked for', async ($, on) => {
  await openPane($, on)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  const rowKeys = async () => (await buttonKeys(ui)).filter((k: string) => k.startsWith('toggle-'))
  expect(JSON.stringify(await ui.find({ type: 'Button', key: 'filter-prune' } as any))).toContain('Safe to delete 1 · 2 MB')
  expect(await rowKeys()).toEqual(['toggle-worktrees:app-merged'])
  await ui.press({ key: 'filter-flag' } as any)
  expect(await rowKeys()).toEqual(['toggle-worktrees:app-dirty'])
  expect(await ui.find({ type: 'Button', key: 'filter-keep' } as any)).toBeUndefined()
  await ui.press({ key: 'tab-plans' } as any)
  expect((await buttonKeys(ui)).filter((k: string) => k.startsWith('filter-'))).toEqual(['filter-keep'])
  expect(await rowKeys()).toEqual(['toggle-plans:big-plan'])
  expect(await ui.find({ type: 'Text', text: /In use or recently worked on/ })).toBeDefined()
  await ui.unmount()
})

test('a row opens on its name; one toggle reads Expand all, opens every row, then reads Collapse all and closes them', async ($, on) => {
  await openPane($, on)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  const whatItIs = async () => (await ui.findAll({ type: 'Text', text: 'What it is' } as any)).length
  expect(await whatItIs()).toBe(0)
  await ui.press({ key: 'toggle-worktrees:app-merged' } as any)
  expect(await whatItIs()).toBe(1)
  expect(await ui.find({ type: 'Text', text: /^Deleting removes this folder, and its local branch name if it has one\./ })).toBeDefined()
  await ui.press({ key: 'toggle-worktrees:app-merged' } as any)
  expect(await whatItIs()).toBe(0)
  await ui.press({ key: 'tab-local_branches' } as any)
  expect(await ui.find({ type: 'Button', label: 'Expand all' } as any)).toBeDefined()
  await ui.press({ key: 'expand-toggle' } as any)
  expect(await whatItIs()).toBe(1)
  expect(await ui.find({ type: 'Button', label: 'Collapse all' } as any)).toBeDefined()
  await ui.press({ key: 'toggle-local_branches:f/old' } as any)
  expect(await whatItIs()).toBe(0)
  await ui.press({ key: 'expand-toggle' } as any)
  expect(await whatItIs()).toBe(0)
  expect(await ui.find({ type: 'Button', label: 'Expand all' } as any)).toBeDefined()
  await ui.unmount()
})

test('remote branches and keep rows have no delete control; prune and flag rows do', async ($, on) => {
  await openPane($, on)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  expect(await buttonKeys(ui)).toContain('delete-worktrees:app-merged')
  await ui.press({ key: 'filter-flag' } as any)
  expect(await buttonKeys(ui)).toContain('delete-worktrees:app-dirty')
  expect((await ui.find({ type: 'Button', key: 'delete-worktrees:app-dirty' } as any))?.text).toBe('Review…')
  await ui.press({ key: 'tab-remote_branches' } as any)
  expect((await buttonKeys(ui)).some((k: string) => k.startsWith('delete') || k.startsWith('check'))).toBe(false)
  expect(await ui.find({ type: 'Text', text: 'view only' } as any)).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /push origin --delete f\/gone/ })).toBeUndefined()
  await ui.press({ key: 'toggle-remote_branches:f/gone' } as any)
  expect(await ui.find({ type: 'Text', text: /push origin --delete f\/gone/ })).toBeDefined()
  await ui.press({ key: 'tab-plans' } as any)
  expect((await buttonKeys(ui)).some((k: string) => k.startsWith('delete-') || k.startsWith('check'))).toBe(false)
  expect(await ui.find({ type: 'Text', text: 'kept' } as any)).toBeDefined()
  await ui.unmount()
})

test('opening the pane starts a background scan per enabled category and returns', async ($, on) => {
  const runs = await openPane($, on)
  const started = runs.filter(argv => argv.includes('start')).map(argv => argv[argv.indexOf('--category') + 1])
  expect(started.sort()).toEqual(['branches', 'plans', 'tmux', 'worktrees'])
})

test('a scan in flight shows its progress; a failed one its error', async ($, on) => {
  const files = scanFiles({ worktrees: ITEMS.worktrees })
  delete files['/home/u/.cache/cleanup-dashboard/worktrees.done']
  delete files['/home/u/.cache/cleanup-dashboard/worktrees.json']
  files['/home/u/.cache/cleanup-dashboard/worktrees.progress.json'] = JSON.stringify({ n: 4, m: 9, updated_at: 1, started_at: 1, deadline_at: 9e12, pid: 1 })
  files['/home/u/.cache/cleanup-dashboard/plans.done'] = JSON.stringify({ exit: 1, tail: 'ConfigError: unknown key in config: x', finished_at: 1 })
  files['/home/u/.cache/cleanup-dashboard/plans.progress.json'] = JSON.stringify({ n: 0, m: 0, updated_at: 1, started_at: 1, deadline_at: 9e12, pid: 1 })
  host(on, files)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  expect(await ui.find({ type: 'Text', text: /^scanning 4\/9/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Scanning… items appear when it finishes.' } as any)).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Scanning…' } as any)).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /safe to delete now/ })).toBeUndefined()
  await ui.press({ key: 'tab-plans' } as any)
  expect(await ui.find({ type: 'Text', text: /failed: ConfigError/ })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /^The scan did not finish/ }))?.props.color).toBe('error')
  expect(await ui.find({ type: 'Button', key: 'refresh' } as any)).toBeDefined()
  await ui.unmount()
})

test('a rescan keeps the last results on screen and says how old they are', async ($, on) => {
  const files = scanFiles({ worktrees: ITEMS.worktrees })
  delete files['/home/u/.cache/cleanup-dashboard/worktrees.done']
  files['/home/u/.cache/cleanup-dashboard/worktrees.progress.json'] = JSON.stringify({ n: 4, m: 9, updated_at: 1, started_at: 1, deadline_at: 9e12, pid: 1 })
  host(on, files)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  expect(await ui.find({ type: 'Text', text: /^Showing the scan from .+ ago · rescanning 4\/9/ })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'toggle-worktrees:app-merged' } as any)).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Scanning… items appear when it finishes.' } as any)).toBeUndefined()
  await ui.unmount()
})
