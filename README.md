# TianCiDB

天赐诗游古诗词标注协作仓库。

`main` 只放规范、源数据和模板；各模型在独立分支产出标注，互不覆盖。仓库不存 SQLite、API Key 或本机路径。

## 目录

```text
spec/                    标注规范
  CLOUD_AGENT_BRIEF.md   完整任务契约
  schema_author.json     作者输出 schema
  schema_poem.json       诗作输出 schema
  vocab.json             受控词表
data/                    压缩后的源数据与 manifest
contracts/               分支、提交、产物布局规则
templates/model-branch/  模型分支目录模板
tools/                   校验与导出工具
```

## 分支模型

- `main`：受保护，agent 只读；只由维护者更新规范、源数据和模板。
- `model/<model-slug>`：每个模型一个分支，例如 `model/MiniMax-M4`。
- 每个 agent 只读 `main`，只写自己的模型分支；不写 `main`，不碰其他模型分支。

## 数据与产物

- 源数据使用 gzip JSONL 分片，不使用 SQLite。
- `data/manifest.json` 记录分片、数量、SHA-256 和生成时间。
- 模型产物写到自己的分支：`output/batches/`、`output/evidence/`、`output/eligibility.jsonl`、`output/failed.jsonl`、`manifest.json`、`checkpoint.json`。
- 每 500 条产物提交一次；提交前更新 `manifest.json` 和 `checkpoint.json`。

## 当前状态

- 规范基于 `CLOUD_AGENT_BRIEF.md` v1.1。
- 云端 MiniMax-M4 正在做 50 条 pilot。
- 共享校验脚本在 pilot 验收后补入 `tools/`；当前由各 agent 按 `spec/` 自检。
