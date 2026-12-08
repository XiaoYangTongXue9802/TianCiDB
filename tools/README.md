# 工具

共享校验与源库打包脚本放在这里。

## 源库快照

`make_source_snapshot.mjs` 只做整库一致性备份和 gzip，不筛选、不改写任何表：

```bash
node tools/make_source_snapshot.mjs \
  --poetry ../poetry.db \
  --annotator ../annotator.db \
  --out source \
  --tag source-v1
```

产物是 `source/poetry.db.gz`、`source/annotator.db.gz`、`source/SHA256SUMS`、`source/MANIFEST.json`。只有后两个小文件进 Git，`.db` 和 `.db.gz` 都不提交。

## 计划中的校验项

- JSONL 逐行可解析，UTF-8，无 BOM。
- `output` 键与 `spec/schema_author.json` / `spec/schema_poem.json` 一致。
- 枚举值来自 `spec/vocab.json`。
- `translation` 非空条数等于原文非空行数。
- `notes[].term`、`famous_lines[].text`、`allusions[].text`、`rare_chars[].char` 是原文子串。
- `intro` ≤150 字，`appreciation` ≤200 字。
- `manifest.json` 的数量、分片、SHA-256 与实际文件一致。

pilot 验收后补入 `validate.mjs`；当前由各 agent 按 `spec/` 自检。
