-- Генеральна сукупність: кореневі сторінки (desktop) обходу HTTP Archive, на яких
--   (а) детектор Wappalyzer фіксує технологію «Module Federation», або
--   (б) сторінка завантажує remoteEntry*.js чи mf-manifest.json (MF 2.0 / ESM-контейнери, яких детектор не бачить).
-- Дату обходу задати в обох місцях (перше число місяця). Перед запуском консоль показує обсяг сканування;
-- безкоштовний ліміт BigQuery — 1 ТБ на місяць.
WITH mf_tech AS (
  SELECT page, ANY_VALUE(rank) AS rank
  FROM `httparchive.crawl.pages`, UNNEST(technologies) AS t
  WHERE date = '2026-11-01' AND client = 'desktop' AND is_root_page
    AND t.technology = 'Module Federation'
  GROUP BY page
),
mf_entry AS (
  SELECT page, ANY_VALUE(rank) AS rank, COUNT(DISTINCT url) AS n_remote_entry
  FROM `httparchive.crawl.requests`
  WHERE date = '2026-11-01' AND client = 'desktop' AND is_root_page
    AND (REGEXP_CONTAINS(url, r'/remoteEntry[^/]*\.m?js') OR ENDS_WITH(SPLIT(url, '?')[OFFSET(0)], 'mf-manifest.json'))
  GROUP BY page
)
SELECT
  page,
  COALESCE(t.rank, e.rank) AS rank,
  t.page IS NOT NULL AS by_detector,
  IFNULL(e.n_remote_entry, 0) AS n_remote_entry
FROM mf_tech AS t
FULL OUTER JOIN mf_entry AS e USING (page)
ORDER BY page;
