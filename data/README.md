# 源数据

本目录只放从 `poetry.db` / `annotator.db` 导出的压缩 JSONL，不放原始 SQLite。

## 文件布局

```text
data/
├─ manifest.json
├─ authors.jsonl.gz
└─ poems/
   ├─ part-0001.jsonl.gz
   ├─ part-0002.jsonl.gz
   └─ ...
```

- `authors.jsonl.gz`：13,577 位作者，一行一个 JSON。
- `poems/part-*.jsonl.gz`：371,313 首诗作，按固定 ID 区间分片。
- 分片大小以 10,000–20,000 条为宜，避免单文件过大。
- 每行必须是独立、可解析的 JSON 对象，UTF-8，无 BOM。

## manifest.json

```json
{
  "project": "tianci-poetry",
  "generated_at": "2026-12-08T00:00:00+08:00",
  "source": {
    "authors": 13577,
    "poems": 371313
  },
  "authors": {
    "file": "authors.jsonl.gz",
    "count": 13577,
    "sha256": "<64位小写十六进制>"
  },
  "poems": [
    {
      "file": "poems/part-0001.jsonl.gz",
      "range": [1, 20000],
      "count": 20000,
      "sha256": "<64位小写十六进制>"
    }
  ]
}
```

## 输入字段

作者记录至少包含：

```text
task_id, domain, source_id, stable_key, id, name, dynasty_id, dynasty, description, context
```

诗作记录至少包含：

```text
task_id, domain, source_id, stable_key, id, title, content, author_id, author,
dynasty_id, dynasty, type_id, type, content_hash, author_description
```

`context` 和 `author_description` 只作线索，不是最终事实；冲突时按 `spec/CLOUD_AGENT_BRIEF.md` 核验。

## 禁止

- 不提交 `poetry.db`、`annotator.db` 或任何 `.db` 文件。
- 不提交本机绝对路径、API Key、token。
- 不手工改原文；源数据只做导出，不做二次编辑。
