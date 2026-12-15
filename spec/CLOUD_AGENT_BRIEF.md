# 天赐诗游 · 诗词数据云端补全任务说明

> 给云端 Agent：
>
> 这是一份自包含的项目说明和执行契约。请先完整阅读，再开始处理数据。
>
> 本次任务不是写代码，也不是改数据库；你的核心工作是利用联网检索能力，产出**可核验、可入库、可追溯**的诗词标注数据。
>
> 如果拿不到 `source-v1` 源库快照、或没有明确批次范围，请先停下来索取，不要凭空生成任务。
>
> 如果你的运行环境不能联网，请先向用户说明；不要用模型记忆硬编作者生平、典故出处或来源 URL。

---

## 0. 一分钟摘要

- **项目**：微信小程序「天赐诗游」的古诗词学习数据层。
- **数据规模**：13,577 位作者、371,313 首诗/词/曲/文。
- **当前问题**：源库只有正文和少量元数据；作者小传字段全空；诗作缺译文、注释、赏析、典故、创作背景；离线模型生成的内容大量编造，不可用。
- **你的任务**：联网核验并补全作者小传与诗作标注，逐字段给出证据。
- **交付物**：JSONL 数据文件 + 逐条证据 + manifest + 未完成清单。
- **铁律**：**宁可空，不可编**。不编造生卒年、籍贯、事件、典故、出处和 URL；不修改原文；译文逐行对应；所有非空事实都要有来源。

### 0.1 首轮执行约定（v1.1，优先于后文冲突处）

- **首轮验证 50 条**：作者 20 位 = 5 位冲突样本（张茂先 id=1、方回、无名氏/佚名、同名异人、type_id=99 作者）+ 10 位唐宋大家 + 5 位冷门作者；诗作 30 首 = 20 首唐宋名篇 + 5 首词/曲 + 5 条 type_id=99/残句/空标题。拿到 `source-v1` 并完成自己的抽取后才开始。
- **批量**：首轮 100–200 条/批；稳定并经用户确认后，才可提高到 500–1,000 条/批。不得自行扩大范围。
- **agent 字段**：`name` 填 `qoder-cloud`，`model` 填 `MiniMax-M4`，`run_id` 填批次 ID；`source_sha256` 无值一律填 `null`。
- **输入**：源数据是 GitHub Release `source-v1` 里的 `poetry.db.gz` / `annotator.db.gz` 完整快照；按 `source/README.md` 自行下载、校验、抽取。不要使用他人预拆的 JSONL，也不要向用户索取逐条输入。
- **intro / appreciation**：仍要求非空，但允许最小事实句，例如“生卒年、籍贯待考，生平不详。”“仅存残句，主旨难考。”，置信度填 0.0，不算编造；禁止空串、套话和整段复制古籍原文。
- **evidence**：不要求逐字段全覆盖。只为关键、有争议、非显然的事实给证据；字段组可用对象指针（如 `/creation`）；译文用 `source_text`；`evidence` 顶层键用裸字段名（如 `birth_year`），不要带前导 `/`；`field` 内部仍用 JSON Pointer。
- **来源不可访问/限流**：记录原因并降低置信度，不因单条来源失效回退整批；禁止编造 URL。
- **长文**：非空原文超过 200 行、序跋、注疏，不强行逐行翻译，写 `ok=false`，`error="long_text_needs_manual"`，由本地另行处理。
- **子串不符**：`notes[].term`、`famous_lines[].text`、`allusions[].text`、`rare_chars[].char` 无法在原文精确匹配时，直接省略该项；数组允许为空，不因此判整条失败。
- **非诗文本**：`difficulty` 仍填 1–5（建议 1），`confidence.difficulty=0.0`，`game_eligible=false`；不新增 `null` 或“不可判”枚举。
- **受控词表**：`themes`、`emotions`、`imagery` 等允许空数组，不因无法归类而硬填。
- **意象分 A/B 两栏（v4）**：`imagery` 受控对表（用于筛选/统计），`imagery_free` 是自由栏，
  不受词表约束，但每项必须 1–4 字且是原文连续子串——表外不等于可编造。

### 0.2 源数据交付（v1.2）

- `main` 不提供预拆分 JSONL。源数据是两个原始 SQLite 的完整快照，放在 GitHub Release `source-v1`：`poetry.db.gz`、`annotator.db.gz`。
- 源数据由维护者从 Release `source-v1` 一次性 staging 到只读目录；staging 只提供 `.gz` 字节。每个模型分支必须自行复制，用 `main` 的 `source/SHA256SUMS` 校验 `.gz`、用 `main` 的 `source/MANIFEST.json` 校验解压后 `.db` 的 `sqlite_sha256`，再解压、抽取，并生成自己的 `input/manifest.json`（源 release、`source_commit`、两个库 SHA-256、实际行数、抽取 SQL/脚本、分片哈希）。分支不直接访问 Release，不得使用 staging 附带的校验文件，也不得使用其他分支的抽取结果。
- 抽取口径：`poetry.db` 提供作者/诗作/朝代/体裁；`authors_zh_hans.description` 全空，作者小传/上下文从 `annotator.db.Tasks.ContextJson`（`Domain='author'`）读取；`ResponseJson` 是既有模型输出，不是源数据，不得当证据。
- 基准计数：作者 13,577、诗作 371,313、作者上下文非空任务行 11,288、按作者去重 11,240（2,337 位无上下文）。`11,239` 是 WPF 本地 `author_bios.json` 的条数，不是本快照对账基准；唯一差集是陆叡（id=71），有快照上下文、无本地小传。自己重新 `COUNT(*)`；不一致就停下来报告，不要带着错数继续。
- 诗作上下文：`Domain='poem'` 的 `ContextJson` 只有 `author_id`/`author`/`dynasty`/`author_description`，且 `author_description` 全为 null；诗作作者小传必须按 `author_id` 回退到 author 任务上下文（实测 349,528 首有、21,785 首无）。无小传按“宁可空，不可编”处理。
- 这样每个分支的抽取错误是独立的；不同分支的 `input/manifest.json` 可以互相对账，避免“一家拆错，所有人一起错”。

---

## 1. 项目由来

### 1.1 数据从哪里来

项目底层是一个自建古诗词库 `poetry.db`，约 1.16 GB，包含：

- 13,577 位作者；
- 371,313 首诗、词、曲、赋、文、蒙学等文本；
- 11 个朝代标签；
- 17 个体裁标签，包括五言绝句、七言律诗、宋词、元曲、诗经、楚辞、论语等。

这些数据最初来自公开古诗文数据集的整理，后来被用于「天赐诗游」微信小程序。小程序有三个入口：

1. **补诗填字**：把诗句挖空，让用户从字池中填字；
2. **诗词闯关**：按唐、宋、元、五代分章，做“接下句 / 猜作者 / 猜朝代 / 填空字”等四选一题；
3. **每日一诗**：每天展示一首诗，支持收藏和分享。

