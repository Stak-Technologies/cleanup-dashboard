import type { Category, DeleteItem, DeleteResult, Pending, Proof, ScanRow, Scans, Unproven, Verdict } from '../types'
import { size } from './scan-runner'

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

// --- wording: the pane's plain-language reason (line 2) and checklist (expanded body) -----------------------

export type CheckLine = { glyph: '✓' | '✗' | '!' | '•'; text: string; sub?: string[] }
type Rule = [RegExp, (m: RegExpMatchArray) => string]

const SUB_CAP = 3
const OTHER_CAP = 6
// The engine serializes the whole string, whatever a Text's wrap cuts on screen: clip in code.
const CLIP = 80

const clip = (s: string) => (s.length > CLIP ? `${s.slice(0, CLIP - 1)}…` : s)
export const count = (n: number) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
const plural = (n: number, one: string, many: string) => `${count(n)} ${n === 1 ? one : many}`
const trunk = (ref: string) => ref.replace(/^origin\//, '')
const lastPart = (path: string) => path.replace(/\/+$/, '').split('/').pop() || path
const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)
const lower = (s: string) => s.charAt(0).toLowerCase() + s.slice(1)
const moreReasons = (n: number) => (n > 0 ? ` +${plural(n, 'more reason', 'more reasons')}` : '')
export const tilde = (path: string) => path.replace(/^\/(?:Users|home)\/[^/]+(?=\/|$)/, '~')

function apply(rules: Rule[], text: string): string | null {
  for (const [re, fn] of rules) {
    const m = text.match(re)
    if (m) return fn(m)
  }
  return null
}

