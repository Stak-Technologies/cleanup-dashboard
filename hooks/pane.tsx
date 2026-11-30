import type { Category, ScanCategory, ScanRow, Scans, DashboardSettings, Verdict, VerdictFilter, View, Pending } from '../types'
import { canDelete, checklist, count, drawConfirm, evidenceParts, goodToKnow, hasBlocker, isPrunable, pendingBatch, pendingOne, proofOf, reasonPhrase, shownVerdict, tilde } from './confirm'
import type { CheckLine } from './confirm'
import { age, describeState, size } from './scan-runner'
import { CATEGORIES, CATEGORY_LABELS } from './settings'

const ORDER: Record<Verdict, number> = { orphan: 0, prune: 1, flag: 2, keep: 3 }
// The engine unmounts a pane whose tree serializes past 100,000 characters; the rows get this share of it.
const ROW_BUDGET = 40_000
const FILTERS: VerdictFilter[] = ['prune', 'flag', 'keep']
const BRANCH_CLIP = 40

const VERDICT_LOOK: Record<Verdict, { glyph: string; label: string; color?: string }> = {
  prune: { glyph: '✓', label: 'Safe to delete', color: 'success' },
  orphan: { glyph: '✓', label: 'Safe to delete', color: 'success' },
  flag: { glyph: '!', label: 'Check first', color: 'warning' },
  keep: { glyph: '–', label: 'Keep' },
}
const GLYPH_COLOR: Record<CheckLine['glyph'], string | undefined> = { '✓': 'success', '✗': 'error', '!': 'warning', '•': undefined }
const VERB: Record<Category, string> = { worktrees: 'Delete', local_branches: 'Delete', remote_branches: 'Delete', plans: 'Trash', tmux: 'End' }
const ROW_ACTION: Record<Category, string> = { worktrees: 'Delete', local_branches: 'Delete', remote_branches: 'Delete', plans: 'Trash plan', tmux: 'End' }

export const scanOf = (c: Category): ScanCategory => (c === 'local_branches' || c === 'remote_branches' ? 'branches' : c)

export function rowsFor(scans: Scans, c: Category): ScanRow[] {
  return scans.rows[scanOf(c)].filter(r => r.category === c)
    .sort((a, b) => ORDER[shownVerdict(a)] - ORDER[shownVerdict(b)] || (b.size_kb ?? 0) - (a.size_kb ?? 0))
}

const filterOf = (row: ScanRow): VerdictFilter => {
  const verdict = shownVerdict(row)
  return verdict === 'orphan' ? 'prune' : verdict
}

export function totals(scans: Scans, settings: DashboardSettings) {
  const shown = CATEGORIES.filter(c => settings.categories[c]).flatMap(c => rowsFor(scans, c))
  const count = (v: Verdict) => shown.filter(r => shownVerdict(r) === v).length
  const disk = shown.filter(r => r.category !== 'tmux' && (shownVerdict(r) === 'prune' || shownVerdict(r) === 'orphan'))
  return { prune: count('prune') + count('orphan'), flag: count('flag'), keep: count('keep'), pruneKb: disk.reduce((t, r) => t + (r.size_kb ?? 0), 0) }
}

function explainer(tab: Category, filter: VerdictFilter): string {
  if (tab === 'remote_branches') return 'View only. This pane never deletes remote branches; open a row for the command to do it yourself.'
  if (tab === 'plans' && filter === 'prune') return "Marked finished and nothing is using them. They go to the macOS Trash; the plan's notes are kept."
  if (tab === 'plans' && filter === 'flag') return 'Nothing is using these, but they are not marked finished. Open one to trash just its big folders.'
  if (tab === 'tmux' && filter === 'prune') return 'Paused with a saved checkpoint, or left over from a session that is gone. Nobody is attached.'
  if (filter === 'prune') return 'Proven safe: every commit is on staging or main, no file exists only here, and nothing is using it. Each item is checked again right before it is deleted.'
  if (filter === 'flag') return 'Not proven safe. Open a row to see exactly what would be lost. These go one at a time: you review the list and type the name.'
  return 'In use or recently worked on. These cannot be deleted from here.'
}

const repoName = (row: ScanRow) => row.repo?.split('/').pop() ?? 'an unknown repo'
const shortHead = (row: ScanRow) => row.head?.slice(0, 8) ?? '?'

