export type Verdict = 'prune' | 'flag' | 'keep' | 'orphan'

export type Category = 'worktrees' | 'plans' | 'local_branches' | 'remote_branches' | 'tmux'

export type ScanCategory = 'worktrees' | 'branches' | 'plans' | 'tmux'

// One row of `<category>.json`; field for field the item in scanners/schema/output.schema.json.
export type ScanRow = {
  id: string
  category: Category
  repo: string | null
  name: string
  path: string | null
  branch: string | null
  head: string | null
  size_kb: number | null
  mtime: number | null
  verdict: Verdict
  evidence: string
  facts: Record<string, unknown>
}

export type ScanState =
  | { kind: 'idle' }
  | { kind: 'done'; finishedAt: number }
  | { kind: 'scanning'; n: number; m: number }
  | { kind: 'stalled'; reason: string }
  | { kind: 'failed'; tail: string }

// What the pane last saw of a running scan: progress and log size, and when either last moved.
export type Seen = { n: number; logSize: number | null; at: number }

export type RepoSetting = { path: string; integrationBranches: string[] }

export type DashboardSettings = {
  repos: RepoSetting[]
  planRoot: string
  categories: Record<Category, boolean>
  searchRoots: string[]
}

export type Scans = {
  rows: Record<ScanCategory, ScanRow[]>
  states: Record<ScanCategory, ScanState>
  seen: Record<ScanCategory, Seen | null>
  generatedAt: Record<ScanCategory, number | null>
  notes: Record<ScanCategory, string | null>
}

export type View = {
  tab: Category
  isSettings: boolean
  discovered: string[]
  isFinding: boolean
  findNote: string | null
}

declare module 'claude-code' {
  interface PluginState {
    'cleanup-dashboard': { scans: Shaped<Scans>; settings: Shaped<DashboardSettings>; view: Shaped<View> }
  }
}
