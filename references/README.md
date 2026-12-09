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
