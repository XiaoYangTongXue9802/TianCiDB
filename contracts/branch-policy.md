# 分支与提交规则

## 角色

| 分支 | 谁写 | 规则 |
|---|---|---|
| `main` | 维护者 | 只放规范、源数据校验信息、模板、工具；开启分支保护，agent 只读 |
| `model/<model-slug>` | 对应模型 agent | 只写自己的分支；读 `main`；不写 `main`，不碰其他模型分支 |

模型分支示例：`model/MiniMax-M4`、`model/Qwen3.8-Max`。

## 源数据交付

`main` 不放预拆分 JSONL，也不放 SQLite。源数据是 `source-v1` Release 里的两个完整快照：

- `poetry.db.gz`
- `annotator.db.gz`

每个模型分支必须自己完成：

1. 从维护者提供的 staging 目录复制两个 `.gz`（staging 由维护者从 `source-v1` 一次性下载，分支不直接访问 Release；staging 只提供字节，不提供可信校验）。
2. 用 `main` 的 `source/SHA256SUMS` 校验 `.gz`，再用 `main` 的 `source/MANIFEST.json` 校验解压后 `.db` 的 `sqlite_sha256`；不得使用 staging 附带的校验文件。
3. 解压并自行抽取作者/诗作/上下文。
4. 生成自己分支的 `input/manifest.json`，记录源 release、`source_commit`、两个库 SHA-256、实际计数、抽取 SQL/脚本、分片哈希。

```json
{
  "source_release": "source-v1",
  "source_commit": "<40位小写十六进制 main commit>",
  "poetry_sha256": "<64位小写十六进制>",
  "annotator_sha256": "<64位小写十六进制>",
  "counts": {
    "authors": 13577,
    "poems": 371313,
    "author_context_nonempty": 11288,
    "author_context_distinct_authors": 11240
  },
  "extractor": "input/extract.sql",
  "generated_at": "2026-12-08T00:00:00+08:00",
  "shards": [
    {
      "file": "input/data/authors.jsonl.gz",
      "count": 13577,
      "sha256": "<64位小写十六进制>"
    }
  ]
}
```

- `author_context_nonempty` 是任务行；按作者去重是 11,240。`11,239` 是 WPF 本地 `author_bios.json` 的条数，不是本快照基准（唯一差集为陆叡 id=71）。
- 不得直接使用其他分支的抽取文件。
- 自己的计数与 `source/MANIFEST.json` 不一致时，停止并报告；不要静默跳过行。
- `annotator.db` 只把 `Tasks.ContextJson` 当作者小传线索；`ResponseJson` 是既有模型输出，不是源数据，不得当证据。
- 这样每个分支的抽取错误是独立的；不同分支的 `input/manifest.json` 可以对账，避免“一家拆错，所有人一起错”。

## Agent 工作流

1. `git fetch origin main`
2. 从 `main` 读取 `source/`、`spec/`、`contracts/`。
3. 下载并校验 `source-v1`，生成/更新自己的 `input/manifest.json`。
4. 读取自己分支的 `checkpoint.json`，从上次位置继续。
5. 按自己的批次处理；每 500 条产物写一个批次文件。
6. 运行自检，更新 `manifest.json` 和 `checkpoint.json`。
7. 提交并 push 到自己的模型分支。
8. 不合并到 `main`；由维护者验收后另行处理。

## 批次与提交

- 每 500 条 output 记录提交一次。
- 批次文件使用 gzip：
  - `output/batches/batch-000001.jsonl.gz`
  - `output/evidence/evidence-000001.jsonl.gz`
- 每批同时更新：
  - `output/eligibility.jsonl`
  - `output/failed.jsonl`
  - `manifest.json`
  - `checkpoint.json`
- commit message 固定：

```text
data(<model-slug>): batch <NNNNNN> (<count>)
```

示例：

```text
data(minimax-m4): batch 000001 (500)
```

- 单次提交不要混入其他模型的产物，不要混入源数据修改。

## 产物布局

```text
input/
├─ manifest.json          提交
├─ extract.sql            提交（或等价抽取脚本）
└─ data/                  不提交，自己本地保存
output/
├─ batches/
│  └─ batch-000001.jsonl.gz
├─ evidence/
│  └─ evidence-000001.jsonl.gz
├─ eligibility.jsonl
└─ failed.jsonl
manifest.json
checkpoint.json
```

`output/batches/*.jsonl.gz` 每行一个完整 output envelope，字段遵循 `spec/CLOUD_AGENT_BRIEF.md`。

## checkpoint.json

```json
{
  "model": "<model-slug>",
  "source_release": "source-v1",
  "extraction_manifest": "input/manifest.json",
  "last_batch": 0,
  "completed_task_ids": 0,
  "author_order": "poem_count_desc_id",
  "next_author_rank": 0,
  "next_author_id": null,
  "next_poem_id": 1,
  "updated_at": null
}
```

- 作者默认按存诗量降序、再按 id。`author_order` 记录下一批使用的顺序；`next_author_rank` 是该顺序下的 0-based 游标；`next_author_id` 仅作提示，可为 `null`。
- 恢复时从 `next_author_rank` 开始，按 `task_id` 跳过已完成记录；不要凭记忆重跑已完成 ID。
- 若试点批次使用非默认顺序（例如 `id_asc`），在批次 manifest 记录 `order`，后续恢复默认排序并跳过已完成 ID。

## 失败处理

- 无法完成的记录写入 `output/failed.jsonl`，包含 `task_id`、`error`、`created_at`。
- 不允许用空 `output` 冒充成功。
- 不允许静默丢弃记录。
- 单条来源失效/限流不导致整批回退；按规范降置信度并记录原因。

## 权限与安全

- Agent 使用每个模型独立的 GitHub Deploy Key（SSH，读写）。
- Deploy Key 绑定本仓库；GitHub 不按分支限制 deploy key，分支隔离靠约定和审计——agent 只允许 push 自己的 `model/<slug>` 分支。
- 私钥只放在云会话 Secret/环境变量中，不提交、不写进 URL、不发在聊天里。
- `main` 开分支保护，禁止直接 push。
- Git 历史不存 `poetry.db`、`annotator.db`、API Key、本机路径；源库只作为 Release 资产。

## 验收

维护者验收后才可把产物视为可用数据。至少检查：

- 每个分支的 `input/manifest.json` 计数与 `source/MANIFEST.json` 一致。
- JSONL 可逐行解析。
- schema 键、枚举、类型合法。
- 译文非空条数等于原文非空行数。
- 名句/注释/典故/生僻字通过原文子串检查。
- `manifest.json` 的数量、分片、SHA-256 与实际文件一致。
- `failed.jsonl` 有原因，没有静默丢失。
