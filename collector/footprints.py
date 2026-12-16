"""From raw page-side records to module footprints and conflicting intersections (formulas 1.2-1.6)."""
from __future__ import annotations

import gzip
import itertools
import json
import posixpath
import re
import urllib.parse
from collections import defaultdict
from pathlib import Path
from typing import Callable, Iterable

RESOURCES = ('G', 'S', 'D', 'C')
UNKNOWN = '?unknown'


def load_run(path: Path) -> dict:
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        return json.load(f)


def site_runs(raw_dir: Path, site_id: str, include_discovery: bool = False) -> list[dict]:
    runs = []
    for p in sorted(raw_dir.glob(f'{site_id}_r*.json.gz')):
        r = load_run(p)
        if r['run'] == 0 and not include_discovery:
            continue
        if r['ok']:
            runs.append(r)
    return runs


# ---------------------------------------------------------------- attribution: script -> module

def registrable_domain(host: str) -> str:
    """eTLD+1 approximation without a network suffix list: handles common two-level suffixes."""
    host = (host or '').lower().split(':')[0]
    parts = host.split('.')
    if len(parts) <= 2:
        return host
    two_level = {'co', 'com', 'net', 'org', 'gov', 'edu', 'ac', 'or', 'ne', 'go', 'gob', 'nic'}
    if parts[-2] in two_level and len(parts[-1]) == 2:
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


def strip_query(u: str) -> str:
    return u.split('#')[0].split('?')[0]


def base_of(url: str) -> str:
    u = strip_query(url)
    return u.rsplit('/', 1)[0] + '/'


REMOTE_ENTRY_RE = re.compile(r'/(?:remoteEntry[^/?#]*\.(?:m?js|json)|mf-manifest\.json)(?:[?#]|$)')


def mf_entries(runs: list[dict]) -> dict[str, str]:
    """Evidence of Module Federation remotes on a page: base URL -> remote name.

    Sources: container globals ({get, init}) with the script that created them; MF 2.0 runtime
    (__FEDERATION__ instances, moduleInfo, loading map); Native Federation; remote entries and
    manifests in the network log (covers ESM remote entries that create no global).
    """
    entries: dict[str, str] = {}

    def add(url: str, name: str) -> None:
        if url.startswith('http'):
            b = base_of(url)
            entries.setdefault(b, name or b.split('://', 1)[-1].rstrip('/'))

    for r in runs:
        mf = (r.get('data') or {}).get('mf') or {}
        for c in mf.get('containers', []):
            # records made before the {get, init}-only check carry no 'nkeys'; for them the creating
            # script must look like a remote entry (excludes e.g. GSAP plugins, which have get/init)
            if 'nkeys' in c or REMOTE_ENTRY_RE.search(c.get('creator', '')):
                add(c.get('creator', ''), c['name'])
        for inst in mf.get('federation', []):
            for rem in inst.get('remotes', []):
                add(rem.get('entry') or '', rem.get('name') or '')
        for k in mf.get('loadedRemotes', []):
            i = k.find(':http')
            if i > 0:
                add(k[i + 1:], k[:i])
        for nr in mf.get('nativeRemotes', []):
            b = nr.get('base') or ''
            add(b if b.endswith('/') else b + '/x', nr.get('name') or '')
        for res in (r.get('data') or {}).get('resources', []):
            if REMOTE_ENTRY_RE.search(res['name']):
                add(res['name'], '')
    return entries


