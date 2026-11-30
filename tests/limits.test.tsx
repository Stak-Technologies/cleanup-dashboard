import { expect, test } from 'claude-code/testing'

import { drawPane } from '../hooks/pane'
import { CONFIG, PANE, host, row, scanFiles } from './harness'

const EVIDENCE = 'tip is not an ancestor of origin/staging or origin/main; 3 commits ahead; pushed to origin; no merged PR at this tip (checked 4000 PRs)'

test('a tab with thousands of rows still draws inside the engine tree bound', async ($, on) => {
  const many = Array.from({ length: 2500 }, (_, i) => row('remote_branches', `feature/some-long-branch-name-${i}`, 'flag', 0, EVIDENCE))
  const files = { ...scanFiles({ worktrees: [], branches: many, plans: [], tmux: [] }), [CONFIG]: JSON.stringify({ repos: ['/r/app'] }) }
  host(on, files)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  await ui.press({ key: 'tab-remote_branches' } as any)
  expect(await ui.find({ type: 'Text', text: /to prune/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /some-long-branch-name-0\b/ })).toBeDefined()
  await ui.press({ key: 'page-next' } as any)
  expect(await ui.find({ type: 'Text', text: /some-long-branch-name-0\b/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /of 2500/ })).toBeDefined()
  await ui.press({ key: 'page-prev' } as any)
  expect(await ui.find({ type: 'Text', text: /some-long-branch-name-0\b/ })).toBeDefined()
  await ui.unmount()
})

test('the drawn tree of a huge tab serializes under the 100,000 characters the engine allows', async () => {
  const el = (type: string) => (props: Record<string, unknown>) => ({ type, props })
  const ui = { Box: el('Box'), Text: el('Text'), Button: el('Button') }
  const rows = Array.from({ length: 2500 }, (_, i) => row('remote_branches', `feature/some-long-branch-name-${i}`, 'flag', 0, EVIDENCE))
  const scans: any = { rows: { worktrees: [], branches: rows, plans: [], tmux: [] }, states: {}, seen: {}, generatedAt: {}, notes: {} }
  for (const c of ['worktrees', 'branches', 'plans', 'tmux']) scans.states[c] = { kind: 'idle' }
  const settings: any = { repos: ['/r'], categories: { worktrees: true, local_branches: true, remote_branches: true, plans: true, tmux: true } }
  const view: any = { tab: 'remote_branches', checked: [], results: {}, pending: null, offset: 0 }
  const noop = async () => undefined
  const tree = drawPane(ui, scans, settings, view, 0, { tab: noop, refresh: noop, settings: noop, check: noop, ask: noop, confirm: noop, cancel: noop, page: noop } as any)
  expect(JSON.stringify(tree).length).toBeLessThan(100_000)
})

test('a scan file too large to read says so instead of showing an empty tab', async ($, on) => {
  const files = { ...scanFiles({ worktrees: [], branches: [], plans: [], tmux: [] }), [CONFIG]: JSON.stringify({ repos: ['/r/app'] }) }
  files['/home/u/.cache/cleanup-dashboard/worktrees.json'] = JSON.stringify({ version: 1, category: 'worktrees', generated_at: 1, items: [], pad: 'x'.repeat(5 * 1024 * 1024) })
  host(on, files)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  expect(await ui.find({ type: 'Text', text: /over the 4 MiB a read allows/ })).toBeDefined()
  await ui.unmount()
})