const EVIDENCE: Rule[] = [
  [/^tip is an ancestor of origin\/(.+)$/i, m => `already merged into ${m[1]}`],
  [/^PR #(\d+) merged into (\S+) at this exact tip$/i, m => `merged into ${m[2]} by pull request #${m[1]}`],
  [/^every commit has an identical patch already on origin\/(.+)$/i, m => `all changes are already in ${m[1]}`],
  [/^(\d+) commits not on origin\/(.+)$/i, m => `${m[1]} commits not on ${m[2]}`],
  [/^not on trunk: (\d+) commits ahead of trunk$/i, m => `${m[1]} commits not on staging or main`],
  [/^not on any integration branch$/i, () => 'not merged into staging or main'],
  [/^PR #(\d+) merged from an older tip$/i, m => `pull request #${m[1]} merged an older version; commits were added since`],
  [/^PR #(\d+) merged into (\S+?)(?: \(not an integration branch\))?$/i, m => `pull request #${m[1]} merged it into ${m[2]}, not into staging or main`],
  [/^local-only, never pushed$/i, () => 'never pushed: it exists only on this computer'],
  [/^pushed$/i, () => 'a copy is on the remote'],
  [/^stale remote ref/i, () => 'the remote no longer has this branch; only a stale local record is left'],
  [/^checked out in (.+)$/i, m => `in use: checked out in ${lastPart(m[1]!)}`],
  [/^open PR #(\d+)(?: \(.*\))?$/i, m => `has an open pull request (#${m[1]})`],
  [/^touched (\d+)d ago$/i, m => `worked on ${m[1]} days ago`],
  [/^(\d+) uncommitted$/i, m => `${m[1]} unsaved edits`],
  [/^(\d+) unique ignored files$/i, m => `${m[1]} files exist only here`],
  [/^worktree still exists: (.+)$/i, m => `its worktree still exists (${lastPart(m[1]!)})`],
  [/^tmux lane still running: (.+)$/i, m => `its tmux session ${m[1]} is still running`],
  [/^open pull requests could not be checked$/i, () => 'could not check for open pull requests'],
  [/^no worktree, live lane or open PR remains$/i, () => 'nothing is using it'],
  [/^status(?: \(free text\))?: /i, () => 'it is not marked finished'],
  [/^status (\S+)$/i, m => `marked ${m[1]}`],
  [/^no status recorded$/i, () => 'no status recorded'],
  [/^PAUSED .*, checkpoint \S+m old, idle$/, () => 'paused and saved; it can be resumed from its checkpoint'],
  [/^(?:mon|dog) of a lane that no longer exists$/i, () => 'helper left over from a session that is gone'],
  [/^idle \S+m with a checkpoint but no PAUSED marker$/i, () => 'idle, has a checkpoint but was never marked paused'],
  [/^idle, no checkpoint\/PAUSED evidence/i, () => 'idle, with nothing saved: ending it loses whatever it was doing'],
  [/^blocked on a question\/permission prompt$/i, () => 'waiting on a question nobody answered'],
  [/^last block is USAGE-LIMIT$/i, () => 'stopped at a usage limit'],
  [/^last block is AUTH-FAIL$/i, () => 'stopped at a sign-in failure'],
  [/^a human is attached$/i, () => 'someone has it open right now'],
  [/^working \(cpu /i, () => 'busy right now'],
  [/^monitor\/watchdog of live lane (\S+)/i, m => `helper of the running session ${m[1]}`],
]

/** One part of a row's evidence in plain words; an unknown part comes back as it is. */
export const evidencePhrase = (part: string) => apply(EVIDENCE, part) ?? part

const KEEP_CAUSE = /^(open PR #|touched \d+d ago|checked out in |worktree still exists|tmux lane still running)/i
const RESTATES_COMMITS = /commits (ahead of trunk|not on )/i

type Gate = { allowed: boolean; blockers: string[]; hints: string[] }
const gateOf = (row: ScanRow) => (row.facts?.gate as Gate | undefined) ?? null

/** The evidence split into its parts; a plan's comes from its stored gate, since a free-text status may hold `; `. */
export function evidenceParts(row: ScanRow): string[] {
  const gate = gateOf(row)
  if (row.category === 'plans' && gate) {
    if (!gate.allowed) return gate.blockers
    if (shownVerdict(row) === 'flag') return ['no worktree, live lane or open PR remains', ...gate.hints]
  }
  return row.evidence.split('; ').map(p => p.trim().replace(/\.$/, '')).filter(Boolean)
}

const PROOF: Rule[] = [
  [/is an ancestor of (\S+)/, m => `All commits are already on ${trunk(m[1]!)}`],
  [/PR #(\d+) was merged into (\S+) at exactly this tip/, m => `Pull request #${m[1]} merged exactly this work into ${m[2]}`],
  [/patch-identical to one on (\S+)/, m => `Every change is already in ${trunk(m[1]!)}, under different commit ids. The commits are also saved in the repo, so they can be brought back.`],
  [/no uncommitted changes/, () => 'No unsaved edits'],
  [/^(\d+) changed tracked file\(s\), each identical .* to (.+)$/, m => `${m[1]} edited files, each identical to the copy on ${m[2]!.replace(/origin\//g, '')}`],
  [/no untracked files/, () => 'No new files that exist only here'],
  [/^(\d+) untracked file\(s\), each identical to the file in (.+)$/, m => `${m[1]} new files, each identical to the copy on ${m[2]!.replace(/origin\//g, '')}`],
  [/^0 ignored data file\(s\)/, () => 'Everything else in it can be rebuilt (node_modules, .next, caches)'],
  [/^(\d+) ignored data file\(s\)/, m => `${m[1]} local files (like .env) have identical copies in a folder that stays; the rest can be rebuilt`],
  [/no process, tmux pane or session works inside it/, m => ['Nothing is running in it or using it', ...m.input!.split('; ').slice(3)].join('; ')],
  [/no merge, rebase/, () => 'No half-finished merge or rebase'],
]

const proofShort = (line: string, isWorktree: boolean) => apply([
  [/is an ancestor of (\S+)/, m => `${isWorktree ? 'all work is on' : 'already merged into'} ${trunk(m[1]!)}`],
  [/PR #(\d+) was merged into \S+ at exactly this tip/, m => `merged by pull request #${m[1]}`],
  [/patch-identical to one on (\S+)/, m => `all changes are already in ${trunk(m[1]!)}`],
], line)

/** A proof line (`A: tip … is an ancestor of origin/staging`) as a sentence; an unknown one comes back as it is. */
export const proofSentence = (line: string) => apply(PROOF, line.replace(/^[A-Z]: /, '')) ?? line

const UNPROVEN: Rule[] = [
  [/main checkout/, () => "This is the repo's main folder"],
  [/locked with git worktree lock(.*)$/, m => `It is locked against removal${m[1]}`],
  [/in use: (.+) has its working folder inside/, m => `In use: ${m[1]} is working inside it`],
  [/could not check if in use: (.*)$/, m => `Could not check whether it is in use: ${m[1]}`],
  [/not a worktree of a configured repo|not in a configured repo/, () => 'Its repo is not listed in Settings, so nothing could be checked'],
  [/an operation is in progress \((.+)\)/, m => `A ${m[1]} is half-finished`],
  [/git cannot read/, () => 'Git cannot read this folder'],
  [/bulk local data: (\d+) ignored files/, m => `${count(Number(m[1]))} local data files exist only here: too many to back up`],
  [/PR list hit its/, () => 'Too many pull requests to check them all'],
  [/merged PRs could not be checked ?\(?(.*?)\)?$/, m => `Could not check pull requests: ${m[1]}`],
  [/tip (\S+) is not on (\S+)/, m => `Its latest commit is not on ${trunk(m[2]!)}`],
  [/branch not found/, () => 'The branch no longer exists. Refresh.'],
  [/staged changes/, () => 'It has staged changes'],
]

const FILE_REASON: Rule[] = [
  [/unique data file/, () => 'the only copy'],
  [/untracked file not in/, () => 'new, never saved to git'],
  [/not the same as (.+)$/, m => `edited, the edits are not on ${m[1]!.replace(/origin\//g, '')}`],
  [/unmerged \(conflict\)/, () => 'unresolved merge conflict'],
  [/bit set/, () => 'git is told to ignore edits to it'],
  [/submodule|nested git repository/, () => 'a separate repo inside this one'],
  [/could not be read/, () => 'could not be read'],
]

const isFile = (u: Unproven) => !!u.path && !u.path.startsWith('/')
const isBlocker = (u: Unproven) => u.check === 'E' || u.check === 'F' || !!u.hard

/** An unproven entry in plain words: the same sentence on a row and on the confirm screen. */
export function describeUnproven(u: Unproven): string {
  if (u.sha) return `${u.sha.slice(0, 8)} ${u.subject ?? ''}`.trim() + `: ${u.reason.replace(/origin\//g, '')}`
  if (isFile(u)) return `${u.path}: ${apply(FILE_REASON, u.reason) ?? u.reason}`
  if (u.check === 'fetch') return `Could not reach the remote to check: ${u.reason}`
  if (/symlink into this one/.test(u.reason)) return `Another worktree links into this folder: ${u.path ?? ''}`.trim()
  return apply(UNPROVEN, u.reason) ?? u.reason
}

function capped(items: string[], total: number): string[] {
  const shown = items.slice(0, SUB_CAP)
  return total > shown.length ? [...shown, `+${count(total - shown.length)} more`] : shown
}

/** What a flagged proof leaves unproven, counted exactly where the stored list (capped, commits first) is not whole. */
function tally(proof: Proof) {
  const commits = proof.unproven.filter(u => u.sha)
  const files = proof.unproven.filter(isFile)
  const others = proof.unproven.filter(u => !u.sha && !isFile(u))
  const fileTotal = proof.file_count ?? files.length
  const commitTotal = proof.commit_count ?? (proof.unproven.length < proof.unproven_count ? proof.unproven_count - fileTotal : commits.length)
  const onRef = commits[0]?.reason.match(/commit not on (\S+)/)?.[1]
  return { commits, files, others, fileTotal, commitTotal, trunk: onRef ? trunk(onRef) : 'staging or main' }
}

function lostLines(proof: Proof): CheckLine[] {
  const t = tally(proof)
  const lines: CheckLine[] = []
  if (t.commitTotal > 0) {
    lines.push({ glyph: '✗', text: `${plural(t.commitTotal, 'commit is', 'commits are')} not on ${t.trunk}`,
      sub: capped(t.commits.map(u => clip(u.subject || u.sha!.slice(0, 8))), t.commitTotal) })
  }
  if (t.fileTotal > 0) {
    lines.push({ glyph: '✗', text: `${plural(t.fileTotal, 'file here is', 'files here are')} not saved anywhere else`,
      sub: t.files.length ? capped(t.files.map(u => clip(describeUnproven(u))), t.fileTotal) : ['The list is too long to show here.'] })
  }
  const hidden = Math.max(0, proof.unproven_count - t.commitTotal - t.fileTotal - t.others.length)
  for (const u of t.others.slice(0, OTHER_CAP)) {
    lines.push({ glyph: '✗', text: describeUnproven(u) + (isBlocker(u) ? ' (cannot be deleted from here)' : '') })
  }
  const rest = Math.max(0, t.others.length - OTHER_CAP) + hidden
  if (rest > 0) lines.push({ glyph: '✗', text: `+${count(rest)} more` })
  return lines
}

function planLines(gate: Gate, verdict: Verdict): CheckLine[] {
  const worktrees = gate.blockers.filter(b => b.startsWith('worktree still exists: '))
  const lanes = gate.blockers.filter(b => b.startsWith('tmux lane still running: '))
  const prs = gate.blockers.filter(b => /^open PR #|^open pull requests could not be checked/.test(b))
  const other = gate.blockers.filter(b => !worktrees.includes(b) && !lanes.includes(b) && !prs.includes(b))
  const lines: CheckLine[] = [
    ...worktrees.map(b => ({ glyph: '✗' as const, text: `Its worktree still exists: ${tilde(b.slice('worktree still exists: '.length))}` })),
    ...lanes.map(b => ({ glyph: '✗' as const, text: `Its tmux session ${b.slice('tmux lane still running: '.length)} is still running` })),
    ...prs.map(b => ({ glyph: '✗' as const, text: b.startsWith('open PR #') ? upper(b.replace(/^open PR /, 'open pull request ')) : 'Could not check for open pull requests' })),
    ...other.map(b => ({ glyph: '✗' as const, text: b })),
  ]
  if (!worktrees.length) lines.push({ glyph: '✓', text: 'No worktree of this plan is left' })
  if (!lanes.length) lines.push({ glyph: '✓', text: 'None of its tmux sessions is running' })
  if (!prs.length) lines.push({ glyph: '✓', text: 'No open pull request' })
  for (const hint of gate.hints) {
    const status = hint.match(/^status: (.+)$/)?.[1]
    const text = hint.match(/^status \(free text\): (.*)$/)?.[1]
    if (status && verdict === 'prune') lines.push({ glyph: '✓', text: `Marked ${status}` })
    else if (status ?? text) lines.push({ glyph: '!', text: `Not marked finished. Status note: "${clip(status ?? text!)}"` })
    else if (hint === 'no status recorded') lines.push({ glyph: '!', text: 'No status recorded' })
    else lines.push({ glyph: '!', text: hint })
  }
  return lines
}

const VERDICT_GLYPH: Record<Verdict, CheckLine['glyph']> = { prune: '✓', orphan: '✓', flag: '!', keep: '•' }

/** The expanded body's checklist, `✗` lines (would be lost) before `✓` lines (proven). Never drops an entry:
 * an unknown string is printed as it is and a capped group ends in `+n more`. */
export function checklist(row: ScanRow): CheckLine[] {
  const verdict = shownVerdict(row)
  const proof = proofOf(row)
  const gate = gateOf(row)
  if (row.category === 'plans' && gate) return planLines(gate, verdict)
  if (proof && verdict !== 'keep') {
    const fine = proof.proofs.map(p => ({ glyph: '✓' as const, text: proofSentence(p) }))
    return verdict === 'prune' ? fine : [...lostLines(proof), ...fine]
  }
  return evidenceParts(row).map(p => ({ glyph: VERDICT_GLYPH[verdict], text: upper(evidencePhrase(p)) })).map(l => (l.glyph !== '!' ? l : /^Nothing is using it/.test(l.text) ? { ...l, glyph: '✓' as const } : /\banswered\b/i.test(l.text) ? { ...l, glyph: '•' as const } : l))
}

/** `Good to know` lines of a flagged row with a proof: its evidence, less what restates the commit count. */
export function goodToKnow(row: ScanRow): string[] {
  if (!proofOf(row) || shownVerdict(row) !== 'flag') return []
  return evidenceParts(row).filter(p => !RESTATES_COMMITS.test(p)).map(p => upper(evidencePhrase(p)))
}

/** A flagged row's unproven list holds something no confirm overrides (in use, half-finished, too much data). */
export const hasBlocker = (row: ScanRow) => (proofOf(row)?.unproven ?? []).some(isBlocker)

const joined = (phrases: string[], sep = ', ') => phrases.slice(0, 2).join(sep) + moreReasons(phrases.length - 2)

/** Line 2 of a row: the one reason for its verdict, in plain words. */
export function reasonPhrase(row: ScanRow): string {
  const verdict = shownVerdict(row)
  const proof = proofOf(row)
  if (proof && verdict === 'prune') {
    const a = proof.proofs.find(p => p.startsWith('A: '))
    const short = a ? proofShort(a, row.category === 'worktrees') : null
    if (short) return row.category === 'worktrees' ? `${short}, nothing unsaved` : short
  }
  if (proof && verdict === 'flag') {
    const t = tally(proof)
    const blocker = proof.unproven.find(isBlocker)
    const parts = [
      ...(blocker ? [lower(describeUnproven(blocker))] : []),
      ...(t.commitTotal > 0 ? [`${plural(t.commitTotal, 'commit', 'commits')} not on ${t.trunk}`] : []),
      ...(t.fileTotal > 0 ? [`${plural(t.fileTotal, 'unsaved file', 'unsaved files')}`] : []),
      ...(row.category === 'local_branches' && /local-only, never pushed/.test(row.evidence) ? ['never pushed'] : []),
    ]
    if (!parts.length && t.others[0]) parts.push(lower(describeUnproven(t.others[0])))
    if (parts.length) return joined(parts)
  }
  const parts = evidenceParts(row)
  const phrases = parts.map(evidencePhrase)
  if (verdict === 'keep') {
    const causes = phrases.filter((_, i) => KEEP_CAUSE.test(parts[i]!))
    if (causes.length) return causes[0] + moreReasons(causes.length - 1)
  }
  const unfinished = row.category === 'plans' && phrases[0] === 'nothing is using it' && /^(it is not marked finished|no status recorded)$/.test(phrases[1] ?? '')
  return joined(phrases, unfinished ? ', but ' : ', ')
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
    unprovenCount: flagged ? proofOf(row)?.unproven_count : undefined, fileCount: flagged ? proofOf(row)?.file_count : undefined,
    ...(flagged ? { lines: checklist(row).filter(l => l.glyph === '✗' || l.glyph === '!') } : {}) }
}

/** Unproven things no confirm can override (in use, half-finished, too much data to back up). */
export const blockers = (unproven: Unproven[]) => unproven.filter(isBlocker)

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

// --- what an action does: the same words on a row, the batch button and the confirm screen ------------------

export const VERB: Record<Category, string> = { worktrees: 'Delete', local_branches: 'Delete', remote_branches: 'Delete', plans: 'Delete', tmux: 'End' }
const VERB_ING: Record<Category, string> = { worktrees: 'Deleting', local_branches: 'Deleting', remote_branches: 'Deleting', plans: 'Deleting', tmux: 'Ending' }
const NOUN: Record<Category, [string, string]> = {
  worktrees: ['worktree', 'worktrees'], local_branches: ['branch name', 'branch names'], remote_branches: ['remote branch', 'remote branches'],
  plans: ['plan', 'plans'], tmux: ['tmux session', 'tmux sessions'],
}

const REMOVES: Record<Category, string> = {
  worktrees: 'Deleting removes this folder, and its local branch name if it has one.',
  local_branches: 'Deleting removes the local branch name only.',
  remote_branches: 'This pane never deletes remote branches.',
  plans: 'Trashes the whole plan except its top-level .md notes.',
  tmux: 'Ends the session and everything running in it; its helper sessions end first.',
}
const RECHECKS: Record<Category, string> = {
  worktrees: 'It is checked again right before it goes; if anything changed it is left alone.',
  local_branches: 'It is refused if the branch moved since this scan.',
  remote_branches: '',
  plans: 'It is checked again first.',
  tmux: 'It is checked again first and skipped if someone is attached or it turns out to be busy.',
}

/** The sentence under a row and under the confirm title: what pressing its action does. */
export function whatItDoes(category: Category, verdict: Verdict, isBlocked = false): string {
  if (verdict === 'keep') return 'Kept items cannot be deleted from here.'
  if (verdict === 'flag' && (category === 'worktrees' || category === 'local_branches')) {
    return isBlocked ? 'This cannot be deleted from here.'
      : `To delete it anyway, press Review. You see everything that would be lost and type the name. A backup is saved first and kept ${BACKUP_DAYS} days.`
  }
  return `${REMOVES[category]} ${RECHECKS[category]}`.trim()
}

/** The confirm button's words: a verb and what it acts on ("Delete 887 branch names", "End acme-dev-3000"). */
export function actionLabel(pending: Pending): string {
  const [first] = pending.items
  if (!first) return 'Delete'
  if (first.sub) return 'Delete folder'
  const n = pending.items.length
  if (n === 1 && first.category === 'tmux') return `End ${first.name}`
  if (n === 1 && first.category === 'plans') return 'Delete plan'
  return `${VERB[first.category]} ${plural(n, ...NOUN[first.category])}`
}

function confirmTitle(pending: Pending): string {
  const [first] = pending.items
  if (!first) return ''
  const sized = (first.category === 'worktrees' || first.category === 'plans') && pending.sizeKb > 0 ? ` (${size(pending.sizeKb)})` : ''
  if (first.sub) return `Delete folder ${first.sub} of plan ${first.name}${sized}?`
  if (pending.items.length === 1) return `${VERB[first.category]} ${NOUN[first.category][0]} ${first.name}${sized}?`
  return `${actionLabel(pending)}${sized}?`
}

const TRASH_NOTE = 'Plan folders go to the macOS Trash; that frees no space until the Trash is emptied. Top-level plan markdown is kept.'
const TMUX_WARNING = 'Ending it stops everything running in it. Nothing is saved first. This cannot be undone.'
const PUT_BACK = 'It goes to the macOS Trash; you can put it back from there.'

// A Check all batch can hold hundreds of items; listing every name would pass the engine's tree size cap.
const LISTED_ITEMS = 20

type ConfirmActions = { confirm: (typed?: string) => Promise<unknown>; cancel: () => Promise<unknown> }

export function drawConfirm(ui: any, pending: Pending, isDeleting: boolean, note: string | null, act: ConfirmActions) {
  const { Box, Text, Button, Input } = ui
  const [first] = pending.items
  const category = first?.category ?? 'worktrees'
  const blocked = blockers(pending.unproven)
  const lost = pending.lines ?? pending.unproven.map(u => ({ glyph: '✗' as const, text: describeUnproven(u), sub: undefined }))
  const isManyRepos = new Set(pending.items.map(i => i.repo)).size > 1
  const listed = pending.items.length > 1 ? pending.items.slice(0, LISTED_ITEMS) : []
  return (
    <Box flexDirection="column" gap={1}>
      <Text bold>{confirmTitle(pending)}</Text>
      {category === 'plans' ? <Text dimColor size="footnote" wrap="wrap">{TRASH_NOTE}</Text> : <Text dimColor size="footnote" wrap="wrap">{whatItDoes(category, 'prune')}</Text>}
      {category === 'tmux' && <Text color="error" bold wrap="wrap">{TMUX_WARNING}</Text>}
      {listed.length > 0 && (
        <Box flexDirection="column">
          {listed.map(i => <Text key={`pending-${i.id}${i.sub ?? ''}`}>· {i.name}{i.sub ? ` / ${i.sub}` : ''}{isManyRepos && i.repo ? ` (${i.repo.split('/').pop()})` : ''}</Text>)}
          {pending.items.length > LISTED_ITEMS && <Text>+{count(pending.items.length - LISTED_ITEMS)} more</Text>}
        </Box>
      )}
      {pending.flagged && blocked.length > 0 && (
        <Box flexDirection="column">
          <Text color="error" wrap="wrap">This cannot be deleted from here:</Text>
          {blocked.map((u, n) => <Text key={`blocked-${n}`} wrap="wrap">  ✗ {describeUnproven(u)}</Text>)}
        </Box>
      )}
      {pending.flagged && blocked.length === 0 && (
        <Box flexDirection="column" gap={1}>
          <Box flexDirection="column">
            <Text color="warning" wrap="wrap">Not proven safe. What would be lost:</Text>
            {lost.map((l, n) => (
              <Box key={`lost-${n}`} flexDirection="column">
                <Text wrap="wrap">  {l.glyph} {l.text}</Text>
                {(l.sub ?? []).map(s => <Text dimColor wrap="wrap">      · {s}</Text>)}
              </Box>
            ))}
          </Box>
          {category === 'plans' && <Text wrap="wrap">{PUT_BACK}</Text>}
          {(category === 'worktrees' || category === 'local_branches') && <Text dimColor size="footnote" wrap="wrap">{backupLine(pending)}</Text>}
          {!isDeleting && (
            <Box flexDirection="column">
              <Text wrap="wrap">Type <Text bold>{first?.name}</Text> to {VERB[category].toLowerCase()} it:</Text>
              <Box width="100%">
                <Input key="confirm-name" label="Name" placeholder={first?.name} submitLabel={VERB[category]}
                  onSubmit={(text: string) => act.confirm(text.trim())} />
              </Box>
            </Box>
          )}
        </Box>
      )}
      {note && <Text color="error" wrap="wrap">{note}</Text>}
      {isDeleting
        ? <Text wrap="wrap">{`${VERB_ING[category]} ${count(pending.items.length)}… each is checked again first. This cannot be stopped now.`}</Text>
        : (
          <Box flexDirection="row" gap={1}>
            {!pending.flagged && <Button key="confirm-delete" variant="primary" label={actionLabel(pending)} onPress={() => act.confirm()} />}
            <Button key="cancel-delete" label="Cancel" onPress={act.cancel} />
          </Box>
        )}
    </Box>
  )
}
