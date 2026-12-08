# TianCiDB

天赐诗游古诗词标注协作仓库。

`main` 只放规范、源数据校验信息、模板和工具；各模型在独立分支自行抽取、标注、提交，互不覆盖。Git 历史不存 SQLite、API Key 或本机路径。

## 目录

```text
spec/                    标注规范
  CLOUD_AGENT_BRIEF.md   完整任务契约
  schema_author.json     作者输出 schema
  schema_poem.json       诗作输出 schema
  vocab.json             受控词表
source/                  源库快照的下载说明、计数与 SHA-256
contracts/               分支、提交、产物布局规则
templates/model-branch/  模型分支目录模板
tools/                   快照打包与校验工具
```

## 分支模型

- `main`：受保护，agent 只读；只由维护者更新规范、源数据校验信息和模板。
- `model/<model-slug>`：每个模型一个分支，例如 `model/MiniMax-M4`。
- 每个 agent 只读 `main`，只写自己的模型分支；不写 `main`，不碰其他模型分支。

## 源数据交付

- `main` 不提供预拆分 JSONL。源数据是 `poetry.db` / `annotator.db` 的完整 SQLite 快照，放在 GitHub Release `source-v1`。
- `source/MANIFEST.json` 和 `source/SHA256SUMS` 只记录计数与哈希；DB 本身不进 Git。
- 每个模型分支必须自行下载、校验、解压、抽取，并生成自己的 `input/manifest.json`；不得直接使用其他分支的抽取结果。
- 这样任何一家的抽取错误不会成为所有人的唯一输入；不同分支的计数和哈希可以互相对账。

## 产物

模型产物写到自己的分支：`output/batches/`、`output/evidence/`、`output/eligibility.jsonl`、`output/failed.jsonl`、`manifest.json`、`checkpoint.json`。每 500 条产物提交一次；提交前更新 `manifest.json` 和 `checkpoint.json`。

## 当前状态

- 规范基于 `CLOUD_AGENT_BRIEF.md` v1.2。
- 云端 MiniMax-M4 正在做 50 条 pilot。
- 共享校验脚本在 pilot 验收后补入 `tools/`；当前由各 agent 按 `spec/` 自检。
