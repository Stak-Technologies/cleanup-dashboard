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

// The delete proof a worktree or local-branch row carries (scanners/cleanup_scan/proof.py `summary`).
export type Unproven = { check: string; reason: string; path?: string; sha?: string; subject?: string; files?: string[]; hard?: boolean }
export type Proof = { verdict: 'prune' | 'flag'; proofs: string[]; unproven: Unproven[]; unproven_count: number; file_count?: number; commit_count?: number; digest?: string }

// One item of `cleanup_scan remove --items`: a scan row's identity plus, for a flagged item, the typed name and the
// unproven list (and its digest) the user confirmed on; the backend skips it if the fresh list holds anything else.
export type DeleteItem = { id: string; category: Category; name: string; path: string | null; repo: string | null; branch: string | null; sub?: string; confirm?: string; unproven?: Unproven[]; unproven_digest?: string | null }
export type DeleteResult = { id: string; status: 'REMOVED' | 'SKIPPED'; reason: string; branch?: string | null; backup?: string | null }

// A delete waiting on the confirm step. `flagged` items go one at a time and need `name` typed.
// `lines`: a flagged row's would-be-lost checklist lines, as the row shows them.
export type Pending = { items: DeleteItem[]; sizeKb: number; flagged: boolean; unproven: Unproven[]; unprovenDigest?: string | null; unprovenCount?: number; fileCount?: number
  lines?: { glyph: '✓' | '✗' | '!' | '•'; text: string; sub?: string[] }[] }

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
  checked: string[]
  pending: Pending | null
  results: Record<string, DeleteResult>
  isDeleting: boolean
  deleteNote: string | null
  offset: number
  // The verdict filter; null = the first that has rows.
  filter: VerdictFilter | null
  expandAll: boolean
  // Row ids whose open state differs from expandAll.
  toggled: string[]
}

export type VerdictFilter = 'prune' | 'flag' | 'keep'

declare module 'claude-code' {
  interface PluginState {
    'cleanup-dashboard': { scans: Shaped<Scans>; settings: Shaped<DashboardSettings>; view: Shaped<View> }
  }
}
