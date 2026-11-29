import type { Category, ScanCategory, ScanRow, Scans, DashboardSettings, Verdict, View } from '../types'
import { age, describeState, size } from './scan-runner'
import { CATEGORIES, CATEGORY_LABELS } from './settings'

const ORDER: Record<Verdict, number> = { orphan: 0, prune: 1, flag: 2, keep: 3 }
const COLORS: Record<Verdict, string> = { prune: 'green', orphan: 'green', flag: 'yellow', keep: 'gray' }
const MAX_ROWS = 300

export const scanOf = (c: Category): ScanCategory => (c === 'local_branches' || c === 'remote_branches' ? 'branches' : c)

export function rowsFor(scans: Scans, c: Category): ScanRow[] {
  return scans.rows[scanOf(c)].filter(r => r.category === c)
    .sort((a, b) => ORDER[a.verdict] - ORDER[b.verdict] || (b.size_kb ?? 0) - (a.size_kb ?? 0))
}

export function totals(scans: Scans, settings: DashboardSettings) {
  const shown = CATEGORIES.filter(c => settings.categories[c]).flatMap(c => rowsFor(scans, c))
  const count = (v: Verdict) => shown.filter(r => r.verdict === v).length
  const disk = shown.filter(r => r.category !== 'tmux' && (r.verdict === 'prune' || r.verdict === 'orphan'))
  return { prune: count('prune') + count('orphan'), flag: count('flag'), keep: count('keep'), pruneKb: disk.reduce((t, r) => t + (r.size_kb ?? 0), 0) }
}

type Actions = { tab: (c: Category) => Promise<unknown>; refresh: () => Promise<unknown>; settings: () => Promise<unknown> }

export function drawPane(ui: any, scans: Scans, settings: DashboardSettings, view: View, now: number, act: Actions) {
  const { Box, Text, Button } = ui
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
      {rows.slice(0, MAX_ROWS).map(row => (
        <Box flexDirection="column">
          <Text>
            <Text color={COLORS[row.verdict]} bold>{row.verdict}</Text> {row.name}
            <Text dimColor> · {isMemory ? `mem ${size(row.size_kb)}` : size(row.size_kb)} · {row.mtime === null ? 'age ?' : age(now / 1000 - row.mtime)}{row.repo ? ` · ${row.repo.split('/').pop()}` : ''}</Text>
          </Text>
          <Text dimColor wrap="wrap">{row.evidence}</Text>
        </Box>
      ))}
      {rows.length > MAX_ROWS && <Text dimColor>and {rows.length - MAX_ROWS} more</Text>}
    </Box>
  )
}
