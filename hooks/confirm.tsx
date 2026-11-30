import type { DeleteItem, DeleteResult, Pending, Proof, ScanRow, Scans, Unproven, Verdict } from '../types'
import { size } from './scan-runner'

const SHOWN_UNPROVEN = 3
export const BACKUP_DAYS = 30

export const proofOf = (row: ScanRow): Proof | null => (row.facts?.proof as Proof | undefined) ?? null

/** The verdict the pane shows and deletes by: a row's proof decides prune; a legacy keep stays keep. */
export function shownVerdict(row: ScanRow): Verdict {
  const proof = proofOf(row)
  if (!proof) return row.verdict
  if (proof.verdict === 'prune') return 'prune'
  return row.verdict === 'keep' ? 'keep' : 'flag'
}

export const canDelete = (row: ScanRow) => row.category !== 'remote_branches' && shownVerdict(row) !== 'keep'
export const isPrunable = (row: ScanRow) => canDelete(row) && (shownVerdict(row) === 'prune' || shownVerdict(row) === 'orphan')

export function describeUnproven(u: Unproven): string {
  const what = u.sha ? `${u.sha.slice(0, 8)} ${u.subject ?? ''}`.trim() : u.path ?? ''
  return what ? `${what}: ${u.reason}` : u.reason
}

/** One line under a row: why it is safe, or what is not proven. */
export function proofLine(row: ScanRow): string | null {
  const proof = proofOf(row)
  if (!proof) return null
  if (proof.verdict === 'prune') return `why safe: ${proof.proofs.join('; ')}`
  const more = proof.unproven_count - Math.min(SHOWN_UNPROVEN, proof.unproven.length)
  return `not proven: ${proof.unproven.slice(0, SHOWN_UNPROVEN).map(describeUnproven).join('; ')}${more > 0 ? ` (+${more} more)` : ''}`
}

export function deleteItem(row: ScanRow, sub?: string): DeleteItem {
  return { id: row.id, category: row.category, name: row.name, path: row.path, repo: row.repo, branch: row.branch, ...(sub ? { sub } : {}) }
}

/** Prune-only: a flagged row never joins a batch. */
export function pendingBatch(rows: ScanRow[]): Pending {
  const prune = rows.filter(isPrunable)
  return { items: prune.map(r => deleteItem(r)), sizeKb: prune.reduce((t, r) => t + (r.category === 'tmux' ? 0 : r.size_kb ?? 0), 0), flagged: false, unproven: [] }
}

export function pendingOne(row: ScanRow, sub?: { path: string; size_kb: number }): Pending {
  const flagged = !sub && shownVerdict(row) === 'flag'
  return { items: [deleteItem(row, sub?.path)], sizeKb: sub ? sub.size_kb : row.category === 'tmux' ? 0 : row.size_kb ?? 0, flagged,
    unproven: flagged ? proofOf(row)?.unproven ?? [] : [], unprovenDigest: flagged ? proofOf(row)?.digest ?? null : null,
    unprovenCount: flagged ? proofOf(row)?.unproven_count : undefined, fileCount: flagged ? proofOf(row)?.file_count : undefined }
}

/** Unproven things no confirm can override (in use, half-finished, too much data to back up). */
export const blockers = (unproven: Unproven[]) => unproven.filter(u => u.check === 'E' || u.check === 'F' || u.hard)

/** Files the backup tar will hold: unproven entries with a path inside the item. */
export const backedUpFiles = (unproven: Unproven[]) => unproven.filter(u => u.path && !u.path.startsWith('/'))

function backupLine(pending: Pending): string {
  const files = pending.fileCount ?? backedUpFiles(pending.unproven).length
  const tar = files > 0 ? ` and a tar of the ${files} unproven file${files === 1 ? '' : 's'}`
    : '. No files are backed up: nothing listed is a file in it'
  return `A backup is written first: a git bundle of any commits not on the integration branches${tar}. It is kept under the state folder; backups are purged after ${BACKUP_DAYS} days.`
}

