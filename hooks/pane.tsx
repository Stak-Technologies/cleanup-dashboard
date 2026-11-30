import type { Category, ScanCategory, ScanRow, Scans, DashboardSettings, Verdict, View, Pending } from '../types'
import { canDelete, drawConfirm, isPrunable, pendingBatch, pendingOne, proofLine, shownVerdict } from './confirm'
import { age, describeState, size } from './scan-runner'
import { CATEGORIES, CATEGORY_LABELS } from './settings'

const ORDER: Record<Verdict, number> = { orphan: 0, prune: 1, flag: 2, keep: 3 }
const COLORS: Record<Verdict, string> = { prune: 'green', orphan: 'green', flag: 'yellow', keep: 'gray' }
// The engine unmounts a pane whose tree serializes past 100,000 characters; the rows get this share of it.
const ROW_BUDGET = 40_000

export const scanOf = (c: Category): ScanCategory => (c === 'local_branches' || c === 'remote_branches' ? 'branches' : c)

export function rowsFor(scans: Scans, c: Category): ScanRow[] {
  return scans.rows[scanOf(c)].filter(r => r.category === c)
    .sort((a, b) => ORDER[shownVerdict(a)] - ORDER[shownVerdict(b)] || (b.size_kb ?? 0) - (a.size_kb ?? 0))
}

export function totals(scans: Scans, settings: DashboardSettings) {
  const shown = CATEGORIES.filter(c => settings.categories[c]).flatMap(c => rowsFor(scans, c))
  const count = (v: Verdict) => shown.filter(r => shownVerdict(r) === v).length
  const disk = shown.filter(r => r.category !== 'tmux' && (shownVerdict(r) === 'prune' || shownVerdict(r) === 'orphan'))
  return { prune: count('prune') + count('orphan'), flag: count('flag'), keep: count('keep'), pruneKb: disk.reduce((t, r) => t + (r.size_kb ?? 0), 0) }
}

type Actions = {
  tab: (c: Category) => Promise<unknown>; refresh: () => Promise<unknown>; settings: () => Promise<unknown>
  check: (id: string) => Promise<unknown>; ask: (p: Pending) => Promise<unknown>; page: (offset: number) => Promise<unknown>
  confirm: (typed?: string) => Promise<unknown>; cancel: () => Promise<unknown>
}

