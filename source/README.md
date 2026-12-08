# 源数据（source-v1）

源数据是两个原始 SQLite 的完整快照，放在 GitHub Release，不进 Git：

- `poetry.db.gz`：作者、诗作、朝代、体裁、FTS。
- `annotator.db.gz`：`Tasks` 表，含作者上下文 `ContextJson`。

`main` 不提供预拆分 JSONL。源数据由维护者从 Release `source-v1` 一次性 staging 到只读目录；每个模型分支从该目录复制，自行校验、解压、抽取，并生成自己的 `input/manifest.json`；不得直接访问 Release，也不得使用其他分支的抽取结果。

## 维护者 staging（各模型分支的源）

维护者下载后放到只读目录，分支只读：

```text
<staging>/source-v1/
  poetry.db.gz
  annotator.db.gz
```

- 目录 `555`、文件 `444`；
- staging 只提供 `.gz` 字节，**不提供可信校验文件**；
- 校验锚点是 `main` 里的 `source/SHA256SUMS` 和 `source/MANIFEST.json`：分支必须用 `main` 的哈希核对收到的 `.gz`，再核对解压后 `.db` 的 `sqlite_sha256`；
- staging 路径由维护者提供，不写死在仓库里。

## 维护者下载

维护者下载需要 fine-grained PAT（`Contents: Read`）。token 只放环境变量，不要写进命令历史或提交。

私有库的 `releases/download/...` 直链即使带 token 也可能 404；用 GitHub API 的 asset URL。当前 `source-v1` 资产：

- `poetry.db.gz`：asset id `849700854`
- `annotator.db.gz`：asset id `849712707`

```bash
export GITHUB_TOKEN='<token>'
curl -L \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  -H "Accept: application/octet-stream" \
  -o poetry.db.gz \
  "https://api.github.com/repos/XiaoYangTongXue9802/TianCiDB/releases/assets/849700854"

curl -L \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  -H "Accept: application/octet-stream" \
  -o annotator.db.gz \
  "https://api.github.com/repos/XiaoYangTongXue9802/TianCiDB/releases/assets/849712707"
```

如果资产被重传、asset id 变了，按名字重新解析：

```bash
curl -sS \
  -H "Authorization: Bearer $GITHUB_TOKEN" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/XiaoYangTongXue9802/TianCiDB/releases/tags/source-v1" \
| python3 -c "import json,sys; [print(a['name'], a['url']) for a in json.load(sys.stdin)['assets']]"
```

Windows schannel 如果报吊销检查失败，给 curl 加 `--ssl-no-revoke`。

## 校验与解压

```bash
sha256sum -c SHA256SUMS
gunzip -k poetry.db.gz
gunzip -k annotator.db.gz
```

`SHA256SUMS` 只列出 Release 上的 `.db.gz`；解压后的 `.db` 哈希见 `MANIFEST.json` 的 `sqlite_sha256`。解压后两个库合计约 1.55GB，至少预留 3GB 磁盘。

## 基准计数

| 项 | 数量 |
|---|---:|
| `authors_zh_hans` | 13,577 |
| `poems_zh_hans` | 371,313 |
| `dynasties_zh_hans` | 11 |
| `poetry_types_zh_hans` | 17 |
| `authors_zh_hans.description` 非空 | 0 |
| `Tasks` 作者上下文非空（任务行） | 11,288 |
| `Tasks` 作者上下文覆盖（按作者去重） | 11,240 |
| 无作者上下文的作者 | 2,337 |
| `Tasks` 诗作上下文非空 | 371,313 |
| 诗作 `author_description` 非空 | 0 |
| 诗作按 `author_id` 回退作者上下文 | 349,528 有 / 21,785 无 |

`11,239` 是 WPF 本地 `author_bios.json` 的条数，不是本快照的对账基准；快照按作者去重是 11,240，唯一差集是陆叡（id=71）。

这些数字是核对基准，不是让你直接抄进产物。抽取后自己重新 `COUNT(*)`；不一致就停下来报告，不要带着错数继续跑。

## 表结构

`poetry.db`：

```text
authors_zh_hans(id, name, dynasty_id, description, created_at)
poems_zh_hans(id, type_id, title, content, content_hash, author_id, dynasty_id, created_at)
dynasties_zh_hans(...)
poetry_types_zh_hans(...)
```

- `poems_zh_hans.content` 是 JSON 字符串数组，每个元素是一行；先 `JSON.parse` 再判断联数。
- `authors_zh_hans.description` 全空，不能当作“没有小传”。
- `poems_zh_hans.author_id` 关联 `authors_zh_hans.id`。

`annotator.db`：

```text
Tasks(Id, Domain, SourceId, StableKey, ContextJson, State, ...)
```

- 作者上下文：`Domain='author'`，`ContextJson.author_description`。
- 诗作上下文：`Domain='poem'`，`ContextJson` 里也有作者小传。
- `ContextJson` 是线索，不是最终事实；冲突时按 `spec/CLOUD_AGENT_BRIEF.md` 核验。
- `ResponseJson` 是既有模型输出，不是源数据；不得当证据，也不得复制进新产物。
- `RawJson` 是任务原始载荷，可用于对齐 `task_id`，不要二次编辑。

## 分支自己的 extraction manifest

每个模型分支必须在 `input/manifest.json` 记录自己的抽取结果：

```json
{
  "source_release": "source-v1",
  "poetry_sha256": "<64位小写十六进制>",
  "annotator_sha256": "<64位小写十六进制>",
  "counts": {
    "authors": 13577,
    "poems": 371313,
    "author_context_nonempty": 11288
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

`input/data/` 是自己抽出来的中间文件，不提交；`input/manifest.json` 和抽取 SQL/脚本要提交，便于复核和重跑。

## 禁止

- 不把 `poetry.db`、`annotator.db` 或任何 `.db` 提交进 Git。
- 不把 token、本机绝对路径写进仓库或聊天。
- 不改原文、不合并/拆分原文行。
- 不把其他分支的抽取结果当作自己的输入。