小程序的 API 域名是 `https://poems.tianqioc.com`，数据层就是这套诗词库。

### 1.2 为什么会有标注程序

原始库只有“作者名、朝代、题目、正文、体裁”这类骨架信息，远远不够做学习产品：

- 用户不知道作者是谁、生活在什么时代；
- 诗句里的典故、地名、制度、生僻字没有解释；
- 没有逐句翻译，低龄用户读不懂；
- 没有主题、意象、情感、节令、难度等标签，无法出题和推荐；
- 作者生卒年、籍贯、交游、流派大量缺失，甚至朝代标签本身有错。

因此项目做了一个 WPF 标注程序 `PoetryAnnotator`（.NET Framework 4.8 + SQLite）。它把作者和诗作变成任务，调用大模型生成结构化 JSON，再校验、重试、入库。

### 1.3 为什么现在要交给云端 Agent

本地/离线模型有两个致命问题：

1. **无法联网核验**。作者生卒年、籍贯、仕履、典故出处，模型只能凭参数记忆回答，错得很自信。
2. **缺失时会“补空”或“编造”**。例如生卒年直接给一个看似合理的数字，或者把普通词语解释成典故。

实际产物中大量出现：生卒年为空、小传为空、译文与原文行数对不上、赏析是套话、典故出处是假书名。这样的数据不能进游戏，也不能给用户看。

所以需要云端 Agent：**有联网检索能力，能查原始资料，能给出 URL/书名/原文摘录，能明确说“查不到”**。

### 1.4 当前数据体检（真实统计）

| 项目 | 现状 |
|---|---|
| 作者总数 | 13,577 |
| 诗作总数 | 371,313 |
| `authors_zh_hans.description` | **13,577 条全部为空** |
| 本地作者小传库（WPF `author_bios.json`） | 11,239 条，可作线索；2,338 位作者没有本地小传 |
| 快照作者上下文（`Tasks.ContextJson`，按作者去重） | 11,240 位；2,337 位无上下文；11,288 是任务行 |
| 本地别名表 | 仅 2 条，远不够用 |
| 诗作正文 | 全部非空；平均约 4.71 行，最长 1,281 行 |
| 空标题诗作 | 233 首 |
| `type_id=99`（“其他”） | 93,527 首，占 25.2%，是混合桶，含清言、格言、蒙学、文、赋等，必须逐条判断文体 |
| 作者朝代分布（源库标签） | 唐 11,843；宋 1,489；元 229；先秦 10；五代 3；其余少量 |
| 体裁分布（源库标签） | 其他 93,527；七言绝句 84,784；七言律诗 68,967；五言律诗 64,517；宋词 21,349；五言绝句 17,292；元曲 10,898；乐府诗 9,032；五代词 543；诗经 305；楚辞 65；论语 20；四书五经 14 |

注意：上表的朝代和体裁都是**源库标签，不是最终事实**。源库存在明显错标，必须结合正文、作者小传和外部资料核验。

### 1.5 典型脏数据

- **张茂先（源库 id=1）**：源库标“唐”，但本地小传写的是“哲宗绍圣三年（一〇九六）通判永州”，指向宋代人物。两者必有一个错，不能直接照抄。
- **方回**：源库存诗 2,859 首，标“唐”；但文学史上通常把方回（1227—1307）归入宋末元初。需要按作者身份重新核验。
- **无名氏**：源库有 4,516 首诗挂在“无名氏”下；另有“佚名”“不详”等匿名条目。不能把匿名作者当成某个具体人物来写小传。
- **`type_id=99`**：大量条目不是严格意义上的“诗”，例如清言、格言、蒙学韵文、序跋、赋、文。文体判断错误会直接影响游戏出题。
- **同名异人**：源库作者名唯一，不代表历史上只有一个人。遇到同名作者，必须结合朝代、正文、小传和外部资料判断；不能把两个人的事迹合并。

### 1.6 本地小传怎么用

WPF 本地 `author_bios.json` 内置了约 11,239 条作者小传，来源是项目整理的古籍作者资料；它与快照 `Tasks.ContextJson` 的 11,240 位作者覆盖不是同一口径（快照多出的 1 位是陆叡 id=71，有上下文但无本地小传）。它们很有价值，但只能当**线索**：

- 可以从中提取生卒年、字号、籍贯、仕履、著作等候选事实；
- 必须用外部资料交叉验证；
- 如果小传与源库朝代冲突，以可核验的史料为准；
- 如果小传明显属于另一个同名人物，不要硬套；
- 不要把小传原文整段复制进 `intro`，要压缩成不超过 150 字的现代汉语小传。

---

## 2. 项目想做什么

### 2.1 一句话目标

把一套“只有正文和粗标签”的古诗词库，补成一套**事实可信、字段完整、逐条有据、可直接供学习产品使用**的结构化知识库。

### 2.2 四个具体目标

1. **作者可信**
   - 每位作者有生卒年、籍贯、字号、性别、身份、风格、流派、生平大事、简介；
   - 重要作者的信息完整，冷门作者至少做到“查得到的都写上，查不到的明确留空”；
   - 匿名作者按匿名处理，不强行对应到具体人物。

2. **诗作可读**
   - 每首诗有逐行译文，行数与原文严格对应；
   - 有必要的词语、人名、地名、制度、名物注释；
   - 有简短赏析、名句、生僻字、典故、创作背景；
   - 有主题、季节、节令、情感、意象、难度等标签。

3. **游戏可用**
   - 能区分诗、词、曲、赋、文、经典、蒙学、其他；
   - 只有文体清楚、正文干净、作者/朝代可信的条目才允许进入游戏题库；
   - 匿名、误署、残句、非诗文本要明确标记，不能混进“猜作者”“猜朝代”题。

4. **全程可审计**
   - 每个非空事实都能追溯到来源；
   - 来源可以是网页、古籍、数据库或原文；
   - 允许“查不到”，不允许“编一个”；
   - 交付物带 manifest、覆盖率、失败清单，能分批验收、断点续跑。

### 2.3 最终覆盖范围

最终目标是全量：13,577 位作者 + 371,313 首作品。

但不要一次性硬啃。建议按以下优先级分批，**分批不等于缩减范围**：

- **P0 作者**：存诗量前 500 位 + 所有有本地小传但信息冲突的作者；
- **P0 诗作**：有明确名句/名篇属性的作品、游戏常用的唐宋诗词、教材常见篇目；
- **P1**：其余有作者的诗词；
- **P2**：匿名、残句、非诗文本、超长文本。

每一批都必须完整交付，不允许“先随便填，后面再修”。

### 2.4 不做什么

- 不重写、不改写、不校勘原诗正文；
- 不把简体转繁体，也不做异体字统一；
- 不补写原库没有的题目；
- 不把赋、文、蒙学、清言硬标成“诗”来凑游戏题库；
- 不修改 `poetry.db`、`annotator.db` 或项目代码；
- 不生成“看起来像”的假生卒年、假籍贯、假典故、假出处、假 URL。

