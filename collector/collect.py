"""Effect-footprint collector (Playwright).

For every site: one discovery run (names of created globals, not stored as data) and N measured
runs, each in a new browser context with empty storage. Raw page-side records go to
<out>/raw/<site_id>_r<k>.json.gz, one status row per site to <out>/sites_status.csv.

Usage:
    python -m collector.collect --urls data/pilot_sample.csv --out data/pilot [--runs 3]
    python -m collector.collect --url https://example.com --out /tmp/x

The URL file is a CSV with columns site_id,url (other columns are ignored).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import time
import urllib.robotparser
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from collector.footprints import mf_entries
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

HERE = Path(__file__).resolve().parent
INJECT = (HERE / 'inject.js').read_text(encoding='utf-8')
UA_TOKEN = 'mfe-footprint-research (+https://github.com/dvorichansky)'
MAX_CSS_BYTES = 3_000_000


@dataclass
class RunResult:
    ok: bool
    data: Optional[dict] = None
    error: str = ''
    final_url: str = ''
    seconds: float = 0.0


@dataclass
class Settings:
    nav_timeout_ms: int = 45_000
    idle_timeout_ms: int = 10_000
    settle_ms: int = 3_000
    user_agent: Optional[str] = None
    extra: dict = field(default_factory=dict)


def config_script(trap_names: list[str]) -> str:
    return 'window.__MFC_CONFIG = ' + json.dumps({'trapNames': trap_names}) + ';'


def robots_allows(url: str, timeout: float = 10.0) -> tuple[bool, str]:
    """Checks robots.txt for the generic agent and for our token; unreachable robots.txt = allowed."""
    parts = urllib.parse.urlsplit(url)
    robots_url = f'{parts.scheme}://{parts.netloc}/robots.txt'
    rp = urllib.robotparser.RobotFileParser()
    try:
        req = urllib.request.Request(robots_url, headers={'User-Agent': UA_TOKEN})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read(500_000).decode('utf-8', 'replace')
        rp.parse(text.splitlines())
    except Exception as e:  # noqa: BLE001 — absence of robots.txt means no restrictions
        return True, f'robots unavailable: {type(e).__name__}'
    path = parts.path or '/'
    ok = rp.can_fetch('*', path) and rp.can_fetch('mfe-footprint-research', path)
    return ok, '' if ok else 'disallowed by robots.txt'


def new_context(browser: Browser, s: Settings) -> BrowserContext:
    kw = {'viewport': {'width': 1366, 'height': 900}, 'locale': 'en-US'}
    if s.user_agent:
        kw['user_agent'] = s.user_agent
    return browser.new_context(**kw)


def run_page(browser: Browser, url: str, trap_names: list[str], s: Settings,
             action: Optional[Callable[[Page], None]] = None) -> RunResult:
    """Opens url in a fresh context, waits for the page to settle, returns page-side records."""
    t0 = time.monotonic()
    ctx = new_context(browser, s)
    css: dict[str, str] = {}

    def on_response(resp):
        try:
            if resp.request.resource_type == 'stylesheet' and resp.ok:
                body = resp.body()
                if len(body) <= MAX_CSS_BYTES:
                    css[resp.url] = body.decode('utf-8', 'replace')
        except Exception:  # noqa: BLE001 — body may be unavailable for redirects/aborted requests
            pass

    try:
        ctx.add_init_script(config_script(trap_names))
        ctx.add_init_script(INJECT)
        page = ctx.new_page()
        page.on('response', on_response)
        page.goto(url, wait_until='load', timeout=s.nav_timeout_ms)
        try:
            page.wait_for_load_state('networkidle', timeout=s.idle_timeout_ms)
        except Exception:  # noqa: BLE001 — long-polling pages never become idle
            pass
        page.wait_for_timeout(s.settle_ms)
        if action:
            action(page)
        data = page.evaluate('window.__mfc_collect ? window.__mfc_collect() : null')
        if data is None:
            return RunResult(False, error='instrumentation missing', final_url=page.url,
                             seconds=time.monotonic() - t0)
        parsed = []
        for item in data.get('crossOrigin', []):
            text = css.get(item['href'])
            n = 0
            if text is not None:
                n = page.evaluate('([t, w, m]) => window.__mfc_parseCss(t, w, m)',
                                  [text, item['writer'], item['method'] + '+fetched'])
            parsed.append({'href': item['href'], 'rules': n, 'fetched': text is not None})
        data['crossOriginParsed'] = parsed
        data['names'] = page.evaluate('window.__mfc_names()')
        if parsed:
            data['events'] = page.evaluate('window.__mfc_events()')
        return RunResult(True, data=data, final_url=page.url, seconds=time.monotonic() - t0)
    except Exception as e:  # noqa: BLE001
        return RunResult(False, error=f'{type(e).__name__}: {str(e)[:300]}', seconds=time.monotonic() - t0)
    finally:
        ctx.close()


# Globals that must not get a pre-installed trap: an accessor makes `name in window` true before the
# page creates the name, and Module Federation runtimes take an existing container global as
# "remote already loaded" and skip loading it. Containers are still found by the load-event diff.
NO_TRAP_PREFIXES = ('__FEDERATION__', '__GLOBAL_LOADING_REMOTE_ENTRY__', '__VMOK__', '__NATIVE_FEDERATION__',
                    '__webpack_', 'webpackChunk', '__federation')


def trap_candidates(data: dict) -> list[str]:
    mf = data.get('mf') or {}
    skip = {c['name'] for c in mf.get('containers', [])}
    for inst in mf.get('federation', []):
        skip.add(inst.get('name') or '')
        skip |= {x.get('name') or '' for x in inst.get('remotes', [])}
    skip |= {k.split(':http', 1)[0] for k in mf.get('loadedRemotes', [])}
    return [n for n in data.get('names', []) if n not in skip and not n.startswith(NO_TRAP_PREFIXES)]


def discover_names(browser: Browser, url: str, s: Settings,
                   action: Optional[Callable[[Page], None]] = None) -> tuple[list[str], RunResult]:
    r = run_page(browser, url, [], s, action)
    names = trap_candidates(r.data) if r.ok and r.data else []
    return names[:5000], r


def save_raw(out: Path, site_id: str, k: int, url: str, r: RunResult) -> None:
    raw = out / 'raw'
    raw.mkdir(parents=True, exist_ok=True)
    rec = {'site_id': site_id, 'run': k, 'url': url, 'ok': r.ok, 'error': r.error,
           'final_url': r.final_url, 'seconds': round(r.seconds, 1), 'data': r.data}
    with gzip.open(raw / f'{site_id}_r{k}.json.gz', 'wt', encoding='utf-8') as f:
        json.dump(rec, f, ensure_ascii=False)


def collect_site(browser: Browser, site_id: str, url: str, out: Path, runs: int, s: Settings,
                 check_robots: bool = True) -> dict:
    row = {'site_id': site_id, 'url': url, 'status': '', 'reason': '', 'runs_ok': 0,
           'final_url': '', 'mf_containers': 0, 'seconds': 0.0}
    t0 = time.monotonic()
    if check_robots:
        ok, why = robots_allows(url)
        if not ok:
            row.update(status='excluded', reason='robots')
            return row
    names, disc = discover_names(browser, url, s)
    if not disc.ok:
        row.update(status='excluded', reason='load_failed', final_url=disc.final_url)
        row['error'] = disc.error
        save_raw(out, site_id, 0, url, disc)
        return row
    save_raw(out, site_id, 0, url, disc)
    containers = set()
    for k in range(1, runs + 1):
        r = run_page(browser, url, names, s)
        save_raw(out, site_id, k, url, r)
        if r.ok:
            row['runs_ok'] += 1
            row['final_url'] = r.final_url
            containers |= set(mf_entries([{'data': r.data}]))
        time.sleep(2)  # politeness pause between runs
    row['mf_containers'] = len(containers)
    row['seconds'] = round(time.monotonic() - t0, 1)
    if row['runs_ok'] == 0:
        row.update(status='excluded', reason='load_failed')
    elif not containers:
        row.update(status='excluded', reason='mf_not_confirmed')
    else:
        row.update(status='collected')
    return row


def read_urls(path: Path) -> list[tuple[str, str]]:
    with path.open(newline='', encoding='utf-8') as f:
        return [(r['site_id'], r['url']) for r in csv.DictReader(f)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--urls', type=Path)
    ap.add_argument('--url')
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--runs', type=int, default=3)
    ap.add_argument('--chrome', help='path to a Chrome/Chromium executable (default: Playwright Chromium)')
    ap.add_argument('--headed', action='store_true')
    ap.add_argument('--no-robots', action='store_true')
    ap.add_argument('--limit', type=int)
    args = ap.parse_args()

    sites = read_urls(args.urls) if args.urls else [('s0001', args.url)]
    if args.limit:
        sites = sites[:args.limit]
    args.out.mkdir(parents=True, exist_ok=True)
    status_path = args.out / 'sites_status.csv'
    done = set()
    if status_path.exists():
        with status_path.open(encoding='utf-8') as f:
            done = {r['site_id'] for r in csv.DictReader(f)}
    fields = ['site_id', 'url', 'status', 'reason', 'runs_ok', 'final_url', 'mf_containers', 'seconds', 'error']
    s = Settings()
    with sync_playwright() as p:
        launch = {'headless': not args.headed}
        if args.chrome:
            launch['executable_path'] = args.chrome
        browser = p.chromium.launch(**launch)
        # a regular (non-headless) UA string plus a research token, so that sites can identify us
        page = browser.new_page()
        ua = page.evaluate('navigator.userAgent').replace('HeadlessChrome', 'Chrome')
        page.close()
        s.user_agent = f'{ua} {UA_TOKEN}'
        new_file = not status_path.exists()
        with status_path.open('a', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
            if new_file:
                w.writeheader()
            for i, (site_id, url) in enumerate(sites, 1):
                if site_id in done:
                    continue
                print(f'[{i}/{len(sites)}] {site_id} {url}', flush=True)
                row = collect_site(browser, site_id, url, args.out, args.runs, s, not args.no_robots)
                print(f'    -> {row["status"]} {row["reason"]} containers={row["mf_containers"]} '
                      f'{row["seconds"]}s', flush=True)
                w.writerow(row)
                f.flush()
        browser.close()


if __name__ == '__main__':
    main()
