import type { RepoSetting } from '../types'

export const DEFAULT_INTEGRATION = ['staging', 'main']

export function addRepo(list: readonly RepoSetting[], rawPath: string, home = ''): RepoSetting[] {
  const path = rawPath.trim().replace(/\/+$/, '').replace(/^~(?=\/|$)/, home ? home.replace(/\/+$/, '') : '~')
  if (!path || list.some(repo => repo.path === path)) return [...list]
  return [...list, { path, integrationBranches: [...DEFAULT_INTEGRATION] }]
}

export function removeRepo(list: readonly RepoSetting[], path: string): RepoSetting[] {
  return list.filter(repo => repo.path !== path)
}

export function setIntegration(list: readonly RepoSetting[], path: string, text: string): RepoSetting[] {
  const branches = text.split(/[,\s]+/).map(b => b.trim()).filter(Boolean)
  return list.map(repo => (repo.path === path ? { ...repo, integrationBranches: branches.length ? branches : [...DEFAULT_INTEGRATION] } : repo))
}

export const shortPath = (path: string, home: string) => (home && path.startsWith(home + '/') ? '~' + path.slice(home.length) : path)

// A gray chip: the path, and a × inside it that removes it.
export function chip(ui: { Box: any; Text: any; Button: any }, key: string, label: string, onRemove: () => unknown) {
  const { Box, Text, Button } = ui
  return (
    <Box flexDirection="row" backgroundColor="gray" paddingX={1} gap={1}>
      <Text color="white">{label}</Text>
      <Button key={`x-${key}`} plain label="×" onPress={onRemove} />
    </Box>
  )
}