---

## 3. 达成标准

### 3.1 覆盖

- 用户指定的批次内，每一个 `task_id` 都必须有且只有一条记录；
- 成功记录 `ok=true`，失败记录 `ok=false` 并写清原因；
- 不允许漏条、重复、静默丢弃；
- `manifest.json` 的数量必须与 JSONL 实际行数一致。

### 3.2 质量

- 所有 `ok=true` 的 `output` 必须通过 JSON Schema；
- 所有必填键必须存在，不能靠“程序端补默认值”；
- 枚举值只能取受控词表；
- 作者 `intro` 不超过 150 字；
- 诗作 `translation` 的非空条数必须等于原文非空行数，且每条都不能是空字符串；
- **元曲的原文会先还原**：数据源把「曲牌・正文前段」写进 `title`，标注时把「・」之后的正文段按句末标点还原到 `content` 行首再送模型，`stable_key`/`content_hash` 不变；
- `appreciation` 不超过 200 字；
- `difficulty` 在 1–5；
- 名句、典故文本必须是正文的子串；注释词 `notes[].term` 允许落在标题上；
- 生僻字必须出现在原文中；
- `creation` 的年份、地点、依据、置信度不能互相矛盾。

### 3.3 证据

- 作者的非空事实字段，至少有一条来源；
- 诗作的典故、创作背景、争议性解释，至少有一条来源；
- 译文可以用原文本身作为依据，不必每条都找网页；
- 来源必须可定位：URL、书名+卷次/篇名、数据库条目、原文行号；
- 不允许“据记载”“网上说”“一般认为”这种无法核验的写法；
- 查不到就留空，并把置信度降到 0 或很低。

### 3.4 游戏可用

- `content_kind` 判断准确；
- 只有 `诗`、`词`、`曲` 可以进入游戏题库；
- 《诗经》《楚辞》按“诗”处理；如果条目实际是序、注、论文，则按“文/经典/其他”处理；
- 匿名作者、误署作者在作者条目的小传/证据中说明；残句、非诗文本在对应诗作批次的 `eligibility.jsonl` 里标记；
- 不能为了“可玩”而伪造作者或朝代。

### 3.5 分批与恢复

- 首轮每批 100–200 条，稳定并经用户确认后可提高到 500–1,000 条；按 `task_id` 去重；
- 每批一个 JSONL 文件，配一个批次 manifest；
- 记录已完成 ID 和下一批游标；
- 中断后从游标继续，不重复、不跳号；
- 交付目录独立，不覆盖源数据。

### 3.6 验收清单

- [ ] 指定范围内的 ID 全部出现；
- [ ] 无重复 `task_id`；
- [ ] 所有 JSON 可解析，无 Markdown 围栏、无注释、无尾逗号；
- [ ] 所有 `output` 符合 schema，没有多余键；
- [ ] 枚举值全部合法；
- [ ] 作者 `intro` 非空且 ≤150 字；
- [ ] 诗作 `translation` 行数对齐；
- [ ] 诗作 `appreciation` 非空且 ≤200 字；
- [ ] `difficulty` 在 1–5；
- [ ] 名句/注释/典故/生僻字都通过子串检查；
- [ ] `creation` 字段自洽；
- [ ] 关键/有争议的非空事实有证据，译文可用 `source_text`；
- [ ] 来源尽力核验；无法访问时已降置信度并记录原因，未因此回退整批；
- [ ] `manifest.json` 的数量与哈希正确；
- [ ] 失败记录有原因，没有空 `output` 冒充成功。

---

## 4. 输入数据

### 4.1 作者输入

作者表主要字段：

| 字段 | 含义 |
|---|---|
| `id` | 作者 ID，必须原样保留 |
| `name` | 作者名 |
| `dynasty_id` | 朝代 ID |
| `dynasty` | 朝代名（源库标签，可能是错的） |
| `description` | 作者小传，当前全部为空 |

作者输入 JSON 示例：

```json
{
  "id": 1,
  "name": "张茂先",
  "dynasty_id": 6,
  "dynasty": "唐",
  "description": null
}
```

如果用户提供了本地小传，会以 context 形式附上：

```json
{
  "author_id": 1,
  "author": "张茂先",
  "dynasty": "唐",
  "author_description": "字世京，哲宗绍圣三年（一〇九六）通判永州……"
}
```

**注意**：`author_description` 只是线索，不是最终事实。上例中源库标“唐”，小传却指向宋哲宗年间，必须核验。

### 4.2 诗作输入

诗作表主要字段：

| 字段 | 含义 |
|---|---|
| `id` | 诗作 ID，必须原样保留 |
| `title` | 题目，可能为空 |
| `content` | 正文，通常是 JSON 字符串数组，每个元素是一行/一联 |
| `author_id` | 作者 ID |
| `author` | 作者名 |
| `dynasty_id` | 朝代 ID |
| `dynasty` | 朝代名（源库标签） |
| `type_id` | 体裁 ID |
| `type` | 体裁名（源库标签，可能是错的） |
| `content_hash` | 正文哈希，可作稳定键 |
| `author_description` | 该作者的本地小传，仅作上下文 |

诗作输入 JSON 示例（结构示例，具体值以实际输入为准）：

```json
{
  "id": 123,
  "title": "<题名或空字符串>",
  "content": ["<第一联>", "<第二联>"],
  "author_id": 456,
  "author": "<作者名>",
  "dynasty_id": 7,
  "dynasty": "<朝代>",
  "type_id": 1,
  "type": "<体裁>",
  "content_hash": "<源库哈希>"
}
```

### 4.3 正文行数规则

- `content` 是数组时，数组里每个元素算一行/一联；
- `content` 是单个字符串时，按 1 行处理；
- 译文必须与原文逐行对应；
- 原文有空行时，译文数组保留对应位置，可以写空字符串；
- **非空译文条数必须等于非空原文条数**；
- 不得把两行合并成一句，也不得把一句拆成两行。

### 4.4 稳定键与身份

- 作者稳定键：`author:<name>|<dynasty_id>`；
- 诗作稳定键：优先用 `content_hash`；没有时用正文文本的 SHA-256；
- 任务 ID：`author:<id>` 或 `poem:<id>`；
- `source_id` 就是源库 `id`，不要重新编号；
- 不要因为同名、同题就合并两条记录；
- 如果发现同名异人，保留原 ID，在证据或 `eligibility.jsonl` 里标“存疑”，说明理由，由用户决定是否拆行。

---

## 5. 产出物

### 5.1 交付目录

建议输出到独立目录，例如：

```text
cloud_delivery/
├── manifest.json
├── authors.jsonl
├── poems.jsonl
├── evidence.jsonl
├── eligibility.jsonl
├── failed.jsonl
└── README.md
```

如果分批交付，可以按批次建子目录：

