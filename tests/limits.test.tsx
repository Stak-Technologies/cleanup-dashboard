import { expect, test } from 'claude-code/testing'

import { pendingBatch } from '../hooks/confirm'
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
  const first = 'toggle-remote_branches:feature/some-long-branch-name-0'
  const range = async () => (await ui.find({ type: 'Text', text: /^1–\d+ of 2,500$/ }))?.text
  expect(await ui.find({ type: 'Text', text: /safe to delete now/ })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: first } as any)).toBeDefined()
  const collapsed = await range()
  await ui.press({ key: 'expand-toggle' } as any)
  const expanded = await range()
  expect(Number(expanded!.split(/[– ]/)[1])).toBeLessThan(Number(collapsed!.split(/[– ]/)[1]))
  await ui.press({ key: 'expand-toggle' } as any)
  expect(await range()).toBe(collapsed)
  await ui.press({ key: 'page-next' } as any)
  expect(await ui.find({ type: 'Button', key: first } as any)).toBeUndefined()
  await ui.press({ key: 'page-prev-bottom' } as any)
  expect(await ui.find({ type: 'Button', key: first } as any)).toBeDefined()
  await ui.unmount()
})

const el = (type: string) => (props: Record<string, unknown>) => ({ type, props })
const UI = { Box: el('Box'), Text: el('Text'), Button: el('Button'), Input: el('Input') }
const SETTINGS: any = { repos: ['/r', '/s'], categories: { worktrees: true, local_branches: true, remote_branches: true, plans: true, tmux: true } }
const noop = async () => undefined
const ACT: any = new Proxy({}, { get: () => noop })

function drawn(category: string, rows: any[], view: Record<string, unknown> = {}) {
  const scans: any = { rows: { worktrees: [], branches: [], plans: [], tmux: [] }, states: {}, seen: {}, generatedAt: {}, notes: {} }
  scans.rows[category === 'local_branches' || category === 'remote_branches' ? 'branches' : category] = rows
  for (const c of ['worktrees', 'branches', 'plans', 'tmux']) scans.states[c] = { kind: 'idle' }
  const tree = drawPane(UI, scans, SETTINGS, { tab: category, checked: [], results: {}, pending: null, offset: 0, filter: null, expandAll: false, toggled: [], ...view } as any, 0, ACT)
  return JSON.stringify(tree).length
}

// A flagged worktree at every cap: 50 stored unproven entries (commits, files, blockers) of 17,000 in all.
function heavyWorktree(i: number) {
  const long = 'x'.repeat(200)
  const unproven = [
    ...Array.from({ length: 20 }, (_, n) => ({ check: 'A', sha: `${n}`.padStart(40, 'a'), subject: `commit ${n} ${long}`, files: [long], reason: 'commit not on origin/staging' })),
    ...Array.from({ length: 20 }, (_, n) => ({ check: 'D', path: `data/${n}/${long}`, reason: 'unique data file: no identical copy in a checkout that stays' })),
    ...Array.from({ length: 10 }, (_, n) => ({ check: 'A', reason: `unexpected note ${n} ${long}` })),
  ]
  const proof = { verdict: 'flag', proofs: ['B: no uncommitted changes to tracked files', 'C: no untracked files'], unproven, unproven_count: 17_000, file_count: 16_000, commit_count: 900, digest: 'd' }
  return { ...row('worktrees', `wt-${i}-${'n'.repeat(60)}`, 'flag', 1024 * i, `Not on trunk: 900 commits ahead of trunk; pushed; PR #${i} merged into feature/${long}`), branch: `feature/${long}`, path: `/Users/me/${long}/${i}`, facts: { proof } }
}

test('the drawn tree of a huge tab serializes under the 100,000 characters the engine allows, collapsed or with every row open', async () => {
  const remote = Array.from({ length: 2500 }, (_, i) => row('remote_branches', `feature/some-long-branch-name-${i}`, 'flag', 0, EVIDENCE))
  const worktrees = Array.from({ length: 2500 }, (_, i) => heavyWorktree(i))
  for (const expandAll of [false, true]) {
    expect(drawn('remote_branches', remote, { expandAll })).toBeLessThan(100_000)
    expect(drawn('worktrees', worktrees, { expandAll })).toBeLessThan(100_000)
    expect(drawn('worktrees', worktrees, { expandAll, offset: 2400 })).toBeLessThan(100_000)
  }
})

test('the confirm screen of a Check all batch lists 20 names and counts the rest', async () => {
  const rows = Array.from({ length: 2500 }, (_, i) => row('local_branches', `feature/some-long-branch-name-${i}`, 'prune', 0, 'tip is an ancestor of origin/staging'))
  const pending = pendingBatch(rows as any)
  expect(pending.items.length).toBe(2500)
  expect(drawn('local_branches', rows, { pending })).toBeLessThan(100_000)
  const texts: string[] = []
  const walk = (n: any) => {
    if (Array.isArray(n)) return n.forEach(walk)
    if (!n || typeof n !== 'object') return
    if (n.type === 'Text') texts.push([].concat(n.props.children ?? []).join(''))
    walk(n.props?.children)
  }
  walk(drawPane(UI, { rows: { worktrees: [], branches: rows, plans: [], tmux: [] } } as any, SETTINGS, { pending } as any, 0, ACT))
  expect(texts.filter(t => t.startsWith('· feature/')).length).toBe(20)
  expect(texts).toContain('+2,480 more')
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
