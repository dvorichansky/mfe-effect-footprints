"""Precision and recall of the collector on the demo application of article [7] (mfe-interference).

Scenarios 01 (G), 02 (S), 04 (D), 05 (C) x all protection levels x loading orders (ab, ba, race),
R measured runs each, every run in a fresh context after a discovery run. The unit of evaluation is
a conflicting location of the pair (module A, module B): a tuple (resource, type, location).
Ground truth is written by hand from the module sources at the granularity of Table 1.1
(validation/demo_ground_truth.json).

Usage:
    python -m validation.demo_eval --demo /path/to/mfe-interference [--runs 3] [--chrome PATH]
"""
from __future__ import annotations

import argparse
import csv
import functools
import http.server
import json
import threading
from collections import defaultdict
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from collector.collect import Settings, discover_names, run_page
from collector.footprints import footprints, pair_conflicts

HERE = Path(__file__).resolve().parent
PORT = 8766


def act_dom(page: Page, order: str) -> None:
    first, second = ('b', 'a') if order == 'ba' else ('a', 'b')
    page.click(f'#root-{first} [data-open]')
    page.click(f'#root-{second} [data-open]')
    page.wait_for_timeout(100)
    page.click(f'[data-owner="{second}"] [data-close]')
    page.wait_for_timeout(200)


def act_css(page: Page, order: str) -> None:
    page.click('#root-b [data-promo]')
    page.wait_for_timeout(300)


ACTIONS = {'04-dom': act_dom, '05-css': act_css}
LEVELS = {'01-global': 2, '02-storage': 2, '04-dom': 2, '05-css': 3}
RESOURCE = {'01-global': 'G', '02-storage': 'S', '04-dom': 'D', '05-css': 'C'}


def demo_module(url: str) -> tuple[str, str]:
    if not url:
        return '?unknown', 'unknown'
    name = url.split('?')[0].rsplit('/', 1)[-1]
    if name == 'module-a.js':
        return 'A', 'mf-remote'
    if name == 'module-b.js':
        return 'B', 'mf-remote'
    return 'host', 'host'


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve(root: Path) -> http.server.ThreadingHTTPServer:
    handler = functools.partial(QuietHandler, directory=str(root))
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def detected(run: dict, resource: str) -> set[tuple]:
    fp, _, _ = footprints([run], demo_module, resources=[resource])
    ww, rw = pair_conflicts(fp, 'A', 'B', resource)
    return {(resource, 'WW', x) for x in ww} | {(resource, 'RW', x) for x in rw}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--demo', type=Path, required=True)
    ap.add_argument('--runs', type=int, default=3)
    ap.add_argument('--chrome')
    ap.add_argument('--out', type=Path, default=HERE / 'results')
    args = ap.parse_args()
    truth = json.loads((HERE / 'demo_ground_truth.json').read_text(encoding='utf-8'))
    args.out.mkdir(parents=True, exist_ok=True)
    srv = serve(args.demo)
    s = Settings(idle_timeout_ms=2000, settle_ms=1500)
    rows = []
    with sync_playwright() as p:
        kw = {'executable_path': args.chrome} if args.chrome else {}
        browser = p.chromium.launch(**kw)
        for sc, n_levels in LEVELS.items():
            r = RESOURCE[sc]
            for fix in range(n_levels):
                expected = {(r, t, x) for t in ('WW', 'RW') for x in truth[sc][str(fix)][t]}
                for order in ('ab', 'ba', 'race'):
                    q = f'fix={fix}&' + ('race=1' if order == 'race' else f'order={order}')
                    url = f'http://127.0.0.1:{PORT}/scenarios/{sc}/index.html?{q}'
                    act = ACTIONS.get(sc)
                    action = (lambda pg, o=order, a=act: a(pg, 'ab' if o == 'race' else o)) if act else None
                    names, _ = discover_names(browser, url, s, action)
                    for k in range(1, args.runs + 1):
                        res = run_page(browser, url, names, s, action)
                        if not res.ok:
                            rows.append({'scenario': sc, 'fix': fix, 'order': order, 'run': k, 'error': res.error})
                            continue
                        got = detected({'data': res.data}, r)
                        tp, fp_, fn = got & expected, got - expected, expected - got
                        unknown = sum(1 for e in res.data['events'] if e['r'] == r and not e['s'])
                        rows.append({'scenario': sc, 'resource': r, 'fix': fix, 'order': order, 'run': k,
                                     'expected': len(expected), 'tp': len(tp), 'fp': len(fp_), 'fn': len(fn),
                                     'fp_items': ';'.join(sorted(map(str, fp_))),
                                     'fn_items': ';'.join(sorted(map(str, fn))),
                                     'unknown_events': unknown, 'error': ''})
                        print(rows[-1], flush=True)
        browser.close()
    srv.shutdown()

    fields = ['scenario', 'resource', 'fix', 'order', 'run', 'expected', 'tp', 'fp', 'fn',
              'fp_items', 'fn_items', 'unknown_events', 'error']
    with (args.out / 'demo_runs.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    agg = defaultdict(lambda: [0, 0, 0, 0])
    for row in rows:
        if row.get('error'):
            continue
        for key in (row['resource'], 'all'):
            a = agg[key]
            a[0] += row['tp']; a[1] += row['fp']; a[2] += row['fn']; a[3] += 1
    summary = {}
    for key, (tp, fp_, fn, n) in sorted(agg.items()):
        summary[key] = {'runs': n, 'tp': tp, 'fp': fp_, 'fn': fn,
                        'precision': round(tp / (tp + fp_), 4) if tp + fp_ else None,
                        'recall': round(tp / (tp + fn), 4) if tp + fn else None}
    summary['failed_runs'] = sum(1 for r in rows if r.get('error'))
    (args.out / 'demo_summary.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
