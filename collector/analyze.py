"""Site-level indicators (formulas 1.4-1.6) from raw collector output.

Writes to <data>/derived/:
    sites.csv      one row per site: status, modules (incl. names of all remotes), indicators Y_s^{r,k},
                   Y_s^WW, Y_s, c_s, reliability, C conflicts at (selector, property) granularity
    modules.csv    one row per module: category and footprint sizes |R_r|, |W_r|
    conflicts.csv  one row per conflicting location of a pair of own modules
    summary.json   share of eligible sites, p_WW and per-resource shares with Wilson 95% intervals,
                   most frequent conflicting locations

Usage: python -m collector.analyze --data data/pilot [--sample data/pilot_sample.csv]
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from collector.footprints import (RESOURCES, DomainGrouping, MfGrouping, footprints, jaccard,
                                  site_conflicts, site_runs)


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float, float]:
    if n == 0:
        return (None, None, None)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def indicators(fp, own, prefix=''):
    conf = site_conflicts(fp, own)
    row = {}
    locs_any = set()
    for r in RESOURCES:
        for t in ('WW', 'RW'):
            hit = any(per[r][t] for per in conf.values())
            row[f'{prefix}Y_{r}_{t}'] = int(hit)
    row[f'{prefix}Y_WW'] = max(row[f'{prefix}Y_{r}_WW'] for r in RESOURCES)
    row[f'{prefix}Y_any'] = max(row[f'{prefix}Y_{r}_{t}'] for r in RESOURCES for t in ('WW', 'RW'))
    for per in conf.values():
        for r in RESOURCES:
            for t in ('WW', 'RW'):
                locs_any |= {(r, x) for x in per[r][t]}
    row[f'{prefix}c_s'] = len(locs_any)
    return row, conf


def reliability(runs, module_of):
    """Mean pairwise Jaccard similarity of module footprints between runs (own modules only)."""
    per_run = [footprints([r], module_of)[0] for r in runs]
    vals = []
    for a, b in itertools.combinations(per_run, 2):
        mods = {m for m in set(a) | set(b) if not m.startswith('tp:')}
        for m in mods:
            for r in RESOURCES:
                for acc in ('R', 'W'):
                    sa, sb = a[m][r][acc] if m in a else set(), b[m][r][acc] if m in b else set()
                    if sa or sb:
                        vals.append(jaccard(sa, sb))
    return round(sum(vals) / len(vals), 4) if vals else ''


def script_ratio(raw: Path, sid: str, runs: list[dict]):
    """Scripts loaded in measured runs relative to the uninstrumented-for-G discovery run. A ratio far
    below 1 means the accessor traps changed page behaviour (e.g. an `in window` check), so the site
    should be flagged."""
    disc = [r for r in site_runs(raw, sid, include_discovery=True) if r['run'] == 0]
    count = lambda r: sum(1 for x in r['data'].get('resources', []) if x.get('type') == 'script')
    if not disc or not count(disc[0]):
        return ''
    return round(sum(count(r) for r in runs) / len(runs) / count(disc[0]), 3)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--sample', type=Path)
    args = ap.parse_args()
    raw = args.data / 'raw'
    out = args.data / 'derived'
    out.mkdir(parents=True, exist_ok=True)
    sample = {}
    if args.sample:
        with args.sample.open(encoding='utf-8') as f:
            sample = {r['site_id']: r for r in csv.DictReader(f)}
    with (args.data / 'sites_status.csv').open(encoding='utf-8') as f:
        status = list(csv.DictReader(f))

    site_rows, module_rows, conflict_rows = [], [], []
    top = Counter()
    for st in status:
        sid = st['site_id']
        row = {'site_id': sid, 'url': st['url'], 'stratum': sample.get(sid, {}).get('stratum', ''),
               'rank': sample.get(sid, {}).get('rank', ''), 'status': st['status'], 'reason': st['reason'],
               'runs_ok': st['runs_ok']}
        # confirmation is recomputed from the raw records, so that improved MF evidence applies to old runs
        runs = site_runs(raw, sid) if int(st['runs_ok'] or 0) > 0 else []
        if runs:
            g = MfGrouping(runs)
            fp, cat, unknown = footprints(runs, g.module)
            own = g.own_modules()
            n_remote = sum(1 for m in own if m != 'host')
            total = sum(len(r['data']['events']) for r in runs)
            # all remotes found on the page (also those without observable accesses, which are absent
            # from modules.csv): used to recognise sites of the same platform
            remote_names = sorted(m[3:] for m in own if m != 'host')
            row.update(n_containers=g.n_containers, n_own_modules=len(own), n_mf_remote=n_remote,
                       n_observed_remote=sum(1 for m in own if m != 'host' and m in fp),
                       remote_names='|'.join(remote_names),
                       n_third_party=sum(1 for c in cat.values() if c == 'third-party'),
                       unknown_share=round(sum(unknown.values()) / total, 4) if total else '',
                       reliability=reliability(runs, g.module),
                       script_ratio=script_ratio(raw, sid, runs))
            eligible = n_remote >= 1 and len(own) >= 2
            row['eligible'] = int(eligible)
            row['mf_runtime'] = ','.join(sorted({k for r in runs for k, v in
                                                 (r['data']['mf'].get('runtime') or {}).items() if v}))
            if eligible:
                row['status'], row['reason'] = 'collected', ''
            elif g.n_containers == 0:
                row['status'], row['reason'] = 'excluded', 'mf_not_confirmed'
            else:
                row['status'], row['reason'] = 'excluded', 'lt_2_own_modules'
            if eligible:
                ind, conf = indicators(fp, own)
                row.update(ind)
                remotes = [m for m in own if m != 'host']
                mm, _ = indicators(fp, remotes, 'mm_')       # module-module pairs only (no host)
                row['mm_Y_WW'] = mm['mm_Y_WW'] if len(remotes) >= 2 else ''
                gd = DomainGrouping(runs)
                fpd, catd, _ = footprints(runs, gd.module)
                ownd = sorted({'host'} | {m for m, c in catd.items() if c == 'mf-remote'})
                dind, _ = indicators(fpd, ownd, 'dom_')
                row['dom_Y_WW'] = dind['dom_Y_WW'] if len(ownd) >= 2 else ''
                # finer granularity for C: (selector, property) pairs recorded as resource C2 by inject.js
                fpc, _, _ = footprints(runs, g.module, resources=['C', 'C2'])
                cconf = site_conflicts(fpc, own, ['C', 'C2'])
                sel = {x for per in cconf.values() for x in per['C']['WW'] if x.startswith('sel:')}
                has_var = any(x.startswith('var:') for per in cconf.values() for x in per['C']['WW'])
                sel_prop = {x.split('|')[0] for per in cconf.values() for x in per['C2']['WW']}
                row['c_sel_WW'] = len(sel)                    # selectors written by two own modules
                row['c_sel_prop_WW'] = len(sel_prop)          # ... that also share at least one property
                row['Y_Cprop_WW'] = int(bool(sel_prop) or has_var)
                for (a, b), per in conf.items():
                    for r in RESOURCES:
                        for t in ('WW', 'RW'):
                            for x in sorted(per[r][t]):
                                conflict_rows.append({'site_id': sid, 'module_a': a, 'module_b': b,
                                                      'resource': r, 'type': t, 'location': x})
                                top[(r, t, x)] += 0  # placeholder to keep key order stable
                site_locs = {(r, t, x) for per in conf.values() for r in RESOURCES for t in ('WW', 'RW')
                             for x in per[r][t]}
                top.update(site_locs)
            for m, c in cat.items():
                mr = {'site_id': sid, 'module': m, 'category': c}
                for r in RESOURCES:
                    mr[f'R_{r}'] = len(fp[m][r]['R'])
                    mr[f'W_{r}'] = len(fp[m][r]['W'])
                module_rows.append(mr)
        else:
            row['eligible'] = 0
        site_rows.append(row)

    def dump(name, rows):
        if not rows:
            return
        fields = []
        for r in rows:
            for k in r:
                if k not in fields:
                    fields.append(k)
        with (out / name).open('w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    dump('sites.csv', site_rows)
    dump('modules.csv', module_rows)
    dump('conflicts.csv', conflict_rows)

    n = len(site_rows)
    elig = [r for r in site_rows if r.get('eligible') == 1]
    summary = {'sites': n, 'reasons': Counter(r['reason'] or r['status'] for r in site_rows),
               'eligible': {'k': len(elig), 'n': n, 'share_ci': wilson(len(elig), n)}}
    by_stratum = defaultdict(lambda: [0, 0])
    for r in site_rows:
        by_stratum[r['stratum']][1] += 1
        by_stratum[r['stratum']][0] += r.get('eligible', 0)
    summary['eligible_by_stratum'] = {k: {'k': v[0], 'n': v[1], 'share_ci': wilson(*v)} for k, v in by_stratum.items()}
    m = len(elig)
    for key in ['Y_WW', 'Y_any'] + [f'Y_{r}_{t}' for r in RESOURCES for t in ('WW', 'RW')]:
        k = sum(int(r.get(key, 0) or 0) for r in elig)
        summary[key] = {'k': k, 'n': m, 'p_ci': wilson(k, m)}
    for key in ('mm_Y_WW', 'dom_Y_WW'):
        vals = [int(r[key]) for r in elig if r.get(key) != '']
        summary[key] = {'k': sum(vals), 'n': len(vals), 'p_ci': wilson(sum(vals), len(vals))}
    summary['top_conflicting_locations'] = [
        {'resource': r, 'type': t, 'location': x, 'sites': c} for (r, t, x), c in top.most_common(40) if c]
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str),
                                      encoding='utf-8')
    print(json.dumps({k: summary[k] for k in summary if k != 'top_conflicting_locations'},
                     indent=1, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
