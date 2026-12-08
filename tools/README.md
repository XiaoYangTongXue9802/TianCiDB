# 工具

共享校验与导出脚本放在这里。

## 计划中的校验项

- JSONL 逐行可解析，UTF-8，无 BOM。
- `output` 键与 `spec/schema_author.json` / `spec/schema_poem.json` 一致。
- 枚举值来自 `spec/vocab.json`。
- `translation` 非空条数等于原文非空行数。
- `notes[].term`、`famous_lines[].text`、`allusions[].text`、`rare_chars[].char` 是原文子串。
- `intro` ≤150 字，`appreciation` ≤200 字。
- `manifest.json` 的数量、分片、SHA-256 与实际文件一致。

pilot 验收后补入 `validate.mjs`；当前由各 agent 按 `spec/` 自检。
