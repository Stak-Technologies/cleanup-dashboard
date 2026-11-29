"""Read-only audit of every tmux session -> keep / prune / orphan / flag (lifted from
tmux-prune-audit audit_tmux.py). Never kills anything.

Liveness is judged on OUTPUT signals (CPU delta over a sample window, lane-log age), never on pid
existence alone. Lane-launcher paths and the infra session map are parameters: the skill passes its own.
"""
import argparse, json, os, re, subprocess, time

KILL_ORDER = "watchdog -> monitor -> lane"


def sh(*a, stdin=None):
    return subprocess.run(a, capture_output=True, text=True, input=stdin).stdout

def cputime(pid):
    t = sh('ps', '-o', 'time=', '-p', str(pid)).strip()
    if not t: return None
    sec = float(t.split(':')[-1]); rest = t.split(':')[:-1]
    mult = [60, 3600, 86400]
    tot = sec
    for i, v in enumerate(reversed(rest)):
        v = v.split('-')
        tot += float(v[-1]) * mult[i] + (float(v[0]) * 86400 if len(v) > 1 else 0)
    return tot

def tree(pid):
    out = [pid]
    for k in sh('pgrep', '-P', str(pid)).split():
        out += tree(int(k))
    return out

def rss_mb(pids):
    tot = 0
    for p in pids:
        r = sh('ps', '-o', 'rss=', '-p', str(p)).strip()
        tot += int(r) if r.isdigit() else 0
    return tot // 1024

def age_min(path):
    try: return int((time.time() - os.stat(path).st_mtime) / 60)
    except OSError: return None

def collect(sample, idle_min, infra, state_dir=None, lane_sh=None, ckpt_dir=None, home=None):
    """Rows sorted orphan, prune, flag, keep. `pids`, `cpu0` and `created_ts` are internal fields."""
    home = home or os.path.expanduser('~')
    rows = []
    for line in sh('tmux', 'list-sessions', '-F', '#{session_name}|#{session_created}|#{session_attached}').splitlines():
        name, created, att = line.split('|')
        pane = sh('tmux', 'list-panes', '-t', name + ':', '-F', '#{pane_pid}|#{pane_current_command}|#{pane_current_path}').splitlines()[0].split('|')
        pid, cmd, cwd = int(pane[0]), pane[1], pane[2]
        pids = tree(pid)
        st = {}
        try: st = json.load(open(f'{state_dir}/{name}.json'))
        except Exception: pass
        text = sh('tmux', 'capture-pane', '-p', '-S', '-300', '-t', name + ':')
        paused = re.findall(r'PAUSED\s+' + re.escape(name) + r'\s+([0-9a-f]{7,})', text)
        klass = sh(lane_sh, 'classify-last-block', stdin=text).strip() if lane_sh and os.access(lane_sh, os.X_OK) else ''
        blocked = bool(re.search(r'Do you want to proceed|Enter to select', text.splitlines()[-40:] and '\n'.join(text.splitlines()[-40:]) or ''))
        rows.append(dict(name=name, created=time.strftime('%m-%d %H:%M', time.localtime(int(created))), attached=int(att),
                         cmd=cmd, cwd=cwd.replace(home, '~'), pid=pid, pids=pids, rss_mb=rss_mb(pids),
                         account=st.get('account'), log=st.get('log'), log_age=age_min(st['log']) if st.get('log') else None,
                         ckpt_age=age_min(f'{ckpt_dir}/{name}.md') if ckpt_dir else None, paused=paused[-1] if paused else None, klass=klass, blocked=blocked,
                         cpu0={p: cputime(p) for p in pids}, created_ts=int(created)))
    time.sleep(sample)
    names = {r['name'] for r in rows}
    for r in rows:
        d = 0.0
        for p, c0 in r['cpu0'].items():
            c1 = cputime(p)
            if c0 is not None and c1 is not None: d += max(0.0, c1 - c0)   # only pids alive in both samples
        r['cpu_delta'] = round(d, 2)
        n = r['name']; base = re.sub(r'-(mon|dog)$', '', n)
        busy = r['cpu_delta'] > 1.0 or (r['log_age'] is not None and r['log_age'] < 15)
        if n in infra: v, why = 'keep', infra[n]
        elif n.startswith('usage-watch-'): v, why = 'keep', 'usage watcher; orchestrators read its log'
        elif n != base and base not in names: v, why = 'orphan', f'{n[-3:]} of a lane that no longer exists'
        elif n != base: v, why = 'keep', f'monitor/watchdog of live lane {base} (prune only with its lane)'
        elif r['attached']: v, why = 'keep', 'a human is attached'
        elif r['blocked']: v, why = 'flag', 'blocked on a question/permission prompt'
        elif r['klass'] in ('USAGE-LIMIT', 'AUTH-FAIL'): v, why = 'flag', f'last block is {r["klass"]}'
        elif busy: v, why = 'keep', f'working (cpu +{r["cpu_delta"]}s/{sample}s, log {r["log_age"]}m)'
        elif r['paused'] and r['ckpt_age'] is not None and (r['log_age'] is None or r['log_age'] >= idle_min): v, why = 'prune', f'PAUSED {r["paused"]}, checkpoint {r["ckpt_age"]}m old, idle; resumable via checkpoint/--resume'
        elif r['ckpt_age'] is not None and (r['log_age'] is None or r['log_age'] >= idle_min): v, why = 'flag', f'idle {r["log_age"]}m with a checkpoint but no PAUSED marker'
        else: v, why = 'flag', 'idle, no checkpoint/PAUSED evidence: confirm with its owner'
        r['verdict'], r['why'] = v, why
        m = re.search(r'/(?:code|app/code|website)/([^/]+)', r['cwd']); r['owner'] = (m.group(1) if m else r['cwd'].split('/')[-1])
    order = {'orphan': 0, 'prune': 1, 'flag': 2, 'keep': 3}
    rows.sort(key=lambda r: (order[r['verdict']], r['name']))
    return rows

