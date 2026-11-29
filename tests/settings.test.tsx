import { expect, test } from 'claude-code/testing'

import { CONFIG, PANE, host, scanFiles } from './harness'

async function openSettings($: any, on: any, store: Record<string, unknown> = {}, found: string[] = []) {
  const files: Record<string, string> = { ...scanFiles({}), [CONFIG]: JSON.stringify({ tmux: { sample_secs: 5 } }) }
  const { runs, saved } = host(on, files, found, store)
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.command.run({ command: 'cleanup', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' } as any)
  await ui.press({ key: 'open-settings' } as any)
  return { ui, files, runs, saved }
}

test('repos, plan root and toggles round-trip through the store and into config.json', async ($, on) => {
  const { ui, files, saved } = await openSettings($, on)
  await ui.input({ key: 'manual-repo', text: '/code/app' } as any)
  await ui.input({ key: 'manual-repo', text: '/code/api/' } as any)
  await ui.input({ key: 'manual-repo', text: '/code/app' } as any)
  expect((await ui.findAll({ type: 'Text', text: /^\/code\// } as any)).map((t: any) => t.text)).toEqual(['/code/app', '/code/api'])
  await ui.press({ key: 'x-/code/app' } as any)
  await ui.input({ key: 'ib-/code/api', text: 'develop' } as any)
  await ui.input({ key: 'plan-root', text: '/plans' } as any)
  await ui.press({ key: 'cat-tmux' } as any)
  expect(saved.settings).toEqual({
    repos: [{ path: '/code/api', integrationBranches: ['develop'] }], planRoot: '/plans',
    categories: { worktrees: true, plans: true, local_branches: true, remote_branches: true, tmux: false }, searchRoots: [],
  })
  const config = JSON.parse(files[CONFIG]!)
  expect(config).toEqual({ tmux: { sample_secs: 5 }, repos: [{ path: '/code/api', integration_branches: ['develop'] }], plan_root: '/plans',
    categories: { worktrees: true, plans: true, local_branches: true, remote_branches: true, tmux: false } })
  await ui.press({ key: 'close-settings' } as any)
  expect((await ui.findAll({ type: 'Button' } as any)).some((b: any) => b.props.key === 'tab-tmux')).toBe(false)
  await ui.unmount()
})

test('a stored repo list comes back after a reload', async ($, on) => {
  const stored = { settings: { repos: [{ path: '/code/kept', integrationBranches: ['main'] }], planRoot: '', searchRoots: [],
    categories: { worktrees: true, plans: true, local_branches: true, remote_branches: true, tmux: true } } }
  const { ui } = await openSettings($, on, stored)
  expect(await ui.find({ type: 'Text', text: '/code/kept' } as any)).toBeDefined()
  await ui.unmount()
})

test('Find repos lists repos with two or more worktrees and adds a pick as a chip', async ($, on) => {
  const { ui, runs, saved } = await openSettings($, on, {}, ['/code/app', '/code/api'])
  await ui.input({ key: 'search-roots', text: '/code' } as any)
  await ui.press({ key: 'find-repos' } as any)
  const call = runs.find(argv => argv.includes('find-repos'))!
  expect(call.slice(call.indexOf('find-repos'))).toEqual(['find-repos', '--root', '/code'])
  expect(await ui.find({ type: 'Text', text: '2 repos with 2 or more worktrees' } as any)).toBeDefined()
  await ui.select({ key: 'pick-repo', value: '/code/api' } as any)
  expect((saved.settings as any).repos.map((r: any) => r.path)).toEqual(['/code/api'])
  await ui.unmount()
})
