import { atom, read, update } from 'claude-code'
import type { EngineInterface as Engine, Register } from 'claude-code'

import type { Category, DeleteResult, Pending, ScanCategory, Scans, DashboardSettings, VerdictFilter, View } from '../types'
import { VERB, applyResults, evidencePhrase, proofSentence, tilde } from './confirm'
import { rowsFromDoc, scanCategories, scanState } from './scan-runner'
import type { DoneMarker, ProgressFile } from './scan-runner'
import { DEFAULT_SETTINGS, configFromSettings, drawSettings, parseFoundRepos, settingsFromConfig } from './settings'
import { drawPane } from './pane'

const PANE = 'cleanup-dashboard'
const TITLE = 'Cleanup'
const POLL_MS = 3_000
// A refresh asked for within this long of the last finished scan reuses it.
const FRESH_MS = 60_000
const SCAN_CATEGORIES: ScanCategory[] = ['worktrees', 'branches', 'plans', 'tmux']
const per = <T,>(value: () => T) => Object.fromEntries(SCAN_CATEGORIES.map(c => [c, value()])) as Record<ScanCategory, T>
const EMPTY_SCANS: Scans = { rows: per(() => []), states: per(() => ({ kind: 'idle' as const })), seen: per(() => null), generatedAt: per(() => null), notes: per(() => null) }
const DEFAULT_VIEW: View = { tab: 'worktrees', isSettings: false, discovered: [], isFinding: false, findNote: null,
  checked: [], pending: null, results: {}, isDeleting: false, deleteNote: null, offset: 0, filter: null, expandAll: false, toggled: [] }
// Deletes re-prove each item (a fetch per repo) and a tmux kill waits out a CPU sample: the ten-minute cap $.process.run allows.
const DELETE_TIMEOUT_MS = 10 * 60_000

// Change a tag when that value's shape changes: it declines what an earlier version stored.
const scans = atom({ plugin: 'cleanup-dashboard', key: 'scans' } as const, EMPTY_SCANS, { shape: 'scans-1' })
const settingsAtom = atom({ plugin: 'cleanup-dashboard', key: 'settings' } as const, DEFAULT_SETTINGS, { shape: 'settings-1' })
const view = atom({ plugin: 'cleanup-dashboard', key: 'view' } as const, DEFAULT_VIEW, { shape: 'view-4' })

let home = ''
let sessionCwd = ''
let isDeleting = false
let isPolling = false

async function run($: Engine, argv: string[], cwd?: string, timeoutMs = 20_000) {
  try {
    return await $.process.run(argv, { timeoutMs, ...(cwd ? { cwd } : {}) })
  } catch {
    return { exitCode: 1, stdout: '', stderr: '' }
  }
}

async function readText($: Engine, path: string): Promise<string | null> {
  try {
    return (await $.fs.read(path)) as string
  } catch {
    return null
  }
}

async function readJson<T>($: Engine, path: string): Promise<T | null> {
  const text = await readText($, path)
  if (text === null) return null
  try {
    return JSON.parse(text) as T
  } catch {
    return null
  }
}

const configPath = () => `${home}/.config/cleanup-dashboard/config.json`
const outDir = () => `${home}/.cache/cleanup-dashboard`
const scannersDir = ($: Engine) => `${$.plugin.root}/scanners`

async function ensureHome($: Engine) {
  home ||= (await run($, ['sh', '-c', 'printf %s "$HOME"'])).stdout
}

async function writeAtomic($: Engine, path: string, text: string) {
  const temp = `${path}.${await $.clock.now()}.tmp`
  await run($, ['mkdir', '-p', path.slice(0, path.lastIndexOf('/'))])
  await $.fs.write(temp, text)
  await run($, ['mv', '-f', temp, path])
}

async function loadSettings($: Engine) {
  const stored = await $.store.get('settings')
  const settings = stored && typeof stored === 'object'
    ? { ...DEFAULT_SETTINGS, ...(stored as DashboardSettings) }
    : settingsFromConfig((await readText($, configPath())) ?? '')
  await update($, settingsAtom, () => settings)
}

async function saveSettings($: Engine, fn: (s: DashboardSettings) => DashboardSettings) {
  const next = await update($, settingsAtom, fn)
  await $.store.set('settings', next)
  await writeAtomic($, configPath(), JSON.stringify(configFromSettings(next, (await readText($, configPath())) ?? ''), null, 2))
  return next
}

