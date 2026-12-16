"""Validation of module grouping and conflict detection on a locally built Module Federation app.

Serves validation/mf-app/dist/{host,remote1,remote2} on ports 8770-8772, runs the collector
(discovery + R runs) and compares the conflicting locations of every pair of own modules with
validation/mf_ground_truth.json. Build the app first: (cd validation/mf-app && npm ci && npm run build).

Usage: python -m validation.mf_eval [--runs 3] [--chrome PATH]
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

from collector.collect import Settings, discover_names, run_page
from collector.footprints import MfGrouping, footprints, site_conflicts, RESOURCES

HERE = Path(__file__).resolve().parent
DIST = HERE / 'mf-app' / 'dist'


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        super().end_headers()


def serve(directory: Path, port: int):
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', port), functools.partial(Quiet, directory=str(directory)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--runs', type=int, default=3)
    ap.add_argument('--chrome')
    ap.add_argument('--out', type=Path, default=HERE / 'results')
    ap.add_argument('--variant', choices=['mf1', 'mf2'], default='mf1',
                    help='mf1: webpack ModuleFederationPlugin, remoteEntry.js; '
                         'mf2: @module-federation/enhanced, remotes via mf-manifest.json')
    args = ap.parse_args()
    truth = json.loads((HERE / 'mf_ground_truth.json').read_text(encoding='utf-8'))
    dist, port0 = (DIST, 8770) if args.variant == 'mf1' else (HERE / 'mf-app' / 'dist-mf2', 8780)
    if args.variant == 'mf2':
        truth['modules'] = {k.replace(':877', ':878'): v for k, v in truth['modules'].items()}
    servers = [serve(dist / n, port0 + i) for i, n in enumerate(('host', 'remote1', 'remote2'))]
    s = Settings(idle_timeout_ms=3000, settle_ms=1500)
    url = f'http://127.0.0.1:{port0}/'
    report = {'runs': [], 'grouping_errors': []}
    tp = fp = fn = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(**({'executable_path': args.chrome} if args.chrome else {}))
        names, _ = discover_names(browser, url, s)
        for k in range(1, args.runs + 1):
            res = run_page(browser, url, names, s)
            assert res.ok, res.error
            run = {'run': k, 'url': url, 'final_url': res.final_url, 'data': res.data, 'ok': True}
            g = MfGrouping([run])
            # grouping check: every script URL must map to the module of its origin
            for e in res.data['events']:
                if not e['s'].startswith('http'):
                    continue
                origin = '/'.join(e['s'].split('/')[:3]) + '/'
                want = truth['modules'].get(origin)
                got = g.module(e['s'])[0]
                if want and got != want:
                    report['grouping_errors'].append({'script': e['s'], 'expected': want, 'got': got})
            fp_, cat, unknown = footprints([run], g.module)
            own = g.own_modules()
            conf = site_conflicts(fp_, own)
            got_set, want_set = set(), set()
            for (a, b), per in conf.items():
                for r, d in per.items():
                    for t in ('WW', 'RW'):
                        got_set |= {(f'{a}|{b}', r, t, x) for x in d[t]}
            for pair, per in truth['pairs'].items():
                for r, d in per.items():
                    for t in ('WW', 'RW'):
                        want_set |= {(pair, r, t, x) for x in d[t]}
            tp += len(got_set & want_set); fp += len(got_set - want_set); fn += len(want_set - got_set)
            report['runs'].append({'run': k, 'modules': sorted(own), 'containers': res.data['mf']['containers'],
                                   'unknown_events': dict(unknown),
                                   'false_positives': sorted(map(list, got_set - want_set)),
                                   'false_negatives': sorted(map(list, want_set - got_set))})
        browser.close()
    for srv in servers:
        srv.shutdown()
    report['summary'] = {'tp': tp, 'fp': fp, 'fn': fn,
                         'precision': round(tp / (tp + fp), 4) if tp + fp else None,
                         'recall': round(tp / (tp + fn), 4) if tp + fn else None,
                         'grouping_errors': len(report['grouping_errors'])}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f'mf_app_report_{args.variant}.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('summary',)}, indent=2))
    for r in report['runs']:
        print(r['run'], r['modules'], r['containers'], r['unknown_events'], r['false_positives'], r['false_negatives'])


if __name__ == '__main__':
    main()