class MfGrouping:
    """Module = MF container (its remote entry) + scripts loaded from the entry's base URL.

    Host = first-party scripts outside any MF base, inline code (frame URL = page URL) and the HTML
    parser. If a container's base also serves parser-inserted scripts of the page, that container
    is the host itself (an MF host that also exposes modules) and is labelled host.
    Third-party = scripts from other registrable domains.
    """

    def __init__(self, runs: list[dict]):
        self.page_urls = {strip_query(r['final_url'] or r['url']) for r in runs}
        self.page_domain = registrable_domain(urllib.parse.urlsplit(runs[0]['final_url'] or runs[0]['url']).hostname or '')
        entries = mf_entries(runs)        # base -> remote name
        parser = set()
        for r in runs:
            parser |= {strip_query(u) for u in r['data'].get('parserScripts', [])}
        # longest base first, so nested bases win
        self.bases = sorted(entries, key=len, reverse=True)
        self.names = entries
        # a base is the host itself only if it is first-party and serves scripts of the initial HTML
        self.host_bases = {b for b in self.bases
                           if registrable_domain(urllib.parse.urlsplit(b).hostname or '') == self.page_domain
                           and any(p.startswith(b) for p in parser)}
        self.n_containers = len(entries)

    def own_modules(self) -> list[str]:
        """Host plus every remote found on the page, whether or not it made observable accesses."""
        mods = {'host'}
        for b in self.bases:
            mods.add('host' if b in self.host_bases else 'mf:' + self.names[b])
        return sorted(mods)

    def module(self, script_url: str) -> tuple[str, str]:
        """Returns (module_id, category) with category in host | mf-remote | third-party | unknown."""
        if not script_url or script_url == '<anonymous>':
            return UNKNOWN, 'unknown'
        u = strip_query(script_url)
        if u in self.page_urls:
            return 'host', 'host'
        for b in self.bases:
            if u.startswith(b):
                if b in self.host_bases:
                    return 'host', 'host'
                return 'mf:' + self.names[b], 'mf-remote'
        host = urllib.parse.urlsplit(u).hostname or ''
        if registrable_domain(host) == self.page_domain:
            return 'host', 'host'
        return 'tp:' + registrable_domain(host), 'third-party'


class DomainGrouping(MfGrouping):
    """Sensitivity variant: module = registrable domain of the script (MF bases ignored)."""

    def module(self, script_url: str) -> tuple[str, str]:
        if not script_url or script_url == '<anonymous>':
            return UNKNOWN, 'unknown'
        host = urllib.parse.urlsplit(strip_query(script_url)).hostname or ''
        d = registrable_domain(host)
        if d == self.page_domain:
            return 'host', 'host'
        is_mf = any(urllib.parse.urlsplit(b).hostname and registrable_domain(urllib.parse.urlsplit(b).hostname) == d
                    for b in self.bases)
        return ('dom:' + d, 'mf-remote' if is_mf else 'third-party')


# ---------------------------------------------------------------- footprints and conflicts

def contract_globals(runs: list[dict]) -> set[str]:
    """Globals that implement the Module Federation loading contract (container objects and MF
    runtime state). The host reading a remote's container is the intended composition mechanism, not
    interference, so these names are excluded from G locations."""
    names = {'__FEDERATION__', '__GLOBAL_LOADING_REMOTE_ENTRY__', '__VMOK__', '__NATIVE_FEDERATION__'}
    for r in runs:
        mf = (r.get('data') or {}).get('mf') or {}
        names |= {c['name'] for c in mf.get('containers', [])}
    return names


def footprints(runs: Iterable[dict], module_of: Callable[[str], tuple[str, str]],
               resources: Iterable[str] = RESOURCES) -> tuple[dict, dict, dict]:
    """Union over runs: fp[module][resource]['R'|'W'] = set(locations); category per module;
    counts of events with unknown attribution per resource."""
    res = set(resources)
    runs = list(runs)
    contract = contract_globals(runs)
    fp: dict = defaultdict(lambda: defaultdict(lambda: {'R': set(), 'W': set()}))
    cat: dict = {}
    unknown = defaultdict(int)
    for r in runs:
        for e in r['data']['events']:
            if e['r'] not in res:
                continue
            if e['r'] == 'G' and e['l'] in contract:
                continue
            m, c = module_of(e['s'])
            if c == 'unknown':
                unknown[e['r']] += 1
                continue
            cat[m] = c
            fp[m][e['r']][e['a']].add(e['l'])
    return fp, cat, unknown


def pair_conflicts(fp: dict, a: str, b: str, r: str) -> tuple[set, set]:
    fa, fb = fp[a][r], fp[b][r]
    ww = fa['W'] & fb['W']
    rw = (fa['W'] & fb['R']) | (fa['R'] & fb['W'])
    return ww, rw


def site_conflicts(fp: dict, modules: list[str], resources: Iterable[str] = RESOURCES) -> dict:
    """conf[(a, b)][r] = {'WW': set, 'RW': set} for all unordered pairs of the given modules."""
    out = {}
    for a, b in itertools.combinations(sorted(modules), 2):
        out[(a, b)] = {}
        for r in resources:
            ww, rw = pair_conflicts(fp, a, b, r)
            out[(a, b)][r] = {'WW': ww, 'RW': rw}
    return out


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)