/** After a delete: REMOVED rows leave (a plan sub-folder only shrinks its plan); nothing else is rescanned. */
export function applyResults(scans: Scans, pending: Pending, results: DeleteResult[]): Scans {
  const removed = new Set(results.filter(r => r.status === 'REMOVED').map(r => r.id))
  const subs = new Map(pending.items.filter(i => i.sub && removed.has(i.id)).map(i => [i.id, i.sub!]))
  const rows = { ...scans.rows }
  for (const scan of Object.keys(rows) as (keyof Scans['rows'])[]) {
    rows[scan] = rows[scan].flatMap(row => {
      if (!removed.has(row.id)) return [row]
      const sub = subs.get(row.id)
      if (!sub) return []
      const largest = ((row.facts.largest as { path: string; size_kb: number }[] | undefined) ?? [])
      const gone = largest.find(l => l.path === sub)?.size_kb ?? 0
      return [{ ...row, size_kb: (row.size_kb ?? 0) - gone, facts: { ...row.facts, largest: largest.filter(l => l.path !== sub && !l.path.startsWith(`${sub}/`)) } }]
    })
  }
  return { ...scans, rows }
}

type ConfirmActions = { confirm: (typed?: string) => Promise<unknown>; cancel: () => Promise<unknown> }

export function drawConfirm(ui: any, pending: Pending, isDeleting: boolean, note: string | null, act: ConfirmActions) {
  const { Box, Text, Button, Input } = ui
  const [first] = pending.items
  const trash = pending.items.some(i => i.category === 'plans')
  const blocked = blockers(pending.unproven)
  const hidden = (pending.unprovenCount ?? pending.unproven.length) - pending.unproven.length
  return (
    <Box flexDirection="column" gap={1}>
      <Text bold>{pending.flagged ? `Delete flagged ${first?.name}?` : `Delete ${pending.items.length} item${pending.items.length === 1 ? '' : 's'} (${size(pending.sizeKb)})?`}</Text>
      {pending.items.map(i => <Text key={`pending-${i.id}${i.sub ?? ''}`}>· {i.name}{i.sub ? ` / ${i.sub}` : ''}</Text>)}
      {trash && <Text dimColor wrap="wrap">Plan folders go to the macOS Trash; that frees no space until the Trash is emptied. Top-level plan markdown is kept.</Text>}
      {pending.flagged && blocked.length > 0 && (
        <Box flexDirection="column" gap={1}>
          <Text color="red" wrap="wrap">This cannot be deleted from here:</Text>
          {blocked.map((u, n) => <Text key={`blocked-${n}`} wrap="wrap">  {u.check} · {describeUnproven(u)}</Text>)}
        </Box>
      )}
      {pending.flagged && blocked.length === 0 && (
        <Box flexDirection="column" gap={1}>
          <Text color="yellow" wrap="wrap">Not proven safe. These would be lost without the backup:</Text>
          {pending.unproven.map((u, n) => <Text key={`unproven-${n}`} wrap="wrap">  {u.check} · {describeUnproven(u)}</Text>)}
          {hidden > 0 && <Text wrap="wrap">  +{hidden} more not shown</Text>}
          <Text dimColor wrap="wrap">{backupLine(pending)}</Text>
          <Input key="confirm-name" label={`Type ${first?.name} to delete it`} placeholder={first?.name} submitLabel="delete"
            onSubmit={(text: string) => act.confirm(text.trim())} />
        </Box>
      )}
      {note && <Text color="red" wrap="wrap">{note}</Text>}
      <Box flexDirection="row" gap={1}>
        {!pending.flagged && <Button key="confirm-delete" variant="primary" label={isDeleting ? 'Deleting…' : 'Delete'} onPress={() => act.confirm()} />}
        <Button key="cancel-delete" label="Cancel" onPress={act.cancel} />
      </Box>
      <Text dimColor wrap="wrap">Each item is proven again right before it goes; anything that changed is skipped and left alone.</Text>
    </Box>
  )
}