```text
cloud_delivery/
├── manifest.json
├── batch_0001/
│   ├── authors.jsonl
│   ├── poems.jsonl
│   ├── evidence.jsonl
│   ├── eligibility.jsonl
│   └── failed.jsonl
└── batch_0002/
    └── ...
```

### 5.2 JSONL 外层格式

每行一个 JSON 对象，UTF-8、无 BOM、无 Markdown 围栏、无注释、无尾逗号。

作者记录：

```json
{
  "task_id": "author:1",
  "domain": "author",
  "source_id": 1,
  "stable_key": "author:张茂先|6",
  "source_sha256": null,
  "ok": true,
  "output": {},
  "error": null,
  "agent": {
    "name": "<Agent 名称>",
    "model": "<模型名称>",
    "run_id": "<本次运行 ID>"
  },
  "created_at": "2026-12-08T12:00:00+08:00"
}
```

诗作记录：

```json
{
  "task_id": "poem:123",
  "domain": "poem",
  "source_id": 123,
  "stable_key": "<content_hash 或正文 SHA-256>",
  "source_sha256": null,
  "ok": true,
  "output": {},
  "error": null,
  "agent": {
    "name": "<Agent 名称>",
    "model": "<模型名称>",
    "run_id": "<本次运行 ID>"
  },
  "created_at": "2026-12-08T12:00:00+08:00"
}
```

说明：

- 上面的 `"output": {}` 只是外层外壳示例，实际必须替换成 5.3/5.4 节的完整对象；
- `output` 必须是**裸标注对象**，不能把外层元数据塞进去；
- `output` 的键必须与第 6 节字段表完全一致，不能多键，不能少键；
- `source_sha256` 只有用户提供时才填，否则为 `null`，不要编造；
- `ok=false` 时 `output` 为 `null`，`error` 写清原因；
- 同一批次中 `task_id` 不得重复。

### 5.3 作者 `output`

作者对象必须包含以下 11 个键：

```json
{
  "birth_year": null,
  "death_year": null,
  "birth_place": null,
  "aliases": [],
  "gender": "不详",
  "roles": [],
  "style_tags": [],
  "cliques": [],
  "timeline": [],
  "intro": "生卒年、籍贯待考。",
  "confidence": {
    "birth": 0.0,
    "death": 0.0,
    "birth_place": 0.0,
    "aliases": 0.0,
    "gender": 0.0,
    "roles": 0.0,
    "style_tags": 0.0,
    "cliques": 0.0,
    "timeline": 0.0,
    "intro": 0.0
  }
}
```

上面只是**结构示例**。真实任务中，凡是检索得到的事实都要填上，不能因为示例是空就照抄空值。

### 5.4 诗作 `output`

诗作对象必须包含以下 16 个必备键，另有一个可选键 `imagery_free`（自由意象，老记录可缺省）：

```json
{
  "content_kind": "其他",
  "themes": [],
  "seasons": [],
  "festivals": [],
  "emotions": [],
  "imagery": [],
  "translation": ["<第一联译文>"],
  "notes": [],
  "appreciation": "<基于原文的简短说明>",
  "famous_lines": [],
  "difficulty": 1,
  "rare_chars": [],
  "allusions": [],
  "creation": {
    "year": null,
    "year_label": null,
    "place": null,
    "place_present": null,
    "occasion": null,
    "basis": "不可考",
    "confidence": 0.0
  },
  "word_tune": null,
  "confidence": {
    "themes": 0.0,
    "seasons": 0.0,
    "festivals": 0.0,
    "emotions": 0.0,
    "translation": 0.0,
    "notes": 0.0,
    "appreciation": 0.0,
    "famous_lines": 0.0,
    "difficulty": 0.0,
    "rare_chars": 0.0,
    "allusions": 0.0,
    "imagery": 0.0,
    "creation": 0.0
  }
}
```

同样，这只是结构示例，不是让你把所有诗都填成空。

### 5.5 `evidence.jsonl`

一行对应一个 `task_id`：

```json
{
  "task_id": "author:1",
  "evidence": {
    "birth_year": [
      {
        "field": "/birth_year",
        "claim": "生年待考。",
        "basis": "不可考",
        "confidence": 0.0,
        "sources": []
      }
    ]
  }
}
```

字段说明：

- `field` 用 JSON Pointer：顶层字段是 `/birth_year`，数组元素是 `/translation/0`，对象子字段是 `/notes/0/term`；
- `claim` 写你主张的事实；
- `basis` 取：`原文`、`史料`、`学界共识`、`合理推断`、`不可考`；
- `confidence` 为 0–1；
- `sources` 是来源数组，每一项至少包含 `type` 和 `ref`。

来源对象建议格式：

```json
{
  "type": "web",
  "ref": "https://example.org/author/123",
  "title": "页面标题",
  "excerpt": "来源中的原文摘录",
  "retrieved_at": "2026-12-08"
}
```

`type` 取：

- `web`：网页；
- `book`：古籍/纸书/电子书；
- `database`：人物库、诗文库、索引库；
- `source_text`：本项目原文；
- `other`：其他可定位来源。

### 5.6 `eligibility.jsonl`

用于诗作批次的游戏侧筛选，不放进 `output`；作者批次不需要写该文件（留空或省略）：

```json
{
  "task_id": "poem:123",
  "content_kind": "其他",
  "game_eligible": false,
  "attribution": "无名氏",
  "reason": "清言/格言，不是诗"
}
```

字段说明：

- `content_kind`：与 `output.content_kind` 一致；
- `game_eligible`：仅 `诗`、`词`、`曲` 为 `true`；`赋`、`文`、`经典`、`蒙学`、`其他` 为 `false`；
- `attribution`：`确定`、`存疑`、`无名氏`、`误署`；
- `reason`：为什么可玩/不可玩，或为什么存疑。

### 5.7 `manifest.json`

```json
{
  "project": "tianci-poetry",
  "contract": "cloud-brief-v1",
  "created_at": "2026-12-08T12:00:00+08:00",
  "agent": {
    "name": "<Agent 名称>",
    "model": "<模型名称>",
    "run_id": "<本次运行 ID>"
  },
  "source": {
    "release": "source-v1",
    "poetry_sha256": "<64位小写十六进制>",
    "annotator_sha256": "<64位小写十六进制>",
    "authors": 13577,
    "poems": 371313,
    "author_context_nonempty": 11288
  },
  "batches": [
    {
      "domain": "author",
      "range": [1, 500],
      "file": "batch_0001/authors.jsonl",
      "count": 500,
      "sha256": "<64位小写十六进制>"
    }
  ],
  "coverage": {
    "authors": {
      "requested": 500,
      "ok": 498,
      "failed": 2
    },
    "poems": {
      "requested": 0,
      "ok": 0,
      "failed": 0
    }
  },
  "failed": [
    {
      "task_id": "author:123",
      "reason": "输入缺少正文/作者信息，无法标注"
    }
  ]
}
```

