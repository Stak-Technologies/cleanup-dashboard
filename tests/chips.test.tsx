import { expect, test } from 'claude-code/testing'

import { addRepo, removeRepo, setIntegration } from '../hooks/chips'

test('adding a path appends a chip once, × removes it, order is kept', async () => {
  let list = addRepo([], '/a')
  list = addRepo(list, '/b/')
  expect(list.map(r => r.path)).toEqual(['/a', '/b'])
  expect(list[0]!.integrationBranches).toEqual(['staging', 'main'])
  expect(addRepo(list, '/a').map(r => r.path)).toEqual(['/a', '/b'])
  expect(addRepo(list, '  ').length).toBe(2)
  list = removeRepo(addRepo(list, '/c'), '/b')
  expect(list.map(r => r.path)).toEqual(['/a', '/c'])
  const reloaded = JSON.parse(JSON.stringify(list))
  expect(addRepo(reloaded, '/d').map((r: { path: string }) => r.path)).toEqual(['/a', '/c', '/d'])
})

test('integration branches are set per repo', async () => {
  const list = setIntegration(addRepo(addRepo([], '/a'), '/b'), '/b', 'develop, release')
  expect(list.map(r => r.integrationBranches)).toEqual([['staging', 'main'], ['develop', 'release']])
  expect(setIntegration(list, '/b', ' ')[1]!.integrationBranches).toEqual(['staging', 'main'])
})

test('a path typed with ~ is saved expanded, so it matches the repo found by the scan', async () => {
  const list = addRepo([], '/home/me/code/app')
  expect(addRepo(list, '~/code/app/', '/home/me').map(r => r.path)).toEqual(['/home/me/code/app'])
  expect(addRepo([], '~', '/home/me').map(r => r.path)).toEqual(['/home/me'])
  expect(addRepo([], '~other/x', '/home/me').map(r => r.path)).toEqual(['~other/x'])
})
