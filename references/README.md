# references/ — 与标注记录解耦的来源资产

## 为什么要解耦

作者小传（`annotator.db` 的 `Tasks.ContextJson`）是**二手汇编**，未经独立核验。
把它固定在标注记录里，会导致：小传更新必须重跑全部标注、无法区分「有据」与「模型知识」、占位符「无传。」被当成有内容。

因此把它抽成**独立、可版本化的资产**，标注记录只用 `bio:<sha256>` 指针引用。

**未核验的内容不进标注记录，只在这里挂指针。**

## bio-index.jsonl.gz

一行一位作者（13,577 行），**不含小传正文**（正文由 `source-v1` 重建）。

| 字段 | 说明 |
|---|---|
| `author_id` | 源库作者 ID |
| `name` | 作者名 |
| `bio_sha256` | 小传正文 SHA-256；无小传为 `null` |
| `char_len` | 小传字符数 |
| `quality` | `full`(≥20字) / `brief`(<20字) / `placeholder`(字面「无传。」) / `missing` |
| `source` | 固定 `source-v1/annotator.db:Tasks.ContextJson` |
| `context_source` | 源标注的出处标记 |
| `tier` | 固定 `secondary_compilation` |
| `verified` | 固定 `false` |

当前分布：`full` 9,489 / `brief` 752 / `placeholder` 999 / `missing` 2,337。

## 标注记录怎么引用

`evidence[].sources[].ref` 使用 `bio:<sha256>`，并带 `bio_quality`：

```json
{"type":"source_text","ref":"bio:e4439e2c…","tier":"secondary_compilation",
 "verified":false,"bio_quality":"full","excerpt":"…"}
```

## 升级路径（核验后并入）

1. 外部核验某位作者的小传 → 产出新条目，`verified: true`、`tier: primary`，`bio_sha256` 随正文变化；
2. 重算 `bio-index.jsonl.gz`，发布新 `bio_index_sha256`；
3. 按 `bio:<sha>` 反查哪些标注记录受影响，**只重跑受影响的那部分**，而不是全量。

这就是解耦的收益：不可信的部分可以单独替换，不用推倒重来。

## yuanqu-title-restore.*（2026-12-15）

**问题**：元曲源的 `title` 形如 `曲牌・曲文前段`，`・` 之后到底是「标题」还是「正文」？
答案影响校验器的「原文」范围（`18e347f` 的 `record_lines()`）。

| 文件 | 内容 |
|---|---|
| `yuanqu-title-restore.md` | 核验报告：7 例逐字对照、475 条统计、反证、覆盖缺口、被挡来源 |
| `yuanqu-title-restore-evidence.jsonl.gz` | 1,949 行，逐条判定 + 外部见证（页/oldid/sha256/excerpt） |
| `yuanqu-corpus-index.jsonl.gz` | 355 行，维基文库 `Category:全元曲` 每页的 oldid / rev_ts / raw_sha256 |

结果：475 / 1,949 在外部原文中定位到，**291 条逐字一致**；定位到的记录里 90.3%（429/475）的 `・` 断在句中。
`tier`：`primary_witness`（291 行，`verified: true`）/ `witness_partial` / `absent`。
**只验证结构（`・` 后是正文），不验证正文用字**；用字差异见报告第 6 节（66121 `萧/箫`、72553 `去/先`、75038 原文缺字 `□`）。