async function startScans($: Engine, force: boolean) {
  await ensureHome($)
  const settings = await read($, settingsAtom)
  const current = await read($, scans)
  const now = await $.clock.now()
  for (const category of scanCategories(settings)) {
    const state = current.states[category]
    if (!force && state.kind === 'done' && now - state.finishedAt < FRESH_MS) continue
    await run($, ['python3', '-m', 'cleanup_scan', 'start', '--category', category, '--config', configPath(), '--out', outDir()], scannersDir($))
  }
  await poll($)
}

// Reads the files the background scans write; never waits on a scan.
async function poll($: Engine) {
  if (isPolling) return
  isPolling = true
  try {
    await ensureHome($)
    const now = await $.clock.now()
    const before = await read($, scans)
    const next: Scans = { rows: { ...before.rows }, states: { ...before.states }, seen: { ...before.seen }, generatedAt: { ...before.generatedAt }, notes: { ...before.notes } }
    for (const category of SCAN_CATEGORIES) {
      const base = `${outDir()}/${category}`
      const [done, progress, log] = await Promise.all([
        readJson<DoneMarker>($, `${base}.done`),
        readJson<ProgressFile>($, `${base}.progress.json`),
        $.fs.stat(`${base}.log`).catch(() => null),
      ])
      const { state, seen } = scanState({ done, progress, logSize: log ? log.size : null }, before.seen[category], now)
      next.states[category] = state
      next.seen[category] = seen
      const text = done ? await readText($, `${base}.json`) : null
      if (done && text === null) next.notes[category] = `could not read ${base}.json (missing, or over the 4 MiB a read allows)`
      if (text !== null) {
        const doc = rowsFromDoc(text)
        if (doc.generatedAt !== before.generatedAt[category]) {
          next.rows[category] = doc.rows
          next.generatedAt[category] = doc.generatedAt
          next.notes[category] = doc.note
        }
      }
    }
    if (JSON.stringify(next) !== JSON.stringify(before)) await update($, scans, () => next)
  } finally {
    isPolling = false
  }
}

async function runDelete($: Engine, typed?: string) {
  const pending = (await read($, view)).pending
  if (!pending || isDeleting) return
  if (pending.flagged && typed !== pending.items[0]?.name) {
    await update($, view, v => ({ ...v, deleteNote: `Type ${pending.items[0]?.name} exactly to delete it.` }))
    return
  }
  isDeleting = true
  await update($, view, v => ({ ...v, isDeleting: true, deleteNote: null }))
  try {
    await ensureHome($)
    const stateDir = (await readJson<{ state_dir?: string }>($, configPath()))?.state_dir ?? `${outDir()}/state`
    const recoveryLog = tilde(`${stateDir}/recovery.log`)
    const items = pending.items.map(i => (pending.flagged ? { ...i, confirm: typed, unproven: pending.unproven, unproven_digest: pending.unprovenDigest ?? null } : i))
    const file = `${outDir()}/remove-${await $.clock.now()}.json`
    await writeAtomic($, file, JSON.stringify(items))
    const argv = ['python3', '-m', 'cleanup_scan', 'remove', '--config', configPath(), '--items', file, '--out', outDir(),
      ...(sessionCwd ? ['--session-cwd', sessionCwd] : [])]
    const done = await run($, argv, scannersDir($), DELETE_TIMEOUT_MS)
    await run($, ['rm', '-f', file])
    let results: DeleteResult[] | null = null
    try {
      results = JSON.parse(done.stdout).results
    } catch {
      results = null
    }
    if (!results) {
      await update($, view, v => ({ ...v, isDeleting: false, pending: null, deleteNote: `Delete stopped before it reported. What it did is in ${recoveryLog}. Last output: ${(done.stderr || done.stdout).trim().split('\n').pop() ?? ''}` }))
      return
    }
    const names = new Map(pending.items.map(i => [i.id, i.sub ? `${i.name}/${i.sub}` : i.name]))
    await update($, scans, s => applyResults(s, pending, results!))
    await update($, view, v => ({
      ...v, isDeleting: false, pending: null, checked: v.checked.filter(id => !results!.some(r => r.id === id)),
      results: { ...v.results, ...Object.fromEntries(results!.filter(r => r.status === 'SKIPPED').map(r => [r.id, r])) },
      deleteNote: summarizeResults(results!, names, VERB[pending.items[0]?.category ?? 'worktrees'], recoveryLog),
    }))
  } finally {
    isDeleting = false
  }
}

const NOTE_LINES = 30

const PAST: Record<string, string> = { Delete: 'Deleted', Trash: 'Trashed', End: 'Ended' }
const plainReason = (reason: string) => reason.split('; ').map(p => evidencePhrase(proofSentence(p))).join('; ')