要求：

- `sha256` 必须是完整 64 位小写十六进制；
- `count` 必须等于文件实际行数；
- `coverage` 必须与 `ok`/`failed` 实际数量一致；
- 失败记录不能删掉，要进 `failed.jsonl` 和 manifest。

`failed.jsonl` 每行格式：

```json
{
  "task_id": "author:123",
  "source_id": 123,
  "reason": "输入缺少正文/作者信息，无法标注",
  "detail": "补充说明或已尝试的检索范围"
}
```

### 5.8 直接回填本地程序时

如果用户要把单条结果直接粘回 WPF 程序，只发送 `output` 对象本身：

- 不要外层 `task_id`、`evidence`、`ok`；
- 不要 Markdown 围栏；
- 不要解释文字；
- 只保留第 5.3/5.4 节的裸对象。

批量交付仍然用外层 envelope，方便追溯。

---

## 6. 字段规则

### 6.1 作者字段

| 字段 | 类型 | 规则 |
|---|---|---|
| `birth_year` | integer/null | 公元纪年；公元前用负数；必须早于 `death_year`；寿命超过 110 年要非常谨慎；查不到写 `null` |
| `death_year` | integer/null | 同上；只有“卒于某年”可靠时才填 |
| `birth_place` | string/null | 古地名，必要时括注今地，例如“眉州眉山（今四川眉山）”；查不到写 `null` |
| `aliases` | string[] | 0–10 个；字、号、谥号、别称；每个 ≤10 字；去重；不含本名 |
| `gender` | enum | 只能取 `男`、`女`、`不详` |
| `roles` | string[] | 0–3 个；只能取受控词表；不确定就少填 |
| `style_tags` | string[] | 0–4 个；只能取受控词表 |
| `cliques` | string[] | 0–5 个；流派、社团、并称；每个 ≤10 字；查不到写 `[]` |
| `timeline` | object[] | 0–20 条；每条只有 `year` 和 `event`；`year` 为整数或 `null`；`event` ≤15 字；按时间排序 |
| `intro` | string | 1–150 字；现代汉语；事实性小传；不能为空；不能写套话；不能把整段古籍原文复制进来 |
| `confidence` | object | 固定 10 个键；每个 0–1；未知写 0.0；不要多键少键 |

作者 `confidence` 固定键：

```text
birth, death, birth_place, aliases, gender, roles, style_tags, cliques, timeline, intro
```

补充规则：

- 生卒年有争议时，选学界较通行的说法，并在证据里写另一种说法和理由；置信度不要给满。
- 只有“约”“前后”这类模糊说法时，不要硬填精确年份；可以填 `null`，在证据里说明。
- `timeline` 不要为了凑数写“出生”“去世”以外的空泛事件；宁可少写。
- `intro` 建议结构：时代/身份 + 生卒/籍贯 + 仕履/交游/风格 + 代表作/地位。没有的项不要编。
- 匿名作者（无名氏、佚名、不详）：`gender` 用 `不详`，`aliases` 为空，`roles` 按实际文本判断，`intro` 说明“作者不详，作品见于……”，不要对应到具体人物。
- 帝王、僧人、道士、女性词人等身份，用 `roles` 和 `gender` 表达，不要用 `style_tags` 代替。

### 6.2 诗作字段

| 字段 | 类型 | 规则 |
|---|---|---|
| `content_kind` | enum | 只能取 `诗`、`词`、`曲`、`赋`、`文`、`经典`、`蒙学`、`其他`；按实际文体判断，不照抄源库 `type` |
| `themes` | string[] | 0–4 个；只能取 24 个主题词 |
| `seasons` | string[] | 0–2 个；只能取 `春`、`夏`、`秋`、`冬` |
| `festivals` | string[] | 0–2 个；只能取 9 个节令词 |
| `emotions` | string[] | 0–3 个；只能取 10 个情感词 |
| `imagery` | string[] | 0–6 个；A 栏，受控，只能取 `spec/vocab.json` 里的 103 个意象词 |
| `imagery_free` | string[] | 可选；0–6 个；B 栏，**不受词表约束**，但每项 1–4 字且必须是原文连续子串，不得与 `imagery` 重复 |
| `translation` | string[] | 与原文逐行对应；非空条数等于原文非空行数；**每条都必须非空**（虚词也要给直译）；忠实、通顺、不扩写剧情 |
| `notes` | object[] | 0–5 条；每条 `{term, type, gloss}`；`term` ≤12 字且是原文子串，**可取自标题**（人名、地名、篇名）；`type` 取 5 类；`gloss` ≤40 字 |
| `appreciation` | string | 1–200 字；2–4 句；讲主旨、手法、背景；不能只复述译文 |
| `famous_lines` | object[] | 0–2 条；每条 `{text, meaning}`；`text` 必须是原文连续子串；`meaning` ≤60 字；只收真正流传的名句 |
| `difficulty` | integer | 1–5；1 浅显，2 常见，3 中等，4 典故多/篇幅长，5 生僻字多/理解门槛高 |
| `rare_chars` | object[] | 0–10 条；每条 `{char, pinyin, gloss}`；`char` 必须在原文中出现；拼音带声调；`gloss` ≤20 字 |
| `allusions` | object[] | 每条 `{text, source, note}`；`text` 是原文子串；`source` 是可核验的出处；`note` ≤60 字；普通词语不算典故 |
| `creation` | object | 7 个固定键；见下 |
| `word_tune` | string/null | 词、曲填词牌/曲牌；诗、文、赋等填 `null` |
| `confidence` | object | 固定 13 个键；每个 0–1；未知写 0.0 |

诗作 `confidence` 固定键：

```text
themes, seasons, festivals, emotions, translation, notes, appreciation,
famous_lines, difficulty, rare_chars, allusions, imagery, creation
```

`creation` 固定键：

```json
{
  "year": null,
  "year_label": null,
  "place": null,
  "place_present": null,
  "occasion": null,
  "basis": "不可考",
  "confidence": 0.0
}
```

- `year`：创作年份，整数或 `null`；
- `year_label`：年号纪年，如“元丰五年”，查不到用 `null`；
- `place`：古地名；
- `place_present`：今地名；
- `occasion`：创作缘起，如“贬谪途中”“送友人赴任”；
- `basis`：只能取 `编年考证`、`学界共识`、`合理推断`、`不可考`、`无`；
- `confidence`：0–1 或 `null`。

规则：

- `basis=不可考` 时，`year`、`year_label`、`place`、`place_present`、`occasion` 应为 `null`，`confidence` 为 0.0；
- 只有文本内证或可靠编年资料才用 `编年考证`；
- 只有学界较一致的说法才用 `学界共识`；
- 根据作者行迹、题材、交游推断的，用 `合理推断`，置信度不要高；
- 不要把“可能是某年”写成确定年份。

### 6.3 受控词表

**主题 `themes`（最多 4 个）**