function whatItIs(row: ScanRow, ago: string): [string, string] {
  const sized = `${size(row.size_kb)} · changed ${ago} ago`
  switch (row.category) {
    case 'worktrees':
      return [row.branch ? `A worktree: an extra working copy of ${repoName(row)}, on branch ${row.branch}.`
        : `A worktree: an extra working copy of ${repoName(row)}, not on a branch (a scratch copy at commit ${shortHead(row)}).`,
      `${tilde(row.path ?? row.name)} · ${sized}`]
    case 'local_branches': return [`A local branch in ${repoName(row)}.`, `Latest commit ${shortHead(row)} · ${ago} ago`]
    case 'remote_branches': return [`A branch on the remote (origin) of ${repoName(row)}.`, `Latest commit ${shortHead(row)} · ${ago} ago`]
    case 'plans': return [`A plan folder: ${tilde(row.path ?? row.name)}.`, sized]
    case 'tmux': {
      const { cmd, cwd } = row.facts as { cmd?: string; cwd?: string }
      return ['A tmux session: a terminal that keeps running in the background.',
        `${size(row.size_kb)} memory · started ${ago} ago${cmd && cwd ? ` · ${cmd} in ${cwd}` : ''}`]
    }
  }
}

function whatItDoes(row: ScanRow): string {
  const verdict = shownVerdict(row)
  if (verdict === 'keep') return 'Kept items cannot be deleted from here.'
  if (row.category === 'plans') return 'Moves everything except the top-level .md notes to the macOS Trash. Checked again first.'
  if (row.category === 'tmux') return 'Ends the session and everything running in it; its watchdog and monitor go first. It is checked again first and skipped if someone is attached or it turns out to be busy.'
  if (verdict === 'flag') return hasBlocker(row) ? 'This cannot be deleted from here.'
    : 'To delete it anyway, press Review. You see everything that would be lost and type the name. A backup is saved first and kept 30 days.'
  return row.category === 'worktrees'
    ? 'Deleting removes this folder only. The branch and its commits stay. It is checked again right before it goes; if anything changed it is left alone.'
    : 'Deleting removes the local branch name only. It is refused if the branch moved since this scan.'
}

function verdictHeading(row: ScanRow): string {
  const verdict = shownVerdict(row)
  if (verdict === 'keep') return 'Why it is kept'
  if (verdict === 'flag') return row.category === 'plans' ? 'Nothing is using it, but it is not marked finished' : 'Not proven safe: what would be lost'
  return row.category === 'plans' ? 'Why it is safe to trash' : 'Why it is safe to delete'
}

// A plan sub-folder delete re-checks the worktree and tmux facts only (plan_gate open_prs=False), so only those block it.
const isLive = (row: ScanRow) => evidenceParts(row).some(p => /^(worktree still exists|tmux lane still running)/i.test(p))

