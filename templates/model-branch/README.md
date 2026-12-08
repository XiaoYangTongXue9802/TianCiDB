# 模型分支模板

在 `model/<model-slug>` 分支根目录按本目录创建文件。不要直接把本目录当产物目录。

## 分支初始化

```text
README.md
manifest.json
checkpoint.json
output/.gitkeep
```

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
- 不提交源数据、SQLite、token、本机路径。
- 失败记录进 `output/failed.jsonl`，不得静默丢弃。
