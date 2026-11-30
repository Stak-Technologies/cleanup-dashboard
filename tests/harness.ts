import { mock } from 'claude-code/testing'

// A stand-in host for the mod's tests: a file map for $.fs and canned answers for $.process.run.
export const HOME = '/home/u'
export const OUT = `${HOME}/.cache/cleanup-dashboard`
export const CONFIG = `${HOME}/.config/cleanup-dashboard/config.json`

export const row = (category: string, name: string, verdict: string, sizeKb: number, evidence: string, repo: string | null = '/r/app') => ({
  id: `${category}:${name}`, category, repo, name, path: null, branch: null, head: null, size_kb: sizeKb, mtime: 1_799_990_000, verdict, evidence, facts: { anything: true },
})

export function scanFiles(items: Record<string, unknown[]>) {
  const files: Record<string, string> = {}
  for (const [category, rows] of Object.entries(items)) {
    files[`${OUT}/${category}.json`] = JSON.stringify({ version: 1, category, generated_at: 1_800_000_000, items: rows, stats: { total: rows.length, reused: 0 } })
    files[`${OUT}/${category}.done`] = JSON.stringify({ exit: 0, tail: '', finished_at: 1_799_999_990 })
    files[`${OUT}/${category}.progress.json`] = JSON.stringify({ n: rows.length, m: rows.length, updated_at: 1, started_at: 1, deadline_at: 9e9, pid: 1 })
  }
  return files
}

export const NOW = 1_800_000_000_000

type RemoveReply = (items: any[]) => unknown[]

export function host(on: any, files: Record<string, string>, found: string[] = [], store: Record<string, unknown> = {}, onRemove?: RemoveReply) {
  const runs: string[][] = []
  const clock = mock.clock(on, { now: NOW })
  const saved: Record<string, unknown> = JSON.parse(JSON.stringify(store))
  on('store.get', (_: unknown, e: { key: string }) => ({ value: saved[e.key] }))
  on('store.set', (_: unknown, e: { key: string; value: unknown }) => {
    saved[e.key] = JSON.parse(JSON.stringify(e.value))
    return { value: undefined }
  })
  on('process.run', (_: unknown, e: { argv: string[] }) => {
    runs.push([...e.argv])
    const [cmd] = e.argv
    if (cmd === 'sh') return { value: { exitCode: 0, stdout: HOME, stderr: '' } }
    if (cmd === 'mv') {
      files[e.argv[3]!] = files[e.argv[2]!]!
      delete files[e.argv[2]!]
    }
    if (e.argv.includes('remove') && onRemove) {
      const items = JSON.parse(files[e.argv[e.argv.indexOf('--items') + 1]!]!)
      return { value: { exitCode: 0, stdout: JSON.stringify({ results: onRemove(items) }), stderr: '' } }
    }
    if (e.argv.includes('find-repos')) return { value: { exitCode: 0, stdout: JSON.stringify(found.map(path => ({ path, worktrees: 2 }))), stderr: '' } }
    return { value: { exitCode: 0, stdout: '{"started": true}', stderr: '' } }
  })
  on('fs.read', (_: unknown, e: { path: string }) => {
    if (!(e.path in files)) throw new Error(`ENOENT ${e.path}`)
    // The engine's $.fs.read rejects an answer over 4 MiB.
    if (files[e.path]!.length > 4 * 1024 * 1024) throw new Error(`over 4 MiB: ${e.path}`)
    return { value: files[e.path] }
  })
  on('fs.write', (_: unknown, e: { path: string; text: string }) => {
    files[e.path] = e.text
    return { value: undefined }
  })
  on('fs.stat', (_: unknown, e: { path: string }) => {
    if (!(e.path in files)) throw new Error(`ENOENT ${e.path}`)
    return { value: { kind: 'file', size: files[e.path]!.length, mtimeMs: 0, isLink: false } }
  })
  on('command.register', () => ({ value: { command: 'cleanup' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  return { runs, clock, saved }
}

export const PANE = {
  plugin: 'cleanup-dashboard', component: 'Pane', requestId: 'cleanup-dashboard',
  props: { title: 'Cleanup', isFocused: false, bodyColumns: 100, placement: 'dock', scroll: { offset: 0, bodyRows: 80 }, view: {} },
} as const