export function drawPane(ui: any, scans: Scans, settings: DashboardSettings, view: View, now: number, act: Actions) {
  const { Box, Text, Button } = ui
  if (view.pending) return drawConfirm(ui, view.pending, view.isDeleting, view.deleteNote, act)
  const tabs = CATEGORIES.filter(c => settings.categories[c])
  const tab = tabs.includes(view.tab) ? view.tab : tabs[0]
  const t = totals(scans, settings)
  if (!tab) {
    return (
      <Box flexDirection="column" gap={1}>
        <Text>Every category is switched off.</Text>
        <Button key="open-settings" label="Settings" onPress={act.settings} />
      </Box>
    )
  }
  const rows = rowsFor(scans, tab)
  const scan = scanOf(tab)
  const isMemory = tab === 'tmux'
  const checked = rows.filter(r => view.checked.includes(r.id) && isPrunable(r))
  const prunable = rows.filter(isPrunable)
  const drawRow = (row: ScanRow) => {
    const verdict = shownVerdict(row)
    const why = proofLine(row)
    const result = view.results[row.id]
    const largest = tab === 'plans' ? ((row.facts.largest as { path: string; size_kb: number }[] | undefined) ?? []) : []
    return (
      <Box key={`row-${row.id}`} flexDirection="column">
        <Box flexDirection="row" gap={1}>
          {isPrunable(row) && <Button key={`check-${row.id}`} label={view.checked.includes(row.id) ? '☑' : '☐'} onPress={() => act.check(row.id)} />}
          <Text>
            <Text color={COLORS[verdict]} bold>{verdict}</Text> {row.name}
            <Text dimColor> · {isMemory ? `mem ${size(row.size_kb)}` : size(row.size_kb)} · {row.mtime === null ? 'age ?' : age(now / 1000 - row.mtime)}{row.repo ? ` · ${row.repo.split('/').pop()}` : ''}</Text>
          </Text>
          {canDelete(row) && <Button key={`delete-${row.id}`} label={verdict === 'flag' ? 'delete…' : 'delete'} onPress={() => act.ask(pendingOne(row))} />}
        </Box>
        <Text dimColor wrap="wrap">{row.evidence}</Text>
        {why && <Text dimColor wrap="wrap">{why}</Text>}
        {row.category === 'remote_branches' && <Text dimColor wrap="wrap">show-only; to delete: git -C {row.repo} push origin --delete {row.name}</Text>}
        {largest.map(l => (
          <Box flexDirection="row" gap={1}>
            <Text dimColor>  {l.path} · {size(l.size_kb)}</Text>
            {!l.path.endsWith('.md') && <Button key={`trash-${row.id}/${l.path}`} label="to Trash" onPress={() => act.ask(pendingOne(row, l))} />}
          </Box>
        ))}
        {result && <Text color={result.status === 'REMOVED' ? 'green' : 'yellow'} wrap="wrap">{result.status === 'REMOVED' ? 'removed' : 'skipped'}: {result.reason}</Text>}
      </Box>
    )
  }
  const first = Math.min(view.offset ?? 0, Math.max(0, rows.length - 1))
  const page: unknown[] = []
  let used = 0
  for (const row of rows.slice(first)) {
    const drawn = drawRow(row)
    const cost = JSON.stringify(drawn).length
    if (page.length > 0 && used + cost > ROW_BUDGET) break
    page.push(drawn)
    used += cost
  }
  const last = first + page.length
  let previous = first
  for (let cost = 0; previous > 0; previous--) {
    cost += JSON.stringify(drawRow(rows[previous - 1]!)).length
    if (cost > ROW_BUDGET && previous < first) break
  }
  return (
    <Box flexDirection="column" gap={1}>
      <Box flexDirection="row" justifyContent="space-between">
        <Text bold>{size(t.pruneKb)} to prune · {t.prune} prune · {t.flag} flag · {t.keep} keep</Text>
        <Box flexDirection="row" gap={1}>
          <Button key="refresh" label="Refresh" onPress={act.refresh} />
          <Button key="open-settings" label="Settings" onPress={act.settings} />
        </Box>
      </Box>
      {settings.repos.length === 0 && <Text dimColor>No repos chosen yet: open Settings to add some.</Text>}
      <Box flexDirection="row" flexWrap="wrap" gap={1}>
        {tabs.map(c => (
          <Button key={`tab-${c}`} variant={c === tab ? 'primary' : 'secondary'} label={`${CATEGORY_LABELS[c]} ${rowsFor(scans, c).length}`} onPress={() => act.tab(c)} />
        ))}
      </Box>
      <Text dimColor>{describeState(scans.states[scan], now)}{scans.notes[scan] ? ` · ${scans.notes[scan]}` : ''}</Text>
      {rows.length === 0 && <Text dimColor>Nothing to show.</Text>}
      {(checked.length > 0 || prunable.length > 0) && (
        <Box flexDirection="row" gap={1}>
          {checked.length > 0 && <Button key="delete-checked" label={`Delete checked (${checked.length})`} onPress={() => act.ask(pendingBatch(checked))} />}
          {prunable.length > 0 && <Button key="delete-all-prune" label={`Delete all prune (${prunable.length})`} onPress={() => act.ask(pendingBatch(prunable))} />}
        </Box>
      )}
      {view.deleteNote && <Text wrap="wrap">{view.deleteNote}</Text>}
      {(first > 0 || last < rows.length) && (
        <Box flexDirection="row" gap={1} alignItems="center">
          <Text dimColor>{first + 1}–{last} of {rows.length}</Text>
          {first > 0 && <Button key="page-prev" label="Previous" onPress={() => act.page(previous)} />}
          {last < rows.length && <Button key="page-next" label="Next" onPress={() => act.page(last)} />}
        </Box>
      )}
      {page}
    </Box>
  )
}