type Actions = {
  tab: (c: Category) => Promise<unknown>; refresh: () => Promise<unknown>; settings: () => Promise<unknown>
  check: (id: string) => Promise<unknown>; ask: (p: Pending) => Promise<unknown>; page: (offset: number) => Promise<unknown>
  filter: (f: VerdictFilter) => Promise<unknown>; toggle: (id: string) => Promise<unknown>; expandAll: (isOpen: boolean) => Promise<unknown>
  checkAll: (ids: string[]) => Promise<unknown>; uncheckAll: (ids: string[]) => Promise<unknown>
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
  const tabRows = rowsFor(scans, tab)
  const byFilter = Object.fromEntries(FILTERS.map(f => [f, tabRows.filter(r => filterOf(r) === f)])) as Record<VerdictFilter, ScanRow[]>
  const filter = view.filter && byFilter[view.filter].length ? view.filter : FILTERS.find(f => byFilter[f].length) ?? 'prune'
  const rows = byFilter[filter]
  const scan = scanOf(tab)
  const prunable = tabRows.filter(isPrunable)
  const checked = prunable.filter(r => view.checked.includes(r.id))
  const hasChecks = filter === 'prune' && tab !== 'remote_branches'
  const showsSize = tab === 'worktrees' || tab === 'plans'
  const sumKb = (list: ScanRow[]) => list.reduce((total, r) => total + (r.size_kb ?? 0), 0)
  const isOpen = (id: string) => view.expandAll !== view.toggled.includes(id)
  const ago = (row: ScanRow) => (row.mtime === null ? '?' : age(now / 1000 - row.mtime))

  const meta = (row: ScanRow) => {
    if (tab === 'local_branches' || tab === 'remote_branches') return `last commit ${ago(row)} ago`
    if (tab === 'tmux') return `${size(row.size_kb)} memory · started ${ago(row)} ago`
    return `${size(row.size_kb)} · changed ${ago(row)} ago`
  }
  const what = (row: ScanRow) => {
    if (tab === 'worktrees') return row.branch ? (row.branch.length > BRANCH_CLIP ? `${row.branch.slice(0, BRANCH_CLIP - 1)}…` : row.branch) : 'no branch'
    if ((tab === 'local_branches' || tab === 'remote_branches') && settings.repos.length > 1) return row.repo?.split('/').pop() ?? ''
    return ''
  }
  const action = (row: ScanRow) => {
    const verdict = shownVerdict(row)
    if (row.category === 'remote_branches') return <Text dimColor>view only</Text>
    if (!canDelete(row)) return <Text dimColor>kept</Text>
    if (verdict === 'flag' && hasBlocker(row)) return <Text dimColor>can't delete here</Text>
    if (verdict === 'flag') return <Button key={`delete-${row.id}`} onPress={() => act.ask(pendingOne(row))}><Text color="warning">Review…</Text></Button>
    return <Button key={`delete-${row.id}`} onPress={() => act.ask(pendingOne(row))}><Text color="error" bold>{ROW_ACTION[row.category]}</Text></Button>
  }
  const lineList = (lines: CheckLine[]) => lines.map(l => (
    <Box flexDirection="column">
      <Text wrap="wrap"><Text color={GLYPH_COLOR[l.glyph]} dimColor={l.glyph === '•'}>{l.glyph}</Text> {l.text}</Text>
      {(l.sub ?? []).map(s => <Text dimColor wrap="wrap">    · {s}</Text>)}
    </Box>
  ))
  const block = (heading: string, ...children: unknown[]) => (
    <Box flexDirection="column">
      <Text bold>{heading}</Text>
      {children.flat()}
    </Box>
  )
  const subFolders = (row: ScanRow) => {
    const largest = [...((row.facts.largest as { path: string; size_kb: number }[] | undefined) ?? [])].sort((a, b) => a.path.localeCompare(b.path))
    if (!largest.length) return null
    const live = isLive(row)
    return block('Biggest folders inside',
      largest.map(l => (
        <Box flexDirection="row" gap={1}>
          <Text>{'  '.repeat(l.path.split('/').length - 1)}{l.path.split('/').pop()}</Text>
          <Text dimColor>{size(l.size_kb)}</Text>
          {!live && !l.path.endsWith('.md') && (
            <Button key={`trash-${row.id}/${l.path}`} onPress={() => act.ask(pendingOne(row, l))}><Text color="error">Trash folder</Text></Button>
          )}
        </Box>
      )),
      <Text dimColor wrap="wrap">{live ? "These cannot be trashed while the plan's worktree or tmux session is live."
        : 'Not in use. Trash a folder to free space and keep the plan and its notes. Folders go to the macOS Trash; the space comes back when you empty it. Trashing a folder takes the folders inside it too.'}</Text>)
  }
  const body = (row: ScanRow) => {
    const verdict = shownVerdict(row)
    const [sentence, facts] = whatItIs(row, ago(row))
    const lines = checklist(row)
    const splitsFine = verdict === 'flag' && !!proofOf(row)
    const lost = splitsFine ? lines.filter(l => l.glyph !== '✓') : lines
    const fine = splitsFine ? lines.filter(l => l.glyph === '✓') : []
    const known = goodToKnow(row)
    const remote = row.category === 'remote_branches'
    return (
      <Box flexDirection="column" paddingLeft={2} marginTop={1} gap={1}>
        {block('What it is', <Text wrap="wrap">{sentence}</Text>, <Text dimColor wrap="wrap">{facts}</Text>)}
        {block(verdictHeading(row), lineList(lost))}
        {fine.length > 0 && block('Checked and fine', lineList(fine))}
        {known.length > 0 && block('Good to know', lineList(known.map(text => ({ glyph: '•', text }))))}
        {row.category === 'plans' && subFolders(row)}
        {remote && verdict !== 'keep' && (
          <Box flexDirection="column">
            {verdict === 'flag' && <Text color="warning" wrap="wrap">Not proven safe: look at the commits first.</Text>}
            <Text dimColor wrap="wrap">This pane never deletes remote branches. To delete it yourself:</Text>
            <Text mono wrap="wrap">git -C {row.repo} push origin --delete {row.name}</Text>
          </Box>
        )}
        {!remote && <Text dimColor wrap="wrap">{whatItDoes(row)}</Text>}
      </Box>
    )
  }
  const drawRow = (row: ScanRow) => {
    const verdict = shownVerdict(row)
    const look = VERDICT_LOOK[verdict]
    const kept = verdict === 'keep'
    const result = view.results[row.id]
    const open = isOpen(row.id)
    const detail = what(row)
    return (
      <Box flexDirection="column" borderStyle="round" borderColor="inactive" paddingX={1}>
        <Box flexDirection="row" justifyContent="space-between">
          <Box flexDirection="row" gap={1} flexShrink={1}>
            {hasChecks && isPrunable(row) && <Button key={`check-${row.id}`} plain label={view.checked.includes(row.id) ? '☑' : '☐'} onPress={() => act.check(row.id)} />}
            <Button key={`toggle-${row.id}`} plain onPress={() => act.toggle(row.id)}>
              {open ? '▾ ' : '▸ '}<Text bold={!kept} dimColor={kept}>{row.name}</Text>{detail && <Text dimColor> · {detail}</Text>}
            </Button>
          </Box>
          {action(row)}
        </Box>
        <Text wrap="wrap" dimColor={kept}><Text color={look.color}>{look.glyph} {look.label}</Text> · {reasonPhrase(row)}<Text dimColor> · {meta(row)}</Text></Text>
        {result?.status === 'SKIPPED' && <Text color="warning" wrap="wrap">Skipped, left alone: {result.reason}</Text>}
        {open && body(row)}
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
  const paging = (suffix: string) => (first > 0 || last < rows.length) && (
    <Box flexDirection="row" gap={1} alignItems="center">
      <Text dimColor>{first + 1}–{last} of {count(rows.length)}</Text>
      {first > 0 && <Button key={`page-prev${suffix}`} label="Previous" onPress={() => act.page(previous)} />}
      {last < rows.length && <Button key={`page-next${suffix}`} label="Next" onPress={() => act.page(last)} />}
    </Box>
  )
  const safeCount = (c: Category) => rowsFor(scans, c).filter(r => filterOf(r) === 'prune').length
  const prunableIds = prunable.map(r => r.id)
  return (
    <Box flexDirection="column" gap={1}>
      <Box flexDirection="column">
        <Box flexDirection="row" justifyContent="space-between">
          <Text bold size="heading">{size(t.pruneKb)} safe to delete now</Text>
          <Box flexDirection="row" gap={1}>
            <Button key="refresh" label="Refresh" onPress={act.refresh} />
            <Button key="open-settings" label="Settings" onPress={act.settings} />
          </Box>
        </Box>
        <Text dimColor>{count(t.prune)} proven safe · {count(t.flag)} to check first · {count(t.keep)} kept</Text>
      </Box>
      {settings.repos.length === 0 && <Text dimColor>No repos chosen yet: open Settings to add some.</Text>}
      <Box flexDirection="row" flexWrap="wrap" gap={1}>
        {tabs.map(c => {
          const safe = safeCount(c)
          return <Button key={`tab-${c}`} variant={c === tab ? 'primary' : 'secondary'} label={safe ? `${CATEGORY_LABELS[c]} · ${count(safe)} safe` : CATEGORY_LABELS[c]} onPress={() => act.tab(c)} />
        })}
      </Box>
      <Text dimColor>{describeState(scans.states[scan], now)}{scans.notes[scan] ? ` · ${scans.notes[scan]}` : ''}</Text>
      {tabRows.length === 0 && <Text dimColor>Nothing here.</Text>}
      {tabRows.length > 0 && (
        <Box flexDirection="column" gap={1}>
          <Box flexDirection="row" flexWrap="wrap" gap={1}>
            {byFilter.prune.length > 0 && <Button key="filter-prune" variant={filter === 'prune' ? 'primary' : 'secondary'}
              label={`✓ Safe to delete ${count(byFilter.prune.length)}${showsSize ? ` · ${size(sumKb(byFilter.prune))}` : ''}`} onPress={() => act.filter('prune')} />}
            {byFilter.flag.length > 0 && <Button key="filter-flag" variant={filter === 'flag' ? 'primary' : 'secondary'}
              label={`! Check first ${count(byFilter.flag.length)}`} onPress={() => act.filter('flag')} />}
            {byFilter.keep.length > 0 && <Button key="filter-keep" variant={filter === 'keep' ? 'primary' : 'secondary'} dimColor
              label={`Keep ${count(byFilter.keep.length)}`} onPress={() => act.filter('keep')} />}
          </Box>
          <Text dimColor wrap="wrap">{explainer(tab, filter)}</Text>
          <Box flexDirection="row" flexWrap="wrap" gap={1}>
            <Button key="expand-all" label="Expand all" onPress={() => act.expandAll(true)} />
            <Button key="collapse-all" label="Collapse all" onPress={() => act.expandAll(false)} />
            {hasChecks && <Button key="check-all" label="Check all" onPress={() => act.checkAll(prunableIds)} />}
            {hasChecks && <Button key="uncheck-all" label="Uncheck all" onPress={() => act.uncheckAll(prunableIds)} />}
          </Box>
          <Box flexDirection="row" justifyContent="space-between" flexWrap="wrap" gap={1}>
            {checked.length > 0
              ? <Button key="delete-checked" variant="primary" label={`${VERB[tab]} checked (${count(checked.length)})${showsSize ? ` · ${size(sumKb(checked))}` : ''}`}
                onPress={() => act.ask(pendingBatch(checked))} />
              : hasChecks && <Text dimColor>Tick items to delete several at once.</Text>}
            {paging('')}
          </Box>
        </Box>
      )}
      {view.deleteNote && <Text wrap="wrap">{view.deleteNote}</Text>}
      {page}
      {paging('-bottom')}
    </Box>
  )
}