```text
山水田园、边塞、送别、思乡、友情、爱情、闺怨、悼亡、咏史怀古、
咏物言志、人生哲理、豪情壮志、爱国、羁旅、讽喻、题画、游仙、宫怨、
闲适、饮酒、读书、节令、隐逸、民生
```

**季节 `seasons`（最多 2 个）**

```text
春、夏、秋、冬
```

**节令 `festivals`（最多 2 个）**

```text
元宵、寒食、清明、端午、七夕、中秋、重阳、除夕、上巳
```

**情感 `emotions`（最多 3 个）**

```text
豪放、婉约、哀愁、闲适、旷达、愤懑、思慕、孤寂、喜悦、悲慨
```

**意象 `imagery`（A 栏，最多 6 个，受控）**

词表单一事实源在 `spec/vocab.json` 的 `imagery`（103 项），摘录：

```text
月、风、雨、雪、花、草、柳、梅、兰、竹、菊、荷、桃、杏、雁、莺、鸟、蝉、猿、
山、水、江、河、湖、海、云、烟、酒、舟、楼、关、塞、灯、钟、日、星、松、枫、
苔、蓬、萍、桂、桐、鱼、蝶、燕、鸦、鹤、马、笛、琴、剑、烛、帘、窗、扇、杯、
棹、箫、砧、桥、亭、阁、台、城、门、岸、洲、渡、陌、径、浦、村、寺、露、霜、
霞、雾、潮、泉、溪、莲、鸥、镜、菱、蓼、荻、芦、鸿、鹭、鹂、鹃、钗、簪、钿、
帕、衾、枕、簟、席、炉、鼎
```

**意象 `imagery_free`（B 栏，最多 6 个，自由）**

不在上表里的原文意象放这里，例如「玉阶」「珠帘」「画檐」这类。硬约束只有三条：
每项 1–4 字、必须是原文连续子串、不得与 `imagery` 重复。没有就留空数组或省略该键。
同一自由意象在语料里反复出现时，由人工晋升进 `spec/vocab.json`。

**身份 `roles`（最多 3 个）**

```text
诗人、词人、曲家、僧人、道士、帝王、将相、隐士、其他
```

**风格 `style_tags`（最多 4 个）**

```text
豪放、婉约、浪漫、现实、山水田园、边塞、隐逸、宫廷、悼亡、爱国、清新、沉郁
```

**注释类型 `notes[].type`**

```text
词、人名、地名、制度、名物
```

**文体 `content_kind`**

```text
诗、词、曲、赋、文、经典、蒙学、其他
```

**创作依据 `creation.basis`**

```text
编年考证、学界共识、合理推断、不可考、无
```

**性别 `gender`**

```text
男、女、不详
```

### 6.4 文体判断

- `诗`：五言/七言古近体、乐府、诗经、楚辞等韵文；
- `词`：有词牌、长短句；
- `曲`：元曲、散曲、小令；
- `赋`：铺陈体物、设问对答、韵散结合；
- `文`：序、跋、记、书、论、铭、祭文、清言、格言等；
- `经典`：经部或经典注疏文本；
- `蒙学`：三字经、百家姓、千字文、弟子规等；
- `其他`：无法归入以上类别，或文本残缺、性质不明。

注意：

- 源库 `type` 只是提示，不能直接抄；
- `type_id=99` 的 93,527 条必须逐条判断；
- 非诗文本仍然要产出标注，但 `game_eligible=false`；
- 残句、逸句、题下注：按实际文体填 `content_kind`，`game_eligible=false`，`eligibility.reason` 写“残句/非完整诗篇”；
- 《诗经》《楚辞》按“诗”处理；如果条目是序、注、解题，按实际文体处理。

### 6.5 注释、名句、典故、生僻字

- `notes[].term` 必须是原文中连续出现的词，可落在标题（人名、地名、篇名）或正文行上；不能自己概括；
- 人名、地名、制度、名物优先做注；普通常用词不注；
- 典故不要和普通注释混在一起；有出处、有寓意、有原文对应才进 `allusions`；
- `famous_lines[].text` 必须是原文连续子串；跨行名句可以包含换行，但不能改字；
- `rare_chars[].char` 必须是原文单字；拼音带声调；解释简短；
- 所有数组宁少勿滥，不要为了“看起来丰富”硬凑。

---

## 7. 联网核验规则

### 7.1 来源优先级

1. **原始文献/权威数据库**：中华书局/上海古籍等整理本、全唐诗、全宋诗、全宋词、中国历代人物传记资料库（CBDB）、古籍影印/点校本；
2. **学术机构/出版社/公共文化机构**：高校数据库、博物馆、图书馆、诗词学会等；
3. **可靠百科**：可作为检索入口，但争议性生卒年、籍贯、仕履不能只靠百科；
4. **普通网页**：只能辅助，不能作为唯一依据。

### 7.2 作者事实

- 生卒年：优先采用学界通行说法；有异说时在证据里写清；
- 籍贯：区分“祖籍/郡望/出生地/占籍”，字段填最常用说法，证据里说明差异；
- 字号：常见字、号优先；谥号、别称放 `aliases`；
- 仕履：只写有明确记载的官职、贬谪、出使、隐居等；
- 交游：只写有诗文或史料佐证的关系，不要凭“都是诗人”就写朋友；
- 流派：有明确并称/诗派/词派才写，如“江西诗派”“苏门四学士”；
- 小传：不超过 150 字，不能写成百度百科式长文。

### 7.3 译文

- 译文依据原文，不需要网页来源；
- 逐行对应，不增删情节；
- 可以意译，但不能改变原意；
- 典故、人名、地名在译文中用通行译名；
- 如果原文残缺/难解，译文可以保守，不要编故事；
- 译文证据可以用 `source_text`，`excerpt` 填对应原文行。

### 7.4 典故

- 必须能在原文中找到对应文字；
- 必须能说出出处（书名、篇名、人物、事件）；
- 必须解释在本诗中的用意；
- 查不到出处就不要标典故；
- 不要把普通比喻、常用词、地名当成典故。

### 7.5 创作背景

- 有明确编年/序跋/史料才写具体年份和地点；
- 只有文本内证时，用“合理推断”，置信度低；
- 无法判断时用 `basis=不可考`，字段留空；
- 不要把“可能写于某地”写成确定事实。

### 7.6 来源写法

- URL 必须完整、可访问，不用短链、不用猜测路径；
- 网页来源写标题、URL、摘录、访问日期；
- 古籍来源写书名、卷次/篇名、版本（如有）；
- 数据库来源写库名、条目 ID/链接；
- 原文来源写 `poem:<id>` 或原文行号；
- 不允许编造书名、卷次、页码、URL；
- 不允许把“百度百科”作为争议性生卒年的唯一来源；
- 同一事实有冲突时，记录两种说法，说明取舍理由，不要静默覆盖。

---

## 8. 质量自检

交付前逐条检查：

