-- 示例抽取口径。按自己的分支需要改写，但不要改原文。
-- poetry.db 作为 main，annotator.db 以 ann 挂载。
ATTACH DATABASE 'annotator.db' AS ann;

-- 作者 + 作者上下文（ContextJson 是线索，不是最终事实）
SELECT
  a.id              AS author_id,
  a.name            AS name,
  a.dynasty_id      AS dynasty_id,
  d.name            AS dynasty,
  t.ContextJson     AS context_json
FROM main.authors_zh_hans a
LEFT JOIN main.dynasties_zh_hans d ON d.id = a.dynasty_id
LEFT JOIN ann.Tasks t
  ON t.Domain = 'author' AND t.SourceId = a.id;

-- 诗作 + 作者 + 体裁；content 是 JSON 字符串数组，需在脚本里 JSON.parse
SELECT
  p.id              AS poem_id,
  p.title           AS title,
  p.content         AS content_json,
  p.content_hash    AS content_hash,
  p.author_id       AS author_id,
  a.name            AS author,
  p.dynasty_id      AS dynasty_id,
  p.type_id         AS type_id
FROM main.poems_zh_hans p
LEFT JOIN main.authors_zh_hans a ON a.id = p.author_id;
