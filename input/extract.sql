-- A-stage extraction, equivalent SQL to input/extract.py (for review and rerun).
-- Connection: annotator.db opened read-only, poetry.db attached as poi.
--   python3 -c "import sqlite3;c=sqlite3.connect('file:src/annotator.db?mode=ro',uri=True);c.execute(\"ATTACH 'src/poetry.db' AS poi\")"
-- Tasks.ResponseJson is deliberately never selected.
--
-- Dedup priority for author tasks (also used for poem tasks):
--   1. ContextJson non-empty first
--   2. State='Failed' last
--   3. Id DESC   (Id is INTEGER PRIMARY KEY, i.e. Tasks.rowid, so this is max rowid)
--
-- The file is split into two runnable queries by the "-- @query" markers.
-- Each query returns exactly one row per source row (13,577 / 371,313).

-- @query authors
WITH author_task AS (
  SELECT Id, SourceId, StableKey, State, ContextJson
  FROM (
    SELECT Id, SourceId, StableKey, State, ContextJson,
           ROW_NUMBER() OVER (
             PARTITION BY SourceId
             ORDER BY CASE WHEN ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''
                           THEN 0 ELSE 1 END,
                      CASE WHEN State = 'Failed' THEN 1 ELSE 0 END,
                      Id DESC
           ) AS rn
    FROM main.Tasks
    WHERE Domain = 'author'
  )
  WHERE rn = 1
)
SELECT
  'author:' || a.id                                   AS task_id,
  a.id                                                AS source_id,
  'author'                                            AS domain,
  t.StableKey                                         AS stable_key,
  a.name                                              AS name,
  a.dynasty_id                                        AS dynasty_id,
  d.name                                              AS dynasty,
  json_extract(t.ContextJson, '$.author_description') AS author_description,
  json_extract(t.ContextJson, '$.source')             AS context_source,
  t.Id                                                AS task_row_id
FROM poi.authors_zh_hans a
LEFT JOIN poi.dynasties_zh_hans d ON d.id = a.dynasty_id
LEFT JOIN author_task t ON t.SourceId = a.id
ORDER BY a.id;

-- @query poems
-- NOTE: in source-v1 every Domain='poem' ContextJson has author_description = null
-- (0 rows non-empty), so the biography necessarily falls back to the author-level
-- task context; author_description_source records which one was used (author_task / missing).
WITH author_task AS (
  SELECT Id, SourceId, StableKey, State, ContextJson
  FROM (
    SELECT Id, SourceId, StableKey, State, ContextJson,
           ROW_NUMBER() OVER (
             PARTITION BY SourceId
             ORDER BY CASE WHEN ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''
                           THEN 0 ELSE 1 END,
                      CASE WHEN State = 'Failed' THEN 1 ELSE 0 END,
                      Id DESC
           ) AS rn
    FROM main.Tasks
    WHERE Domain = 'author'
  )
  WHERE rn = 1
),
poem_task AS (
  SELECT Id, SourceId, StableKey, State, ContextJson
  FROM (
    SELECT Id, SourceId, StableKey, State, ContextJson,
           ROW_NUMBER() OVER (
             PARTITION BY SourceId
             ORDER BY CASE WHEN ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''
                           THEN 0 ELSE 1 END,
                      CASE WHEN State = 'Failed' THEN 1 ELSE 0 END,
                      Id DESC
           ) AS rn
    FROM main.Tasks
    WHERE Domain = 'poem'
  )
  WHERE rn = 1
)
SELECT
  'poem:' || p.id                                     AS task_id,
  p.id                                                AS source_id,
  'poem'                                              AS domain,
  pt.StableKey                                        AS stable_key,
  p.title                                             AS title,
  p.content                                           AS content_json_array,
  json_array_length(p.content)                        AS line_count,
  p.content_hash                                      AS content_hash,
  p.author_id                                         AS author_id,
  a.name                                              AS author,
  p.dynasty_id                                        AS dynasty_id,
  d.name                                              AS dynasty,
  p.type_id                                           AS type_id,
  ty.name                                             AS type_name,
  CASE
    WHEN json_extract(pt.ContextJson, '$.author_description') IS NOT NULL
     AND TRIM(json_extract(pt.ContextJson, '$.author_description')) <> ''
      THEN json_extract(pt.ContextJson, '$.author_description')
    ELSE json_extract(at.ContextJson, '$.author_description')
  END                                                 AS author_description
FROM poi.poems_zh_hans p
LEFT JOIN poi.authors_zh_hans      a  ON a.id  = p.author_id
LEFT JOIN poi.dynasties_zh_hans    d  ON d.id  = p.dynasty_id
LEFT JOIN poi.poetry_types_zh_hans ty ON ty.id = p.type_id
LEFT JOIN poem_task   pt ON pt.SourceId = p.id
LEFT JOIN author_task at ON at.SourceId = p.author_id
ORDER BY p.id;

-- Reconciliation queries: input/recon.py (8 metric groups).
