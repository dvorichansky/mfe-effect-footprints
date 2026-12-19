# Effect footprints of micro-frontend modules on real websites

Code and data of the individual project for the PhD course "Modern methods of data analysis" (KhNURE, 2026/27):
estimating potential interference of Module Federation modules on public websites.

| Path | What it is |
|---|---|
| `collector/inject.js` | page-side instrumentation: accesses to G (window globals), S (local/sessionStorage), D (id), C (selectors, custom properties), attributed by call stack |
| `collector/collect.py` | Playwright driver: discovery run + 3 measured runs per site, raw records to `data/<set>/raw/` |
| `collector/footprints.py` | script → module grouping (MF container base URL / host / third-party), footprints, conflicts |
| `collector/analyze.py` | site-level indicators Y (1.4–1.6), Wilson intervals, `derived/*.csv`, `summary.json`; `sites.csv` also lists the names of all remotes of a site (`remote_names`, incl. remotes without observed accesses) and C conflicts at (selector, property) granularity (`c_sel_WW`, `c_sel_prop_WW`, `Y_Cprop_WW`) |
| `sampling/candidates.sql` | HTTP Archive (BigQuery) query for the sampling frame |
| `sampling/sample.py` | seeded random sampling (pilot: `--pilot 40` → 20 sites, all with remoteEntry evidence, as the frame has no detector-only sites; main: SRS) |
| `validation/demo_eval.py` | precision/recall on the demo app of the article (`dvorichansky/mfe-interference`), scenarios 01, 02, 04, 05 |
| `validation/mf_eval.py`, `validation/mf-app/` | locally built Module Federation app (host + 2 remotes) with planted conflicts |
| `scripts/run_pilot.sh` | whole pilot pipeline |
| `analysis/smad_sections_3_5.ipynb` | report sections 3 (data preparation, EDA, sensitivity) and 5 (Wilson intervals, H1–H3, clustering); tables and figures in `analysis/out/` |

## Measurement rules (short)

- Location granularity follows Table 1.1 of the report. A write of an unchanged value counts as a read.
- G: a discovery run lists globals created by the page; in measured runs accessor traps are installed for them
  before any page script runs, so creation and later accesses are attributed by the call stack. Other globals are
  found by diffing `window` at script `load` events (attributed to that script) and at the end (unattributed).
- D: ids that enter the document tree (MutationObserver; shadow trees excluded); writer = script that set the id,
  else the script that inserted the subtree, else the HTML parser (host). Reads = `document.getElementById` /
  `document.querySelector(All)` with `#id`.
- C: document-scope style sheets at the end of the run; writer = script that inserted the `<style>/<link>`,
  set its text or called `insertRule`/`replaceSync`; parser-inserted sheets belong to the host.
- Module: an MF container (base URL of its remote entry) + every script from that base; host: first-party scripts,
  inline code and the parser; third-party: other registrable domains. Sensitivity: grouping by domain.

## Raw records

The raw browser records are not stored in git (≈170 MB). They are attached to the
[`raw-data-v2` release](https://github.com/dvorichansky/mfe-effect-footprints/releases/tag/raw-data-v2):

- `main_raw.zip` + `main_raw.z01` — main collection, 160 sites (split zip: put both files in one folder and unzip `main_raw.zip`);
- `pilot_raw_v2.zip` — pilot, 20 sites, collected with the fixed MF detection.

Unzip them into `data/main/raw/` and `data/pilot/raw/`. The notebook needs only `data/*/derived/` and the sample CSVs,
which are in the repository, so the raw records are required only to recompute the indicators from scratch.

The records of the first pilot run (before the Module Federation 2.0 / Native Federation detection was fixed) are
not published, so the numbers of that run cannot be recomputed from this repository; the pilot results in the
report come from `pilot_raw_v2.zip`.

## Notes on the analysis

- Platforms (sites that load a remote with the same name) are found from `remote_names` in `sites.csv`, i.e. from
  all remotes of a site, not only those with a non-empty footprint: 6 platforms, 47 sites
  (`analysis/out/t3_5_platforms.csv`).
- `analysis/out/t5_4b_silhouette_robustness.csv`: silhouette of the k-means partition under a bootstrap over
  sites and for alternative sets of modules (own modules only, with zero-footprint modules).
- `analysis/out/t3_7_ww_classes.csv` counts unique conflict locations per site (a location shared by several
  module pairs of one site is counted once).

## Reproducing

```bash
pip install -r requirements.txt && python -m playwright install chromium
(cd validation/mf-app && npm ci && npm run build)
python -m validation.demo_eval --demo ../mfe-interference --runs 3
python -m validation.mf_eval --runs 3
jupyter nbconvert --to notebook --execute --inplace analysis/smad_sections_3_5.ipynb
```

Collection respects robots.txt, uses no authentication and no user actions, pauses between runs and stores
no personal data (only names of globals, storage keys, ids and selectors). The user agent carries the token
`mfe-footprint-research`.