1. **JSON 可解析**：每行一个对象；无围栏、无注释、无尾逗号；UTF-8 无 BOM。
2. **Schema 通过**：必填键齐全；无多余键；枚举合法；类型正确。
3. **译文对齐**：非空译文数 = 非空原文行数；数组顺序一致。
4. **长度限制**：`intro` ≤150；`appreciation` ≤200；`notes[].term` ≤12；`notes[].gloss` ≤40；`famous_lines[].meaning` ≤60；`allusions[].note` ≤60；`rare_chars[].gloss` ≤20。
5. **子串检查**：`notes[].term` 能落在标题或正文；`famous_lines[].text`、`allusions[].text`、`rare_chars[].char` 都能在正文中找到。
6. **年份自洽**：`birth_year < death_year`；寿命合理；`creation.year` 不早于作者出生、不晚于作者去世太多；有矛盾就改空或降置信度。
7. **创作依据自洽**：`basis=不可考` 时相关字段为空；`basis=编年考证` 时必须有明确证据。
8. **置信度**：未知字段 0.0；有强证据才 0.9+；推断 0.5–0.7；不要全填 1.0。
9. **证据覆盖**：作者关键/有争议事实有来源；诗作典故/背景有来源；译文可用原文作依据。
10. **无编造**：随机抽查 URL、书名、生卒年；发现编造立即回改，不能只记录。
11. **文体一致**：`content_kind` 与 `eligibility.game_eligible` 一致；非诗不能标可玩。
12. **失败记录**：不能完成的任务写 `ok=false` 和原因，不能输出空对象冒充成功。

### 8.1 什么情况算失败

- 输入缺少正文、作者 ID 或必要字段，无法标注；
- 文本严重乱码/截断，无法可靠翻译；
- 任务超出约定范围；
- 用户明确要求暂停。

### 8.2 什么情况不算失败

- 查不到生卒年：输出最小事实记录，字段留空，置信度 0，`ok=true`；
- 冷门作者资料少：写短小传，不要编；
- 诗作没有典故：`allusions=[]`，不是失败；
- 非诗文本：正常标注，`game_eligible=false`，不是失败。

---

## 9. 分批执行流程

1. **确认输入**：从 `source-v1` Release 下载并校验原始库快照，生成自己的 `input/manifest.json`；确认批次范围。不要使用他人预拆的 JSONL。
2. **确认范围**：例如“作者 id 1–500”“诗作 id 1–1000”；不要擅自扩大或缩小。
3. **排序**：
   - 作者：按存诗量降序，再按 id；
   - 诗作：按作者顺序/诗作 id，或用户提供的热度排序；
   - 非诗文本单独一批，避免和名篇混在一起。
   - 试点批次可以使用其他顺序（例如按 id 升序），但必须在批次 manifest 记录 `order`；后续恢复默认排序时按 `task_id` 跳过已完成记录，不要重跑。
4. **分批**：首轮每批 100–200 条；稳定并经用户确认后可提高到 500–1,000 条；输出独立文件；不要一个响应塞几万条。
5. **处理**：逐条检索、标注、自检、写 JSONL。可以写一次性批处理脚本；不得修改项目代码或数据库。
6. **证据**：与数据同步产出，按 `task_id` 对齐。
7. **manifest**：每批更新数量、哈希、覆盖率、失败清单。
8. **断点**：记录已完成 `task_id` 和下一游标；中断后从游标继续。
9. **交付**：把目录/文件交给用户；如果只能聊天，分批粘贴，并在每批开头写清批次范围和条数。
10. **复核**：用户可抽检；发现错误按证据回改，不要只解释。

如果用户只给了本文件、没有给数据：**先停下来要数据**。不要用模型记忆生成 13,577 位作者。

---

## 10. 禁止事项

- 禁止编造生卒年、籍贯、字号、仕履、交游、流派；
- 禁止编造典故、出处、书名、卷次、页码、URL；
- 禁止把普通词语标成典故；
- 禁止改写、删减、合并、拆分原文；
- 禁止把非诗文本标成“诗”来凑游戏题库；
- 禁止给匿名作者硬配一个具体人物；
- 禁止把同名异人合并成一个人；
- 禁止在 `output` 里增加 schema 之外的键；
- 禁止用 Markdown 围栏包 JSON；
- 禁止输出空 `intro`、空 `appreciation`、空 `translation` 来冒充成功；
- 禁止修改 `poetry.db`、`annotator.db` 或项目代码；
- 禁止把本地小传原文整段复制进 `intro`；
- 禁止用“据记载”“网上说”“一般认为”代替可核验来源；
- 禁止把置信度全部填 1.0；
- 禁止静默丢弃失败任务。

---

## 11. 示例

> 以下示例只示结构。真实任务必须检索；示例中的空值不代表可以照抄。

### 11.1 作者最小记录

```json
{
  "task_id": "author:1",
  "domain": "author",
  "source_id": 1,
  "stable_key": "author:张茂先|6",
  "source_sha256": null,
  "ok": true,
  "output": {
    "birth_year": null,
    "death_year": null,
    "birth_place": null,
    "aliases": [],
    "gender": "不详",
    "roles": [],
    "style_tags": [],
    "cliques": [],
    "timeline": [],
    "intro": "生卒年、籍贯待考。",
    "confidence": {
      "birth": 0.0,
      "death": 0.0,
      "birth_place": 0.0,
      "aliases": 0.0,
      "gender": 0.0,
      "roles": 0.0,
      "style_tags": 0.0,
      "cliques": 0.0,
      "timeline": 0.0,
      "intro": 0.0
    }
  },
  "error": null,
  "agent": {
    "name": "<Agent 名称>",
    "model": "<模型名称>",
    "run_id": "<本次运行 ID>"
  },
  "created_at": "2026-12-08T12:00:00+08:00"
}
```

### 11.2 诗作最小记录

```json
{
  "task_id": "poem:123",
  "domain": "poem",
  "source_id": 123,
  "stable_key": "<content_hash 或正文 SHA-256>",
  "source_sha256": null,
  "ok": true,
  "output": {
    "content_kind": "其他",
    "themes": [],
    "seasons": [],
    "festivals": [],
    "emotions": [],
    "imagery": [],
    "translation": ["<第一联译文>"],
    "notes": [],
    "appreciation": "<基于原文的简短说明>",
    "famous_lines": [],
    "difficulty": 1,
    "rare_chars": [],
    "allusions": [],
    "creation": {
      "year": null,
      "year_label": null,
      "place": null,
      "place_present": null,
      "occasion": null,
      "basis": "不可考",
      "confidence": 0.0
    },
    "word_tune": null,
    "confidence": {
      "themes": 0.0,
      "seasons": 0.0,
      "festivals": 0.0,
      "emotions": 0.0,
      "translation": 0.0,
      "notes": 0.0,
      "appreciation": 0.0,
      "famous_lines": 0.0,
      "difficulty": 0.0,
      "rare_chars": 0.0,
      "allusions": 0.0,
      "imagery": 0.0,
      "creation": 0.0
    }
  },
  "error": null,
  "agent": {
    "name": "<Agent 名称>",
    "model": "<模型名称>",
    "run_id": "<本次运行 ID>"
  },
  "created_at": "2026-12-08T12:00:00+08:00"
}
```

