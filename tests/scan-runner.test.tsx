import { expect, test } from 'claude-code/testing'

import { STALL_MS, rowsFromDoc, scanState } from '../hooks/scan-runner'

const NOW = 1_800_000_000_000
const progress = (n: number, deadlineIn = 3600) => ({ n, m: 10, updated_at: NOW / 1000, started_at: NOW / 1000 - 60, deadline_at: NOW / 1000 + deadlineIn, pid: 1 })

test('a done marker with exit 0 is done; non-zero is failed with its tail', async () => {
  expect(scanState({ done: { exit: 0, tail: '', finished_at: 5 }, progress: progress(10), logSize: 1 }, null, NOW).state).toEqual({ kind: 'done', finishedAt: 5000 })
  expect(scanState({ done: { exit: 1, tail: 'Traceback\nKeyError: x', finished_at: 5 }, progress: null, logSize: null }, null, NOW).state)
    .toEqual({ kind: 'failed', tail: 'Traceback\nKeyError: x' })
})

test('no marker and the counter or the log moved: scanning n/m', async () => {
  const first = scanState({ done: null, progress: progress(3), logSize: 100 }, null, NOW)
  expect(first.state).toEqual({ kind: 'scanning', n: 3, m: 10 })
  const counter = scanState({ done: null, progress: progress(4), logSize: 100 }, first.seen, NOW + STALL_MS + 1)
  expect(counter.state).toEqual({ kind: 'scanning', n: 4, m: 10 })
  const log = scanState({ done: null, progress: progress(4), logSize: 200 }, counter.seen, NOW + 2 * STALL_MS + 2)
  expect(log.state.kind).toBe('scanning')
})

test('no marker and nothing moved for the stall window: stalled, never scanning', async () => {
  const first = scanState({ done: null, progress: progress(3), logSize: 100 }, null, NOW)
  const quiet = scanState({ done: null, progress: progress(3), logSize: 100 }, first.seen, NOW + STALL_MS - 1)
  expect(quiet.state.kind).toBe('scanning')
  const stalled = scanState({ done: null, progress: progress(3), logSize: 100 }, quiet.seen, NOW + STALL_MS + 1)
  expect(stalled.state.kind).toBe('stalled')
})

test('no marker past the deadline: stalled even if it looks alive', async () => {
  const state = scanState({ done: null, progress: progress(9, -1), logSize: 5 }, null, NOW).state
  expect(state).toEqual({ kind: 'stalled', reason: 'past its deadline with no done marker' })
})

test('never scanned: idle', async () => {
  expect(scanState({ done: null, progress: null, logSize: null }, null, NOW).state).toEqual({ kind: 'idle' })
})

test('scan output rows keep only the facts the pane draws, and surface repo errors', async () => {
  const gate = { allowed: true, blockers: [], hints: ['no status recorded'] }
  const doc = rowsFromDoc(JSON.stringify({ generated_at: 7, repos: [{ repo: '/r', gh_error: 'gh unavailable: x' }],
    items: [{ id: 'a', category: 'worktrees', repo: '/r', name: 'a', path: '/a', branch: 'b', head: 'h', size_kb: 1, mtime: 1, verdict: 'prune', evidence: 'e',
      facts: { big: 1, proof: { verdict: 'prune' }, largest: [], gate, cmd: 'claude', cwd: '~/code/x', pid: 9 } }] }))
  expect(doc.rows[0]!.facts).toEqual({ proof: { verdict: 'prune' }, largest: [], gate, cmd: 'claude', cwd: '~/code/x' })
  expect(doc.generatedAt).toBe(7)
  expect(doc.note).toBe('gh unavailable: x')
  expect(rowsFromDoc('{oops').note).toBe('scan output unreadable')
})
