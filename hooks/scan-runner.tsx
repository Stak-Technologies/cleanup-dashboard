import type { ScanCategory, ScanRow, ScanState, Seen, DashboardSettings } from '../types'

// A scan whose progress counter and log both stay still this long is stalled, deadline or not.
export const STALL_MS = 5 * 60_000

export type DoneMarker = { exit: number; tail: string; finished_at: number }
export type ProgressFile = { n: number; m: number; updated_at: number; deadline_at: number; started_at: number; pid: number }
export type ScanFiles = { done: DoneMarker | null; progress: ProgressFile | null; logSize: number | null }

/** The scan's state from its files. Liveness alone never reads as scanning: the progress counter or
 * the log must have moved within STALL_MS, and the deadline must not have passed. */
export function scanState(files: ScanFiles, seen: Seen | null, now: number, stallMs = STALL_MS): { state: ScanState; seen: Seen | null } {
  if (files.done) {
    const state: ScanState = files.done.exit === 0
      ? { kind: 'done', finishedAt: files.done.finished_at * 1000 }
      : { kind: 'failed', tail: files.done.tail || `exit ${files.done.exit}` }
    return { state, seen: null }
  }
  const progress = files.progress
  if (!progress) return { state: { kind: 'idle' }, seen: null }
  if (now > progress.deadline_at * 1000) {
    return { state: { kind: 'stalled', reason: 'past its deadline with no done marker' }, seen }
  }
  const moved = !seen || seen.n !== progress.n || seen.logSize !== files.logSize
  const next: Seen = moved ? { n: progress.n, logSize: files.logSize, at: now } : seen!
  if (!moved && now - seen!.at > stallMs) {
    return { state: { kind: 'stalled', reason: `no progress for ${Math.round((now - seen!.at) / 60_000)} min` }, seen: next }
  }
  return { state: { kind: 'scanning', n: progress.n, m: progress.m }, seen: next }
}

export function describeState(state: ScanState, now: number): string {
  switch (state.kind) {
    case 'idle': return 'not scanned yet'
    case 'done': return `scanned ${age((now - state.finishedAt) / 1000)} ago`
    case 'scanning': return `scanning ${state.n}/${state.m || '?'}`
    case 'stalled': return `stalled: ${state.reason}`
    case 'failed': return `failed: ${state.tail.split('\n').pop()}`
  }
}

export function age(seconds: number): string {
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))}s`
  if (seconds < 5400) return `${Math.round(seconds / 60)}m`
  if (seconds < 129600) return `${Math.round(seconds / 3600)}h`
  return `${Math.round(seconds / 86400)}d`
}

export function size(kb: number | null): string {
  if (kb === null) return '–'
  if (kb >= 1048576) return `${(kb / 1048576).toFixed(1)} GB`
  if (kb >= 1024) return `${Math.round(kb / 1024)} MB`
  return `${kb} KB`
}

/** Rows of a `<category>.json` document. Facts are dropped except the ones the pane draws (the delete proof, a plan's
 * largest sub-folders and gate, a tmux session's command and folder); the rest would only fill the store. */
export function rowsFromDoc(text: string): { rows: ScanRow[]; generatedAt: number | null; note: string | null } {
  try {
    const doc = JSON.parse(text)
    const rows: ScanRow[] = (Array.isArray(doc.items) ? doc.items : []).map((item: ScanRow) => ({ ...item, facts: keptFacts(item.facts) }))
    const errors = [doc.error, ...(doc.repos ?? []).map((r: any) => r.error ?? r.gh_error)].filter(Boolean)
    return { rows, generatedAt: typeof doc.generated_at === 'number' ? doc.generated_at : null, note: errors.length ? errors.join('; ') : null }
  } catch {
    return { rows: [], generatedAt: null, note: 'scan output unreadable' }
  }
}

function keptFacts(facts: Record<string, unknown> | undefined): Record<string, unknown> {
  const kept: Record<string, unknown> = {}
  if (facts?.proof) kept.proof = facts.proof
  if (Array.isArray(facts?.largest)) kept.largest = facts.largest
  if (facts?.gate) kept.gate = facts.gate
  if (typeof facts?.cmd === 'string') kept.cmd = facts.cmd
  if (typeof facts?.last_commit === 'string') kept.last_commit = facts.last_commit
  if (typeof facts?.work_summary === 'string') kept.work_summary = facts.work_summary
  if (typeof facts?.cwd === 'string') kept.cwd = facts.cwd
  return kept
}

export function scanCategories(settings: DashboardSettings): ScanCategory[] {
  const on = settings.categories
  const list: ScanCategory[] = []
  if (on.worktrees) list.push('worktrees')
  if (on.local_branches || on.remote_branches) list.push('branches')
  if (on.plans) list.push('plans')
  if (on.tmux) list.push('tmux')
  return list
}