def kill_order(row, names):
    """Sessions to kill for a prunable row, watchdog -> monitor -> lane."""
    n = row['name']
    return [s for s in ([f'{n}-dog', f'{n}-mon'] if f'{n}-dog' in names or f'{n}-mon' in names else []) + [n] if s in names]

def report(rows, sample, as_json):
    if as_json:
        print(json.dumps([{k: v for k, v in r.items() if k not in ('pids', 'cpu0', 'created_ts')} for r in rows], indent=1)); return
    names = {r['name'] for r in rows}
    print(f'{"session":22} {"verdict":7} {"mem":>6} {"cpu/Δ":>7} {"log":>6} {"ckpt":>6} {"acct":8} {"owner (worktree)":28} why')
    for r in rows:
        print(f'{r["name"]:22} {r["verdict"]:7} {r["rss_mb"]:>5}M {r["cpu_delta"]:>7} {("-" if r["log_age"] is None else str(r["log_age"])+"m"):>6} {("-" if r["ckpt_age"] is None else str(r["ckpt_age"])+"m"):>6} {str(r["account"] or "-"):8} {r["owner"][:28]:28} {r["why"]}')
    cand = [r for r in rows if r['verdict'] in ('orphan', 'prune')]
    freed = sum(r['rss_mb'] for r in cand)
    print(f'\n{len(cand)} prunable ({freed} MB). Prune script (NOT run; watchdog -> monitor -> lane):')
    for r in cand:
        for s in kill_order(r, names):
            print(f'tmux kill-session -t "={s}"')
    print('# afterwards: confirm no claude process remains in each pruned cwd (pgrep -f claude, then check cwd)')

def main(infra, state_dir, lane_sh, ckpt_dir, argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument('--sample', type=int, default=20)
    ap.add_argument('--idle-min', type=int, default=120); ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    report(collect(a.sample, a.idle_min, infra, state_dir, lane_sh, ckpt_dir), a.sample, a.json)

def scan_category(config, out_dir, progress):
    t = config['tmux']
    if not sh('sh', '-c', 'command -v tmux').strip():
        progress.total(0)
        return {'error': 'tmux is not installed', 'items': [], 'stats': {'total': 0, 'reused': 0}}
    progress.total(1)
    rows = collect(t['sample_secs'], t['idle_min'], t['infra'], t['lane_state_dir'], t['lane_sh'], t['checkpoint_dir'])
    progress.step()
    names = {r['name'] for r in rows}
    items = [{'id': r['name'], 'category': 'tmux', 'repo': None, 'name': r['name'], 'path': None, 'branch': None,
              'head': None, 'size_kb': r['rss_mb'] * 1024, 'mtime': r['created_ts'], 'verdict': r['verdict'],
              'evidence': r['why'],
              'facts': {**{k: v for k, v in r.items() if k not in ('pids', 'cpu0', 'created_ts', 'verdict', 'why')},
                        'kill_order': kill_order(r, names) if r['verdict'] in ('orphan', 'prune') else []}}
             for r in rows]
    return {'items': items, 'stats': {'total': len(items), 'reused': 0}, 'sample_secs': t['sample_secs']}