### 11.3 证据记录

```json
{
  "task_id": "author:1",
  "evidence": {
    "birth_year": [
      {
        "field": "/birth_year",
        "claim": "生年待考。",
        "basis": "不可考",
        "confidence": 0.0,
        "sources": []
      }
    ],
    "intro": [
      {
        "field": "/intro",
        "claim": "作者生平资料不足，仅能确认姓名与源库朝代标签。",
        "basis": "合理推断",
        "confidence": 0.3,
        "sources": [
          {
            "type": "database",
            "ref": "poetry.db authors_zh_hans id=1",
            "title": "源库作者记录",
            "excerpt": "name=张茂先, dynasty=唐",
            "retrieved_at": "2026-12-08"
          }
        ]
      }
    ]
  }
}
```

### 11.4 manifest 示例

```json
{
  "project": "tianci-poetry",
  "contract": "cloud-brief-v1",
  "created_at": "2026-12-08T12:00:00+08:00",
  "agent": {
    "name": "<Agent 名称>",
    "model": "<模型名称>",
    "run_id": "<本次运行 ID>"
  },
  "source": {
    "release": "source-v1",
    "poetry_sha256": "<64位小写十六进制>",
    "annotator_sha256": "<64位小写十六进制>",
    "authors": 13577,
    "poems": 371313,
    "author_context_nonempty": 11288
  },
  "batches": [
    {
      "domain": "author",
      "range": [1, 500],
      "file": "batch_0001/authors.jsonl",
      "count": 500,
      "sha256": "<64位小写十六进制>"
    }
  ],
  "coverage": {
    "authors": {
      "requested": 500,
      "ok": 448,
      "failed": 52
    },
    "poems": {
      "requested": 0,
      "ok": 0,
      "failed": 0
    }
  },
  "failed": [
    {
      "task_id": "author:123",
      "reason": "输入缺少正文/作者信息，无法标注"
    }
  ]
}
```

---

## 12. 交付前最后检查

- [ ] 目录里没有源数据库副本、密钥、日志；
- [ ] 没有修改 `poetry.db` / `annotator.db`；
- [ ] 每个批次有独立 JSONL；
- [ ] 每个 JSONL 可逐行解析；
- [ ] `task_id` 无重复；
- [ ] `ok=false` 的记录有原因；
- [ ] manifest 的 `count` 与实际行数一致；
- [ ] `sha256` 完整、正确；
- [ ] 随机抽 10 条作者、10 条诗作复核；
- [ ] 随机抽 5 个 URL 实际打开；
- [ ] 检查 5 条译文是否逐行对应；
- [ ] 检查 5 条典故出处是否真实；
- [ ] 检查匿名作者没有被写成具体人物；
- [ ] 检查非诗文本没有标成可玩；
- [ ] 最终回复用户：交付了什么、覆盖多少、失败多少、下一步建议。

---

## 附录 A：作者 JSON Schema（原样）

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "birth_year", "death_year", "birth_place", "aliases", "gender",
    "roles", "style_tags", "cliques", "timeline", "intro", "confidence"
  ],
  "properties": {
    "birth_year": { "type": ["integer", "null"] },
    "death_year": { "type": ["integer", "null"] },
    "birth_place": { "type": ["string", "null"] },
    "aliases": { "type": "array", "items": { "type": "string" } },
    "gender": { "enum": ["男", "女", "不详"] },
    "roles": { "type": "array", "items": { "type": "string" } },
    "style_tags": { "type": "array", "items": { "type": "string" } },
    "cliques": { "type": "array", "items": { "type": "string" } },
    "timeline": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["year", "event"],
        "properties": {
          "year": { "type": ["integer", "null"] },
          "event": { "type": "string" }
        }
      }
    },
    "intro": { "type": "string", "maxLength": 150 },
    "confidence": {
      "type": "object",
      "additionalProperties": { "type": "number", "minimum": 0, "maximum": 1 }
    }
  }
}
```

## 附录 B：诗作 JSON Schema（原样）

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "content_kind", "themes", "seasons", "festivals", "emotions", "imagery",
    "translation", "notes", "appreciation", "famous_lines", "difficulty",
    "rare_chars", "allusions", "creation", "word_tune", "confidence"
  ],
  "properties": {
    "content_kind": { "enum": ["诗", "词", "曲", "赋", "文", "经典", "蒙学", "其他"] },
    "themes": { "type": "array", "items": { "type": "string" } },
    "seasons": { "type": "array", "items": { "type": "string" } },
    "festivals": { "type": "array", "items": { "type": "string" } },
    "emotions": { "type": "array", "items": { "type": "string" } },
    "imagery": { "type": "array", "items": { "type": "string" } },
    "imagery_free": { "type": "array", "items": { "type": "string" } },
    "translation": { "type": "array", "items": { "type": "string" } },
    "notes": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["term", "type", "gloss"],
        "properties": {
          "term": { "type": "string", "maxLength": 12 },
          "type": { "enum": ["词", "人名", "地名", "制度", "名物"] },
          "gloss": { "type": "string", "maxLength": 40 }
        }
      }
    },
    "appreciation": { "type": "string", "maxLength": 200 },
    "famous_lines": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["text", "meaning"],
        "properties": {
          "text": { "type": "string" },
          "meaning": { "type": "string" }
        }
      }
    },
    "difficulty": { "type": "integer", "minimum": 1, "maximum": 5 },
    "rare_chars": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["char", "pinyin", "gloss"],
        "properties": {
          "char": { "type": "string" },
          "pinyin": { "type": "string" },
          "gloss": { "type": "string" }
        }
      }
    },
    "allusions": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["text", "source", "note"],
        "properties": {
          "text": { "type": "string" },
          "source": { "type": "string" },
          "note": { "type": "string" }
        }
      }
    },
    "creation": {
      "type": "object",
      "additionalProperties": false,
      "required": ["year", "year_label", "place", "place_present", "occasion", "basis", "confidence"],
      "properties": {
        "year": { "type": ["integer", "null"] },
        "year_label": { "type": ["string", "null"] },
        "place": { "type": ["string", "null"] },
        "place_present": { "type": ["string", "null"] },
        "occasion": { "type": ["string", "null"] },
        "basis": { "enum": ["编年考证", "学界共识", "合理推断", "不可考", "无"] },
        "confidence": { "type": ["number", "null"], "minimum": 0, "maximum": 1 }
      }
    },
    "word_tune": { "type": ["string", "null"] },
    "confidence": {
      "type": "object",
      "additionalProperties": { "type": "number", "minimum": 0, "maximum": 1 }
    }
  }
}
```
