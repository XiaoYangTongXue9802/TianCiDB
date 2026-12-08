# 模型分支模板

在 `model/<model-slug>` 分支根目录按本目录创建文件。不要直接把本目录当产物目录。

## 分支初始化

```text
README.md
manifest.json
checkpoint.json
input/
├─ manifest.json
└─ extract.sql
output/.gitkeep
```

`input/data/` 放自己抽出来的中间文件，不提交；`input/manifest.json` 和抽取 SQL/脚本要提交。

## 每批产物

```text
output/batches/batch-000001.jsonl.gz
output/evidence/evidence-000001.jsonl.gz
output/eligibility.jsonl
output/failed.jsonl
```

每 500 条 output 提交一次，并更新 `manifest.json`、`checkpoint.json`。

## 约束

- 只读 `main`，只写当前模型分支。
- 不写 `main`，不写其他模型分支。
- 源数据从 `source-v1` Release 下载，自行校验和抽取；不用其他分支的抽取结果。
- 不提交源数据、SQLite、token、本机路径。
- 失败记录进 `output/failed.jsonl`，不得静默丢弃。
