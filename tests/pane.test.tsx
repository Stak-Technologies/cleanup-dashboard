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

test('the pane shows each category from the scan files, on every surface', async ($, on) => {
  await openPane($, on)
  for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface } as any)
    expect((await ui.find({ type: 'Text', text: /to prune/ }))?.text).toBe('2 MB to prune · 3 prune · 2 flag · 1 keep')
    expect((await ui.find({ type: 'Text', text: /app-merged/ }))?.text).toContain('prune app-merged · 2 MB')
    expect(await ui.find({ type: 'Text', text: /uncommitted: M a.txt/ })).toBeDefined()
    for (const [key, name, evidence] of [['tab-local_branches', 'f/old', /ancestor/], ['tab-remote_branches', 'f/gone', /stale remote ref/],
      ['tab-plans', 'big-plan', /worktree still exists/], ['tab-tmux', 'ghost-mon', /no longer exists/]] as const) {
      await ui.press({ key } as any)
      expect((await ui.find({ type: 'Text', text: new RegExp(name.replace('/', '\\/')) }))?.text).toContain(name)
      expect(await ui.find({ type: 'Text', text: evidence })).toBeDefined()
    }
    expect((await ui.find({ type: 'Text', text: /ghost-mon/ }))?.text).toContain('mem 10 MB')
    await ui.press({ key: 'tab-worktrees' } as any)
    await ui.unmount()
  }
})

test('remote branches and keep rows have no delete control; prune and flag rows do', async ($, on) => {
  await openPane($, on)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  const keys = async () => (await ui.findAll({ type: 'Button' } as any)).map((b: any) => String(b.props.key ?? ''))
  expect(await keys()).toContain('delete-worktrees:app-merged')
  expect(await keys()).toContain('delete-worktrees:app-dirty')
  await ui.press({ key: 'tab-remote_branches' } as any)
  expect((await keys()).some((k: string) => k.startsWith('delete') || k.startsWith('check'))).toBe(false)
  expect(await ui.find({ type: 'Text', text: /push origin --delete f\/gone/ })).toBeDefined()
  await ui.press({ key: 'tab-plans' } as any)
  expect((await keys()).some((k: string) => k.startsWith('delete-'))).toBe(false)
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
  files['/home/u/.cache/cleanup-dashboard/worktrees.progress.json'] = JSON.stringify({ n: 4, m: 9, updated_at: 1, started_at: 1, deadline_at: 9e12, pid: 1 })
  files['/home/u/.cache/cleanup-dashboard/plans.done'] = JSON.stringify({ exit: 1, tail: 'ConfigError: unknown key in config: x', finished_at: 1 })
  files['/home/u/.cache/cleanup-dashboard/plans.progress.json'] = JSON.stringify({ n: 0, m: 0, updated_at: 1, started_at: 1, deadline_at: 9e12, pid: 1 })
  host(on, files)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  expect(await ui.find({ type: 'Text', text: /^scanning 4\/9/ })).toBeDefined()
  await ui.press({ key: 'tab-plans' } as any)
  expect(await ui.find({ type: 'Text', text: /failed: ConfigError/ })).toBeDefined()
  await ui.unmount()
})
