"""Random selection of sites from the HTTP Archive candidate list (sampling/candidates.sql output).

Pilot: --pilot N draws N/2 sites with remoteEntry evidence and the rest from detector-only sites
(to estimate the share of eligible sites in both strata). The 2026-11 frame has no detector-only
sites, so the pilot was drawn with --pilot 40 and contains 20 sites, all with remoteEntry evidence. Main sample: simple random sampling without replacement from the whole frame,
excluding the pilot sites, with a fixed seed.

Usage:
    python -m sampling.sample --candidates data/candidates.csv --pilot 40 --out data/pilot_sample.csv
    python -m sampling.sample --candidates data/candidates.csv --main 300 --exclude data/pilot_sample.csv \
        --out data/main_sample.csv
"""
from __future__ import annotations

import argparse
import csv
import random
import urllib.parse
from pathlib import Path

SEED = 20261212


def read_frame(path: Path) -> list[dict]:
    rows, seen = [], set()
    with path.open(newline='', encoding='utf-8') as f:
        for r in csv.DictReader(f):
            u = r['page'].strip()
            p = urllib.parse.urlsplit(u)
            if p.scheme not in ('http', 'https') or not p.hostname:
                continue
            key = p.hostname.lower()
            if key in seen:
                continue
            seen.add(key)
            r['by_detector'] = str(r.get('by_detector', '')).lower() in ('true', '1')
            r['n_remote_entry'] = int(r.get('n_remote_entry') or 0)
            rows.append(r)
    return sorted(rows, key=lambda r: r['page'])


def write(rows: list[dict], out: Path, prefix: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['site_id', 'url', 'rank', 'by_detector', 'n_remote_entry', 'stratum'])
        for i, r in enumerate(rows, 1):
            w.writerow([f'{prefix}{i:04d}', r['page'], r.get('rank', ''), r['by_detector'],
                        r['n_remote_entry'], r.get('stratum', '')])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--candidates', type=Path, required=True)
    ap.add_argument('--pilot', type=int)
    ap.add_argument('--main', type=int)
    ap.add_argument('--exclude', type=Path)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--seed', type=int, default=SEED)
    args = ap.parse_args()
    frame = read_frame(args.candidates)
    rng = random.Random(args.seed)
    n_entry = sum(1 for r in frame if r['n_remote_entry'] > 0)
    print(f'frame: {len(frame)} sites; with remoteEntry evidence: {n_entry}; detector only: {len(frame) - n_entry}')
    if args.pilot:
        a = [r for r in frame if r['n_remote_entry'] > 0]
        b = [r for r in frame if r['n_remote_entry'] == 0]
        half = args.pilot // 2
        pa = rng.sample(a, min(half, len(a)))
        pb = rng.sample(b, min(args.pilot - len(pa), len(b)))
        for r in pa:
            r['stratum'] = 'remote_entry'
        for r in pb:
            r['stratum'] = 'detector_only'
        write(pa + pb, args.out, 'p')
    else:
        excl = set()
        if args.exclude:
            with args.exclude.open(encoding='utf-8') as f:
                excl = {urllib.parse.urlsplit(r['url']).hostname.lower() for r in csv.DictReader(f)}
        pool = [r for r in frame if urllib.parse.urlsplit(r['page']).hostname.lower() not in excl]
        chosen = rng.sample(pool, min(args.main, len(pool)))
        for r in chosen:
            r['stratum'] = 'srs'
        write(chosen, args.out, 's')
    print(f'written: {args.out}')


if __name__ == '__main__':
    main()