// A whole-batch note can run to hundreds of lines; the pane tree has a size cap, and the recovery log keeps every line.
function summarizeResults(results: DeleteResult[], names: Map<string, string>, verb: string, recoveryLog: string) {
  const past = PAST[verb] ?? verb
  const removed = results.filter(r => r.status === 'REMOVED').length
  const lines = results.map(r => {
    const name = names.get(r.id) ?? r.id
    const branch = r.branch ? ` (${r.branch})` : ''
    if (r.status !== 'REMOVED') return `left alone ${name}: ${plainReason(r.reason)}${branch}`
    // A proven delete's reason is its proof list, which the row already showed.
    return `${past.toLowerCase()} ${name}${/^[A-Z]: /.test(r.reason) ? '' : `: ${plainReason(r.reason)}`}${branch}`
  })
  const head = `${past} ${removed} · Left alone ${results.length - removed}`
  const tail = results.length > NOTE_LINES ? [`First ${NOTE_LINES} shown; every delete is logged in ${recoveryLog}.`] : []
  return [head, ...lines.slice(0, NOTE_LINES), ...tail].join('\n')
}

async function findRepos($: Engine) {
  const settings = await read($, settingsAtom)
  if (settings.searchRoots.length === 0) {
    await update($, view, v => ({ ...v, findNote: 'Enter one or more folders to search first.' }))
    return
  }
  await update($, view, v => ({ ...v, isFinding: true, findNote: null }))
  const roots = settings.searchRoots.map(r => r.replace(/^~(?=\/|$)/, home))
  const result = await run($, ['python3', '-m', 'cleanup_scan', 'find-repos', ...roots.flatMap(r => ['--root', r])], scannersDir($))
  const found = parseFoundRepos(result.stdout)
  await update($, view, v => ({ ...v, isFinding: false, discovered: found,
    findNote: result.exitCode !== 0 ? 'search failed' : `${found.length} repo${found.length === 1 ? '' : 's'} with 2 or more worktrees` }))
}

// A press handler has 10 seconds; scans, finds and deletes run on after it returns and redraw through the atoms.
export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'cleanup', description: 'Show worktrees, plan folders, branches and tmux sessions with prune / flag / keep verdicts' })
    sessionCwd = e.cwd
    await ensureHome($)
    await loadSettings($)
    $.clock.every(POLL_MS, () => void poll($))

    return next(e)
  })

  on('command.run', { command: 'cleanup' }, async $ => {
    await $.ui.open({ id: PANE, title: TITLE })
    await startScans($, false)

    return { text: 'Cleanup pane opened; scans refresh in the background.' }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const ui = $.ui.resolve(e)
    const [s, settings, v, now] = await Promise.all([read($, scans), read($, settingsAtom), read($, view), $.clock.now()])
    if (v.isSettings) {
      return drawSettings(ui, settings, v.discovered, v.findNote, v.isFinding, home, {
        save: fn => saveSettings($, fn),
        find: async () => void findRepos($),
        close: async () => {
          await update($, view, old => ({ ...old, isSettings: false }))
          void startScans($, true)
        },
      })
    }
    return drawPane(ui, s, settings, v, now, {
      tab: (c: Category) => update($, view, old => ({ ...old, tab: c, offset: 0, filter: null, toggled: [], expandAll: false, checked: [] })),
      filter: (f: VerdictFilter) => update($, view, old => ({ ...old, filter: f, offset: 0, toggled: [] })),
      toggle: (id: string) => update($, view, old => ({ ...old, toggled: old.toggled.includes(id) ? old.toggled.filter(x => x !== id) : [...old.toggled, id] })),
      expandAll: (isOpen: boolean) => update($, view, old => ({ ...old, expandAll: isOpen, toggled: [] })),
      checkAll: (ids: string[]) => update($, view, old => ({ ...old, checked: [...new Set([...old.checked, ...ids])] })),
      uncheckAll: (ids: string[]) => update($, view, old => {
        const drop = new Set(ids)
        return { ...old, checked: old.checked.filter(id => !drop.has(id)) }
      }),
      page: (offset: number) => update($, view, old => ({ ...old, offset })),
      refresh: async () => void startScans($, true),
      settings: () => update($, view, old => ({ ...old, isSettings: true })),
      check: (id: string) => update($, view, old => ({ ...old, checked: old.checked.includes(id) ? old.checked.filter(x => x !== id) : [...old.checked, id] })),
      ask: (p: Pending) => update($, view, old => ({ ...old, pending: p, deleteNote: null })),
      confirm: async (typed?: string) => void runDelete($, typed),
      cancel: () => update($, view, old => ({ ...old, pending: null, deleteNote: null })),
    })
  })
}
