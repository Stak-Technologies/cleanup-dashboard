import type { Category, RepoSetting, DashboardSettings } from '../types'
import { addRepo, chip, removeRepo, setIntegration, shortPath } from './chips'

export const CATEGORY_LABELS: Record<Category, string> = {
  worktrees: 'Worktrees', plans: 'Plan folders', local_branches: 'Local branches', remote_branches: 'Remote branches', tmux: 'tmux',
}
export const CATEGORIES = Object.keys(CATEGORY_LABELS) as Category[]

export const DEFAULT_SETTINGS: DashboardSettings = {
  repos: [],
  planRoot: '',
  categories: { worktrees: true, plans: true, local_branches: true, remote_branches: true, tmux: true },
  searchRoots: [],
}

/** Settings from an existing config.json, for a first run whose $.store is empty. */
export function settingsFromConfig(text: string): DashboardSettings {
  try {
    const cfg = JSON.parse(text)
    const global: string[] = Array.isArray(cfg.integration_branches) ? cfg.integration_branches : ['staging', 'main']
    const repos: RepoSetting[] = (cfg.repos ?? []).map((r: any) =>
      typeof r === 'string' ? { path: r, integrationBranches: [...global] } : { path: r.path, integrationBranches: r.integration_branches ?? [...global] })
    return { ...DEFAULT_SETTINGS, repos, planRoot: cfg.plan_root ?? '', categories: { ...DEFAULT_SETTINGS.categories, ...(cfg.categories ?? {}) } }
  } catch {
    return DEFAULT_SETTINGS
  }
}

/** The config the scanners read: these settings over whatever else the file already holds. */
export function configFromSettings(settings: DashboardSettings, existingText: string): Record<string, unknown> {
  let existing: Record<string, unknown> = {}
  try {
    const parsed = JSON.parse(existingText)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) existing = parsed
  } catch {}
  return {
    ...existing,
    repos: settings.repos.map(r => ({ path: r.path, integration_branches: r.integrationBranches })),
    plan_root: settings.planRoot || null,
    categories: settings.categories,
  }
}

export function parseFoundRepos(stdout: string): string[] {
  try {
    const found = JSON.parse(stdout)
    return Array.isArray(found) ? found.map((r: any) => r.path).filter((p: unknown) => typeof p === 'string') : []
  } catch {
    return []
  }
}

type Actions = {
  save: (fn: (s: DashboardSettings) => DashboardSettings) => Promise<unknown>
  find: () => Promise<unknown>
  close: () => Promise<unknown>
}

export function drawSettings(ui: any, settings: DashboardSettings, discovered: string[], findNote: string | null, isFinding: boolean, home: string, act: Actions) {
  const { Box, Text, Button, Input, Select } = ui
  const unpicked = discovered.filter(path => !settings.repos.some(r => r.path === path))
  return (
    <Box flexDirection="column" gap={1}>
      <Box flexDirection="row" justifyContent="space-between">
        <Text bold>Settings</Text>
        <Button key="close-settings" label="Done" variant="primary" onPress={act.close} />
      </Box>
      <Text bold>Repos</Text>
      {settings.repos.length === 0 && <Text dimColor>No repos yet: pick one below or type a path.</Text>}
      {settings.repos.map(repo => (
        <Box flexDirection="column">
          {chip(ui, repo.path, shortPath(repo.path, home), () => act.save(s => ({ ...s, repos: removeRepo(s.repos, repo.path) })))}
          <Input key={`ib-${repo.path}`} label="Integration branches" value={repo.integrationBranches.join(', ')}
            onSubmit={(text: string) => act.save(s => ({ ...s, repos: setIntegration(s.repos, repo.path, text) }))} />
        </Box>
      ))}
      {unpicked.length > 0 && (
        <Select key="pick-repo" label="Add a found repo" options={unpicked.map(path => ({ value: path, label: shortPath(path, home) }))}
          onSelect={(path: string) => act.save(s => ({ ...s, repos: addRepo(s.repos, path) }))} />
      )}
      <Input key="manual-repo" label="Add a repo by path" placeholder="/path/to/repo" submitLabel="add"
        onSubmit={(path: string) => act.save(s => ({ ...s, repos: addRepo(s.repos, path) }))} />
      <Input key="search-roots" label="Find repos under" value={settings.searchRoots.join(', ')} placeholder="~/code, ~/Projects"
        onSubmit={(text: string) => act.save(s => ({ ...s, searchRoots: text.split(',').map(t => t.trim()).filter(Boolean) }))} />
      <Box flexDirection="row" gap={1}>
        <Button key="find-repos" label={isFinding ? 'Finding…' : 'Find repos'} onPress={act.find} />
        <Text dimColor>{findNote ?? 'lists repos with 2 or more worktrees'}</Text>
      </Box>
      <Input key="plan-root" label="Plan folder root" value={settings.planRoot} placeholder="~/plans"
        onSubmit={(text: string) => act.save(s => ({ ...s, planRoot: text.trim() }))} />
      <Text bold>Show</Text>
      <Box flexDirection="row" flexWrap="wrap" gap={1}>
        {CATEGORIES.map(c => (
          <Button key={`cat-${c}`} label={`${settings.categories[c] ? '☑' : '☐'} ${CATEGORY_LABELS[c]}`}
            onPress={() => act.save(s => ({ ...s, categories: { ...s.categories, [c]: !s.categories[c] } }))} />
        ))}
      </Box>
    </Box>
  )
}
