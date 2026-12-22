#!/usr/bin/env python3
"""Annotate poem rows (domain=poem) for TianCiDB, one resumable batch at a time.

Same gateway / envelope / evidence contract as annotate_authors.py; cursor is the
poem id order, stored in checkpoint.json as next_poem_rank (+ next_poem_id).

Usage:
  python3 tools/annotate_poems.py --batch 30 --rank-window 0:500 --workers 4
  python3 tools/annotate_poems.py --batch 30 --no-global-state --output-root /tmp/x

Policy: prose/verse longer than --max-lines (default 40 non-blank lines) is not
sent to the model; it is appended to output/poems/manual_queue.jsonl and the
cursor advances past it (the WPF tool's long_text_needs_manual path).
"""
import argparse
import gzip
import json
import os
import re
import sys
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import validate_output as V  # noqa: E402
from annotate_authors import (  # noqa: E402
    AGENT, KEY_FILE, MAIN_SYNC, MAX_TOKENS, MODEL_ID, MODEL_SLUG,
    REASONING_EFFORT, Gateway, extract_json, now_iso, sha256_file,
)

BATCH_SIZE = int(os.environ.get("TC_POEM_BATCH_SIZE", "500"))
PROMPT_VERSION = "poem-v6"  # v1=000030-000045；v2 修 notes 证据与 evidence basis 矛盾；
# v3 按数组元素计行+逐行原文提示+失败审计；v4 拆 A/B 意象（imagery_free 不受词表约束）；
# v5 还原元曲 title 里的正文段（牌名・正文）+notes.term 允许取自标题+translation 空项提示；
# v6 定义「原文」= 原文行清单（不含标题本身），仅 notes.term 可取标题；rare_chars 明确不得取标题
MAX_LINES = int(os.environ.get("TC_POEM_MAX_LINES", "40"))
N_NOTES, N_FAMOUS, N_ALLUSIONS, N_RARE = 12, 5, 5, 8
REQUEST_TIMEOUT = int(os.environ.get("TC_POEM_TIMEOUT", "90"))
MAX_ATTEMPTS = int(os.environ.get("TC_POEM_ATTEMPTS", "3"))

VOCAB = lambda s: "、".join(sorted(s))  # noqa: E731

SYSTEM = f"""你是古籍诗词数据标注员，为「天赐诗游」项目补全诗作标注。只输出一个 JSON 对象。

输出格式（键必须恰好是两个）：
{{"output": {{...}}, "evidence": {{...}}}}

output 必须包含 16 个必备键 + 1 个可选键 imagery_free：
content_kind, themes, seasons, festivals, emotions, imagery, [imagery_free], translation,
notes, appreciation, famous_lines, difficulty, rare_chars, allusions, creation, word_tune,
confidence

字段规则：
- 本提示中的「原文」一律指原文行清单（content 数组，以及元曲 title 里已还原的正文段），
  不含标题本身；唯一例外是 notes[].term 可取自标题（见 notes 条）。
- content_kind：只能取 {VOCAB(V.CONTENT_KINDS)}。按原文实际文体判断；赋、文、蒙学韵文、
  清言不要硬标成 诗。
- themes：0–4 项，只能取 {VOCAB(V.THEMES)}。
- seasons：0–2 项，只能取 {VOCAB(V.SEASONS)}；原文没有季节线索就留空数组。
- festivals：0–2 项，只能取 {VOCAB(V.FESTIVALS)}；没有就留空。
- emotions：0–3 项，只能取 {VOCAB(V.EMOTIONS)}。
- imagery（A 项，受控）：0–6 项，只能取 {VOCAB(V.IMAGERY)}，只列原文确实出现的意象字词。
  先把能对上表的意象放这里；超过 6 项只留最突出的 6 个。
- imagery_free（B 项，**不受词表约束**）：0–6 项，放 imagery 装不下的原文意象（表外的花木、
  禽鸟、器物、天象等），每项 **1–4 字**、**必须是原文连续子串**、**不得与 imagery 重复**；
  表外不等于可编造，原文没有的字不许写。没有就写 [] 或省略该键。
- translation：**逐行译文**，必须与原文非空行**一一对应、条数完全相同**：原文有几个非空行
  就输出几条，顺序一致，不得合并、不得拆分、不得增删；每行一条现代汉语白话译文，
  非诗文本也照原文行切分。译文只解释字面意思，不加赏析。
  行由输入 content 数组决定：**数组一个元素就是一行**，条数必须等于元素个数，不是句数。
  元曲的正文前段在数据源里写进了 title，「・」之后的部分已还原到 content 前几行，
  以「原文行清单」为准；清单里有几行就译几行，**每一行都必须有非空译文**。
  词里常见「别驾公馀无个事，得将诗酒与栽培。」这样用「，」把上下两个分句并在同一元素里，
  它仍然只算**一行**，只能给一条译文；看到 5 个元素就只准输出 5 条，绝不按「，」「；」「、」
  再拆成两条，也不要把两行并成一条。
- notes：0–{N_NOTES} 项，每项恰好 {{"term","type","gloss"}}；term 必须**逐字摘自原文**
  （≤12 字），可以取自标题（人名、地名、篇名，如「宋之悌」「北固」「卷阿」）或正文行，
  其余字段仍须取自正文行；type 只能取 {VOCAB(V.NOTE_TYPES)}，gloss ≤40 字。只注典故、
  难词、人名、地名、制度、名物，不注常用字词。
- appreciation：80–150 字（硬上限 200 字，超过即作废），现代汉语赏析，讲清楚写了什么、
  怎么写的、好在哪里；不空话、不复述译文。
- famous_lines：0–{N_FAMOUS} 项，每项恰好 {{"text","meaning"}}；text 必须**逐字摘自原文**
  （一整句或一个完整分句），meaning ≤60 字说明妙处。没有公认名句就留空数组。
- difficulty：1–5 的整数（1 最浅显，5 最难），按用典密度、生僻字、句法难度判断。
- rare_chars：0–{N_RARE} 项，每项恰好 {{"char","pinyin","gloss"}}；char 必须是原文行清单中
  出现的**单个**生僻字（不得取标题；只在标题里的字不列），pinyin 给拼音（可带声调），
  gloss ≤20 字。common 字不要列。
  这一项的证据最容易被漏：**每个 rare_chars 条目在 evidence 里都要有一条 /rare_chars/N**，
  basis=原文 且 sources 给 source_text，列了几条就要几条证据。
- allusions：0–{N_ALLUSIONS} 项，每项恰好 {{"text","source","note"}}；text 必须**逐字摘自
  原文**，source 写典故出处（如《史记·项羽本纪》），note ≤60 字解释。原文无典就留空数组。
- creation：恰好 7 个键 year, year_label, place, place_present, occasion, basis, confidence。
  year 为公元纪年整数或 null；year_label 为原文/史料中的纪年说法或 null；place 为写作地
  古地名或 null；place_present 为今地或 null；occasion 为写作缘由（≤30 字）或 null；
  basis 只能取 {VOCAB(V.BASES)}；confidence 为 0–1。
  **basis="不可考" 时 year/year_label/place/place_present/occasion 必须全为 null，
  confidence 必须为 0**。查不到就用 不可考，这是合格输出。
- word_tune：词牌名（如"水调歌头"）或 null；只有 content_kind=词 时才填。
- confidence：恰好 13 个键 themes, seasons, festivals, emotions, translation, notes,
  appreciation, famous_lines, difficulty, rare_chars, allusions, imagery, creation，
  每个 0–1。字段留空时对应 confidence 填 0.0。

evidence：为"非显然的事实"逐项给证据，一律用 JSON Pointer 指到具体项（不是只给一两个字段组）。
必给，缺一项即整条不合格：
- allusions 每一条：/allusions/0、/allusions/1 …（basis=史料 或 学界共识，sources 必须写书名/篇名）
- famous_lines 每一条：/famous_lines/0 …（basis=学界共识 或 史料，sources 写收录该句的选本/辞典）
- rare_chars 每一条：/rare_chars/0 …（basis=原文，sources 用 source_text，claim 写读音与义）
- notes 每一条的释义：/notes/0/gloss、/notes/1/gloss …（basis=史料 + sources 写字书/辞书/笺注；
  basis=原文 表示只是字面直解，同样要给 source_text 出处，**不能留空**）
- creation：/creation（basis=不可考 时 sources 留空；basis=编年考证/学界共识/合理推断 时必须给 book 或 database 出处）
必给，整个字段组一条即可：
/content_kind（文体判断依据：句式、字数、用韵）、/themes、/imagery、/difficulty、/translation、/appreciation
可选：/emotions、/seasons、/festivals、/word_tune（没有把握就不写）
每条格式：
{{"field": "/notes/0/gloss", "claim": "「玉珥」指剑柄上的玉饰", "basis": "史料",
  "confidence": 0.8, "sources": [{{"type": "book", "ref": "《楚辞章句》"}}]}}
basis 只能取 原文 / 史料 / 学界共识 / 合理推断 / 不可考。
basis 为 史料 / 学界共识 / 原文 时必须给 sources（含 type+ref）；否则 sources 留空数组 []，
confidence 不超过 0.7。type 只能取 web / book / database / source_text / other。

注意：evidence 里的 basis 与 output.creation.basis 不是同一套词表。evidence 里给 /creation 的
那条，basis 只能写 史料 / 学界共识 / 合理推断 / 不可考（是「编年考证」就写 史料 或 学界共识），
不能写 编年考证 或 无。evidence 里不要出现空数组字段——某个字段没有证据就整个键不写。

硬性要求：
1. 严禁编造典故出处、地名、系年、名句；查不到就留空 / basis=不可考。
2. 不重写、不改写、不校勘原文正文；translation 只做逐行对译。
3. 原文标题可能为空、作者可能是佚名/无名氏，照常标注，不要因此拒答。
4. 只输出 JSON，不要 Markdown 围栏，不要任何解释文字。
5. 数组项数、字数上限是硬校验，超一项/超一字都会整条作废。"""

FEWSHOT = """示例（结构参考，不要照抄内容）：
{"output":{"content_kind":"诗","themes":["思乡"],"seasons":["秋"],"festivals":[],"emotions":["孤寂"],"imagery":["月","雁"],"imagery_free":["月光"],"translation":["床前明月光","疑是地上霜"],"notes":[{"term":"疑是","type":"词","gloss":"好像是"}],"appreciation":"以月光起笔，用霜的错觉写秋夜清冷，再由静景转入动作，把思乡落到举头低头之间，语言浅白而余味悠长。","famous_lines":[{"text":"举头望明月","meaning":"抬头见月，乡思顿起"}],"difficulty":1,"rare_chars":[],"allusions":[],"creation":{"year":null,"year_label":null,"place":null,"place_present":null,"occasion":null,"basis":"不可考","confidence":0},"word_tune":null,"confidence":{"themes":0.7,"seasons":0.6,"festivals":0.0,"emotions":0.6,"translation":0.9,"notes":0.6,"appreciation":0.8,"famous_lines":0.9,"difficulty":0.8,"rare_chars":0.0,"allusions":0.0,"imagery":0.8,"creation":0}},"evidence":{"content_kind":[{"field":"/content_kind","claim":"五言绝句，四句二十字，偶句押韵","basis":"原文","confidence":0.9,"sources":[{"type":"source_text","ref":"poems_zh_hans.id=1"}]}],"themes":[{"field":"/themes","claim":"由望月思乡落到故乡之思","basis":"原文","confidence":0.8,"sources":[{"type":"source_text","ref":"poems_zh_hans.id=1"}]}],"imagery":[{"field":"/imagery","claim":"原文实写月光与疑霜","basis":"原文","confidence":0.8,"sources":[{"type":"source_text","ref":"poems_zh_hans.id=1"}]}],"translation":[{"field":"/translation","claim":"逐行对译，四句对应四条","basis":"原文","confidence":0.9,"sources":[{"type":"source_text","ref":"poems_zh_hans.id=1"}]}],"notes":[{"field":"/notes/0/gloss","claim":"「疑是」为「好像是」之意","basis":"原文","confidence":0.8,"sources":[{"type":"source_text","ref":"poems_zh_hans.id=1"}]}],"famous_lines":[{"field":"/famous_lines/0","claim":"举头望明月为历代选本必收名句","basis":"学界共识","confidence":0.6,"sources":[{"type":"book","ref":"《唐诗三百首》"}]}],"creation":[{"field":"/creation","claim":"作者行迹无确证系年","basis":"不可考","confidence":0,"sources":[]}]}}"""


def load_poems(path):
    rows = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def author_intros():
    """author_id -> intro, from (a) author shard context, (b) author annotations."""
    out = {}
    apath = os.path.join(ROOT, "input/data/authors.jsonl.gz")
    if os.path.exists(apath):
        with gzip.open(apath, "rt", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                a = json.loads(line)
                if a.get("author_description"):
                    out[a["source_id"]] = a["author_description"]
    bdir = os.path.join(ROOT, "output", "batches")
    if os.path.isdir(bdir):
        for name in sorted(os.listdir(bdir)):
            if not (name.startswith("batch-") and name.endswith(".jsonl.gz")):
                continue
            try:
                with gzip.open(os.path.join(bdir, name), "rt", encoding="utf-8") as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        r = json.loads(line)
                        if r.get("domain") != "author" or not r.get("ok"):
                            continue
                        intro = (r.get("output") or {}).get("intro")
                        if intro and r["source_id"] not in out:
                            out[r["source_id"]] = intro
            except Exception:
                continue
    return out


def completed_poem_ids(out_root):
    done = set()
    bdir = os.path.join(out_root, "batches")
    if not os.path.isdir(bdir):
        return done
    for name in sorted(os.listdir(bdir)):
        if not name.endswith(".jsonl.gz"):
            continue
        try:
            with gzip.open(os.path.join(bdir, name), "rt", encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        done.add(json.loads(line)["task_id"])
        except Exception:
            continue
    return done


record_lines = V.record_lines  # 原文还原的唯一实现在 validate_output.record_lines


def build_user_prompt(rec, intro):
    src, restored = record_lines(rec)
    payload = {
        "id": rec["source_id"],
        "title": rec.get("title") or "",
        "author": rec.get("author"),
        "dynasty": rec.get("dynasty"),
        "type_name": rec.get("type_name"),
        "line_count": rec.get("line_count"),
        "content": src,
        "author_description": (rec.get("author_description") or intro or None),
    }
    listing = "\n".join(f"{i + 1}. {ln}" for i, ln in enumerate(src))
    restored_note = ("注意：该曲在数据源里把正文前段写进了 title，「・」之后的部分已还原为"
                     "content 的前几行，原文以下面的行清单为准。\n" if restored else "")
    return (f"诗作输入：\n{json.dumps(payload, ensure_ascii=False)}\n\n"
            f"{restored_note}"
            f"原文共 {len(src)} 个非空行，translation 必须正好 {len(src)} 条且逐行对应。\n"
            f"原文行清单（一行一条译文，不得合并或拆分）：\n{listing}\n\n"
            f"{FEWSHOT}\n\n"
            "请输出该诗作的 JSON（严格按上述 16 个必备键 + 可选 imagery_free，只输出 JSON）。")


EVIDENCE_STRICT = os.environ.get("TC_POEM_EVIDENCE_STRICT", "1") == "1"

_GROUP_ONLY = ("/content_kind", "/themes", "/imagery", "/difficulty",
               "/translation", "/appreciation")


def _evidence_gaps(out, ev):
    """Spec: evidence covers non-obvious facts, item by item. Return missing pointers."""
    fields = [e.get("field") for e in ev.values()
              for e in (e if isinstance(e, list) else []) if isinstance(e, dict)]
    fields = [f for f in fields if isinstance(f, str)]
    req = list(_GROUP_ONLY)
    for key in ("notes", "allusions", "famous_lines", "rare_chars"):
        items = out.get(key) or []
        for i in range(len(items)):
            req.append(f"/{key}/{i}/gloss" if key == "notes" else f"/{key}/{i}")
    req.append("/creation")
    gaps = []
    for r in req:
        if not any(f == r or f.startswith(r + "/") or r.startswith(f + "/")
                   for f in fields):
            gaps.append(r)
    return gaps


def _minimal_evidence(out, rec):
    return {"translation": [{"field": "/translation",
                             "claim": "逐行对译，条数与原文非空行一致",
                             "basis": "原文",
                             "confidence": out["confidence"].get("translation", 0.0),
                             "sources": [{"type": "source_text",
                                          "ref": f"poems_zh_hans.id={rec['source_id']}"}]}]}


def _hint_for(reason, rec=None):
    r = str(reason)
    if "translation 行数" in r:
        head = ("上一次 translation 条数与原文行数不一致。行 = 输入 content 数组的一个元素，"
                "不是句；即使一个元素里用「，」并了两句，也仍然只算一行、只给一条译文。")
        if rec is not None:
            lines, _ = record_lines(rec)
            listing = "\n".join(f"{i + 1}. {ln}" for i, ln in enumerate(lines))
            return (f"{head}原文恰好 {len(lines)} 行，translation 必须正好 {len(lines)} 条，"
                    f"按下面这个顺序一行一条：\n{listing}\n只输出完整 JSON。")
        return (head + "原文每个非空行输出恰好一条译文，顺序不变，不合并、不拆分、不增删。"
                "只输出完整 JSON。")
    if "translation 含空项" in r:
        head = ("上一次 translation 里有空字符串。每一条译文都必须有内容，"
                "哪怕原文只是虚词、语气词，也要给出对应的白话直译（可加说明性括号），"
                "不得用 \"\" 占位、不得跳过。")
        if rec is not None:
            lines, _ = record_lines(rec)
            listing = "\n".join(f"{i + 1}. {ln}" for i, ln in enumerate(lines))
            return (f"{head}原文 {len(lines)} 行，逐行给出非空译文：\n{listing}\n只输出完整 JSON。")
        return head + "只输出完整 JSON。"
    if "appreciation 超过 200" in r:
        return ("上一次 appreciation 超过 200 字硬上限。压到 80–150 字，"
                "保留核心判断，不要为凑长度加空话。只输出完整 JSON。")
    if "evidence_claims_source_but_empty" in r:
        return ("上一次 evidence 里 basis 写了 原文/史料/学界共识，但 sources 是空数组，被判无据。"
                "这三类 basis 必须给可定位来源：原文类给 "
                '{"type":"source_text","ref":"poems_zh_hans.id=<该诗 id>"}，'
                "史料/学界共识给书名篇名。只有 basis=合理推断/不可考 才允许 sources 为空。"
                "notes 的每条证据要指到 /notes/N/gloss 并同样给 source_text。只输出完整 JSON。")
    if "evidence_basis_invalid" in r:
        return ("上一次某条 evidence 的 basis 取值非法。evidence 的 basis 只有五个值："
                "原文/史料/学界共识/合理推断/不可考；不要写 creation.basis 里的 编年考证 或 无。"
                "给 /creation 那条用 史料 或 学界共识。只输出完整 JSON。")
    if "imagery_free" in r:
        return (f"上一次失败原因：{r}。imagery_free 不受词表约束，但每项必须 1–4 字、"
                "是正文行清单里的连续子串、不能与 imagery 重复、最多 6 项。"
                "标题、作者名、作者简介都不算正文；只出现在标题或作者名里的词，删掉该项。"
                "原文里没有的字不要写，宁可留空数组。只输出完整 JSON。")
    if "imagery" in r:
        return ("上一次 imagery 不合格：只能取词表内的单词（每项 1 个字/词），最多 6 项。"
                "超了就把最次要的删掉只留 6 个；词表外的意象宁可不写，不要写表外字。"
                "只输出完整 JSON。")
    if "evidence_field_empty" in r:
        return ("上一次 evidence 里有空数组字段。某个字段没有证据就整个键不要写，"
                "不要留 []；但有内容的字段（notes/allusions/famous_lines/rare_chars 的每一项）"
                "必须各有一条。只输出完整 JSON。")
    if "themes" in r:
        return (f"上一次失败原因：{r}。themes 只能取词表内的词，最多 6 个；"
                "词表里没有的写法不要造词，宁可留空数组。只输出完整 JSON。")
    if "不是原文子串" in r or "不在原文" in r:
        m = re.search(
            r"(notes\.term|famous_lines\.text|allusions\.text|rare_chars\.char)"
            r"\s*(?:不是原文子串|不在原文)[:：]\s*(.+?)\s*$", r)
        detail = ""
        if m:
            field, token = m.group(1), m.group(2)
            detail = f"上一次 {field} 写了「{token}」，"
            if rec is not None:
                title = rec.get("title") or ""
                lines, _ = record_lines(rec)
                body = "".join(lines)
                if token in title and token not in body:
                    detail += "它只出现在标题、不在正文行清单里；标题不算正文，"
                elif token not in title and token not in body:
                    detail += "它既不在标题也不在正文（可能来自作者名、曲名等元数据），"
                else:
                    detail += "它没有落在正文行清单里，"
        return (detail + "notes.term 是唯一例外，可取自标题或正文；其余字段"
                "（famous_lines.text / allusions.text / rare_chars.char / imagery_free）"
                "只能取自正文行清单，标题、作者、作者简介都不算正文。"
                "做不到就把该项连同 evidence 里对应的指针一起删掉（允许空数组）。"
                "只输出完整 JSON。")
    if "confidence" in r:
        return ("confidence 必须恰好是那 13 个键、每个 0–1；字段留空时填 0.0。"
                "creation.confidence 与 creation.basis 一起校验。只输出完整 JSON。")
    if "evidence 缺项" in r:
        return ("上一次 evidence 漏了字段。每条 allusions/famous_lines/rare_chars 都要一条，"
                "每条 notes 要一条指到 /notes/N/gloss，另外 /content_kind /themes /imagery "
                "/difficulty /translation /appreciation /creation 各一条。只输出完整 JSON。")
    if "no json object" in r or "unbalanced json" in r:
        return ("只输出裸 JSON：不要 Markdown 围栏、不要解释文字，确保花括号配对完整。")
    return f"上一次失败原因：{r}。请修正后只输出完整合法的 JSON。"


def annotate_one(gw, rec, intro, max_calls=None):
    max_calls = max_calls or MAX_ATTEMPTS
    retry_cap = max(2, max_calls - 1)  # 让 TC_POEM_ATTEMPTS 真正生效（此前固定 3 次）
    user_prompt = build_user_prompt(rec, intro)
    src, _restored = record_lines(rec)
    title = rec.get("title") or ""
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": user_prompt}]
    calls = 0
    normal_retries = 0
    last_err = None
    while calls < max_calls:
        calls += 1
        try:
            content = gw.chat(messages, timeout=REQUEST_TIMEOUT)
            obj = extract_json(content)
            if not isinstance(obj, dict) or "output" not in obj:
                raise ValueError("missing output key")
            out, ev = obj.get("output"), obj.get("evidence") or {}
            V.validate_poem_output(out, src, title=title)
            if not isinstance(ev, dict):
                raise ValueError("evidence must be object")
            kwargs = {"task_id": rec["task_id"],
                      "evidence": ev if ev else _minimal_evidence(out, rec)}
            ev_bad = V.validate_evidence(kwargs, "poem", strict=True)
            if ev_bad:
                raise ValueError(ev_bad)
            if EVIDENCE_STRICT:
                gaps = _evidence_gaps(out, ev)
                if gaps:
                    raise ValueError("evidence 缺项: " + ", ".join(gaps[:12]))
            return {"ok": True, "attempts": calls,
                    "record": {"task_id": rec["task_id"], "domain": "poem",
                               "source_id": rec["source_id"],
                               "stable_key": rec["stable_key"],
                               "source_sha256": None, "ok": True, "output": out,
                               "error": None,
                               "agent": dict(AGENT, run_id=rec["_run_id"]),
                               "created_at": now_iso()},
                    "evidence": kwargs}
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_err = f"systemic: {type(exc).__name__}: {exc}"
            time.sleep(min(2 ** (calls - 1), 8))
            continue
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            if normal_retries < retry_cap:
                normal_retries += 1
                messages = messages + [
                    {"role": "assistant", "content": "（上一次输出不合格）"},
                    {"role": "user", "content": _hint_for(last_err, rec)},
                ]
                continue
            break
    kind = "systemic" if str(last_err).startswith("systemic") else "content"
    return {"ok": False, "error": last_err or "unknown", "kind": kind, "attempts": calls}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, required=True)
    ap.add_argument("--rank-start", type=int, default=None)
    ap.add_argument("--rank-window", default=None,
                    help="half-open rank window START:END; never steps past END")
    ap.add_argument("--task-ids", default=None,
                    help="retry mode: only these poem ids (poem: prefix optional), id ascending")
    ap.add_argument("--reannotate", action="store_true",
                    help="retry mode: 允许重标已完成记录（修历史缺陷用，配合 --task-ids）")
    ap.add_argument("--no-global-state", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--input", default=os.path.join(ROOT, "input/data/poems.jsonl.gz"))
    ap.add_argument("--max-lines", type=int, default=MAX_LINES)
    ap.add_argument("--output-root", default=os.path.join(ROOT, "output/poems"))
    args = ap.parse_args()

    batch_id = f"{args.batch:06d}"
    run_id = f"batch-{batch_id}"
    out_root = args.output_root
    os.makedirs(os.path.join(out_root, "batches"), exist_ok=True)
    os.makedirs(os.path.join(out_root, "evidence"), exist_ok=True)
    partial_path = os.path.join(out_root, f".partial-{batch_id}.jsonl")
    cpath = os.path.join(ROOT, "checkpoint.json")
    ckpt = {}
    if not args.no_global_state and os.path.exists(cpath):
        with open(cpath, encoding="utf-8") as fh:
            ckpt = json.load(fh)

    rank_start = args.rank_start
    if rank_start is None and args.rank_window:
        rank_start = int(args.rank_window.split(":")[0])
    if rank_start is None:
        rank_start = ckpt.get("next_poem_rank") or 0

    rows = load_poems(args.input)
    intros = author_intros()
    done = completed_poem_ids(out_root)
    partial = {}
    if os.path.exists(partial_path):
        with open(partial_path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    o = json.loads(line)
                    partial[o["record"]["task_id"]] = o

    retry_ids = None
    if args.task_ids:
        retry_ids = []
        for part in args.task_ids.split(","):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                dom, num = part.split(":", 1)
                if dom != "poem":
                    sys.exit(f"--task-ids only supports poem:*: {part!r}")
            else:
                num = part
            retry_ids.append(int(num))
        retry_ids = sorted(set(retry_ids))

    window = None
    if args.rank_window and not retry_ids:
        try:
            ws, we = (int(x) for x in args.rank_window.split(":"))
        except ValueError:
            sys.exit("--rank-window must be START:END")
        if we <= ws:
            sys.exit("--rank-window interval is empty")
        window = (ws, we)

    picked, skipped, manual = [], 0, []
    if retry_ids is not None:
        by_id = {rec["source_id"]: (rank, rec) for rank, rec in enumerate(rows)}
        missing = [i for i in retry_ids if i not in by_id]
        if missing:
            sys.exit(f"--task-ids not found in poem shard: {missing}")
        rank_start = None
        scan_end = len(rows)
        for i in retry_ids:
            rank, rec = by_id[i]
            if rec["task_id"] in done and not args.reannotate:
                skipped += 1
                continue
            picked.append((rank, rec))
    else:
        scan_end = len(rows) if window is None else min(window[1], len(rows))
        for rank in range(rank_start, scan_end):
            rec = rows[rank]
            if rec["task_id"] in done or rec["task_id"] in partial:
                skipped += 1
                continue
            nlines = len(record_lines(rec)[0])
            if nlines > args.max_lines:
                manual.append({"task_id": rec["task_id"], "source_id": rec["source_id"],
                               "line_count": nlines,
                               "reason": "long_text_needs_manual"})
                continue
            picked.append((rank, rec))
            if len(picked) >= BATCH_SIZE - len(partial):
                break
    if not picked and not manual:
        print(json.dumps({"batch": batch_id, "done": True,
                          "message": "no uncompleted poems in range",
                          "rank_start": rank_start, "retry_ids": retry_ids},
                         ensure_ascii=False))
        return
    rank_end = max(r for r, _ in picked) if picked else scan_end - 1
    for _, rec in picked:
        rec["_run_id"] = run_id

    gw = Gateway()
    batches_root = os.path.join(out_root, "batches")
    ev_root = os.path.join(out_root, "evidence")
    results = {"content": 0, "systemic": 0, "errors": [], "attempts": 0}
    lock = threading.Lock()
    stop = threading.Event()
    stop_reason = [None]
    consecutive_schema = [0]
    done_n = [0]
    t0 = time.time()

    def trigger(reason):
        if not stop.is_set():
            stop.set()
            stop_reason[0] = reason

    def work(item):
        if stop.is_set():
            return None
        rank, rec = item
        res = annotate_one(gw, rec, intros.get(rec.get("author_id")))
        with lock:
            done_n[0] += 1
            results["attempts"] += res.get("attempts", 0)
            if res["ok"]:
                res["_rank"] = rank
                with open(partial_path, "a", encoding="utf-8") as ph:
                    ph.write(json.dumps({"rank": rank, "record": res["record"],
                                         "evidence": res["evidence"]},
                                        ensure_ascii=False, separators=(",", ":")) + "\n")
                    ph.flush()
                    os.fsync(ph.fileno())
                consecutive_schema[0] = 0
            else:
                kind = res.get("kind", "content")
                results[kind] = results.get(kind, 0) + 1
                results["errors"].append((rec["task_id"], kind, res["error"]))
                if kind == "content":
                    consecutive_schema[0] += 1
                    if consecutive_schema[0] >= 3:
                        trigger("3_consecutive_schema_failures")
                else:
                    consecutive_schema[0] = 0
            n = done_n[0]
            if gw.requests >= 50 and gw.rate_limited / gw.requests > 0.10:
                trigger("429_rate_gt_10pct")
            if gw.consecutive_systemic >= 5:
                trigger("5_consecutive_systemic_failures")
            if n >= 20 and (results["content"] + results["systemic"]) / n > 0.20:
                trigger("batch_failure_rate_gt_20pct")
            # 词牌/短行让 5% 阈值在小样本上误触发（n=26 时 2 条失败即 7.7%），
            # 放宽到 n>=60 且 12%；20% 总量闸与 3 连败闸仍保留。
            if n >= 60 and results["content"] / n > 0.12:
                trigger("schema_fail_rate_gt_12pct")
            if n % 25 == 0 or n == len(picked):
                print(f"[batch {batch_id}] {n}/{len(picked)} ok={n - results['content'] - results['systemic']} "
                      f"content={results['content']} systemic={results['systemic']} "
                      f"attempts={results['attempts']}", flush=True)
        return res

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        outcomes = list(ex.map(work, picked))

    records, evidences, failed, unattempted = [], [], [], []
    for (rank, rec), res in zip(picked, outcomes):
        if res is None:
            unattempted.append(rank)
            continue
        if res["ok"]:
            records.append(res["record"])
            evidences.append(res["evidence"])
        else:
            failed.append({"task_id": rec["task_id"], "source_id": rec["source_id"],
                           "reason": res["error"][:200],
                           "detail": f"kind={res.get('kind')}; attempts={res.get('attempts')}"})

    if failed:
        with open(os.path.join(out_root, "failure_log.jsonl"), "a",
                  encoding="utf-8") as fh:
            for f in failed:
                fh.write(json.dumps({"batch": batch_id, "ts": now_iso(),
                                     "prompt_version": PROMPT_VERSION, **f},
                                    ensure_ascii=False,
                                    separators=(",", ":")) + "\n")

    if os.path.exists(partial_path):
        merged = {}
        with open(partial_path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    o = json.loads(line)
                    merged[o["record"]["task_id"]] = o
        if merged:
            ordered = sorted(merged.values(), key=lambda o: o["rank"])
            records = [o["record"] for o in ordered]
            evidences = [o["evidence"] for o in ordered]
            rank_end = max(rank_end, ordered[-1]["rank"])

    tmp_rec = os.path.join(out_root, f".batch-{batch_id}.jsonl")
    tmp_ev = os.path.join(out_root, f".evidence-{batch_id}.jsonl")
    with open(tmp_rec, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    with open(tmp_ev, "w", encoding="utf-8") as fh:
        for e in evidences:
            fh.write(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n")
    batch_path = os.path.join(batches_root, f"batch-{batch_id}.jsonl.gz")
    ev_path = os.path.join(ev_root, f"evidence-{batch_id}.jsonl.gz")
    for src, dst in ((tmp_rec, batch_path), (tmp_ev, ev_path)):
        with open(src, "rb") as a, gzip.open(dst, "wb", compresslevel=6) as b:
            b.write(a.read())
        os.remove(src)
    if os.path.exists(partial_path):
        os.remove(partial_path)

    if manual:
        mq = os.path.join(out_root, "manual_queue.jsonl")
        seen = set()
        if os.path.exists(mq):
            with open(mq, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        seen.add(json.loads(line)["task_id"])
        with open(mq, "a", encoding="utf-8") as fh:
            for m in manual:
                if m["task_id"] not in seen:
                    fh.write(json.dumps(m, ensure_ascii=False,
                                        separators=(",", ":")) + "\n")

    failed_path = os.path.join(out_root, "failed.jsonl")
    if retry_ids is not None:
        succeeded = {r["task_id"] for r in records}
        old = {}
        if os.path.exists(failed_path):
            with open(failed_path, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        o = json.loads(line)
                        old[o["task_id"]] = o
        kept = {tid: e for tid, e in old.items() if tid not in succeeded}
        for f in failed:
            kept[f["task_id"]] = f
        with open(failed_path, "w", encoding="utf-8") as fh:
            for k in sorted(kept, key=lambda t: int(t.split(":")[1])):
                fh.write(json.dumps(kept[k], ensure_ascii=False,
                                    separators=(",", ":")) + "\n")
    elif failed:
        uniq = {}
        if os.path.exists(failed_path):
            with open(failed_path, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        o = json.loads(line)
                        uniq[o["task_id"]] = o
        for f in failed:
            uniq[f["task_id"]] = f
        with open(failed_path, "w", encoding="utf-8") as fh:
            for k in sorted(uniq, key=lambda t: int(t.split(":")[1])):
                fh.write(json.dumps(uniq[k], ensure_ascii=False,
                                    separators=(",", ":")) + "\n")

    next_rank = min(unattempted) if (stop.is_set() and unattempted) else rank_end + 1
    if window:
        next_rank = min(next_rank, window[1])
    if retry_ids is not None:
        next_rank = ckpt.get("next_poem_rank") or 0
    next_id = rows[next_rank]["source_id"] if next_rank < len(rows) else None

    batch_entry = {
        "batch": batch_id,
        "domain": "poem",
        "kind": "retry" if retry_ids is not None else "normal",
        "retry_of": [f"poem:{i}" for i in retry_ids] if retry_ids is not None else None,
        "prompt_version": PROMPT_VERSION,
        "order": "id_asc",
        "main_sync": MAIN_SYNC,
        "window": list(window) if window else None,
        "rank_start": rank_start,
        "rank_end": rank_end,
        "file": os.path.relpath(batch_path, ROOT),
        "count": len(records),
        "sha256": sha256_file(batch_path),
        "evidence_file": os.path.relpath(ev_path, ROOT),
        "evidence_count": len(evidences),
        "evidence_sha256": sha256_file(ev_path),
        "requested": len(records) + len(failed),
        "planned": len(picked),
        "skipped_completed": skipped,
        "manual_skipped": len(manual),
        "unattempted": len(unattempted),
        "ok": len(records),
        "failed": len(failed),
        "schema_failures": results["content"],
        "schema_fail_rate": round(results["content"] / max(len(picked), 1), 4),
        "reasoning_effort": REASONING_EFFORT,
        "max_tokens": MAX_TOKENS,
        "workers": args.workers,
        "elapsed_sec": round(time.time() - t0, 1),
        "requests": gw.requests,
        "rate_limited_429": gw.rate_limited,
        "rate_limit_rate": round(gw.rate_limited / max(gw.requests, 1), 4),
        "aborted": stop.is_set(),
        "stop_reason": stop_reason[0],
    }

    if not args.no_global_state:
        mpath = os.path.join(ROOT, "manifest.json")
        manifest = {}
        if os.path.exists(mpath):
            with open(mpath, encoding="utf-8") as fh:
                manifest = json.load(fh)
        manifest.setdefault("coverage", {})
        manifest.setdefault("batches", [])
        manifest["batches"] = [b for b in manifest["batches"]
                              if b.get("batch") != batch_id]
        manifest["batches"].append(batch_entry)
        pb = [b for b in manifest["batches"] if b.get("domain") == "poem"]
        if retry_ids is not None:
            ok_ids = set()
            for name in sorted(os.listdir(batches_root)):
                if not name.endswith(".jsonl.gz"):
                    continue
                with gzip.open(os.path.join(batches_root, name), "rt",
                               encoding="utf-8") as fh:
                    for line in fh:
                        if line.strip():
                            ok_ids.add(json.loads(line)["task_id"])
            failed_n = 0
            if os.path.exists(failed_path):
                with open(failed_path, encoding="utf-8") as fh:
                    failed_n = sum(1 for ln in fh if ln.strip())
            manifest["coverage"]["poems"] = {
                "requested": len(ok_ids) + failed_n,
                "ok": len(ok_ids),
                "failed": failed_n,
                "batches": len(pb),
            }
        else:
            manifest["coverage"]["poems"] = {
                "requested": sum(b.get("count", 0) + b.get("failed", 0) for b in pb),
                "ok": sum(b.get("ok", 0) for b in pb),
                "failed": sum(b.get("failed", 0) for b in pb),
                "batches": len(pb),
            }
        manifest["updated_at"] = now_iso()
        with open(mpath, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

        ckpt.update({
            "next_poem_rank": next_rank,
            "next_poem_id": next_id,
            "last_batch": args.batch,
            "updated_at": now_iso(),
        })
        with open(cpath, "w", encoding="utf-8") as fh:
            json.dump(ckpt, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

    report = {
        "batch": batch_id,
        "domain": "poem",
        "rank_window": [rank_start, rank_end],
        "requested": len(records) + len(failed),
        "planned": len(picked),
        "skipped_completed": skipped,
        "manual_skipped": len(manual),
        "ok": len(records),
        "failed": len(failed),
        "content_failures": results["content"],
        "systemic_failures": results["systemic"],
        "requests": gw.requests,
        "workers": args.workers,
        "elapsed_sec": round(time.time() - t0, 1),
        "throughput_per_min": round(len(records) / max(time.time() - t0, 1e-6) * 60, 2),
        "next_poem_rank": next_rank,
        "next_poem_id": next_id,
        "batch_file": batch_entry["file"],
        "batch_sha256": batch_entry["sha256"],
        "evidence_sha256": batch_entry["evidence_sha256"],
        "failure_examples": results["errors"][:5],
        "aborted": stop.is_set(),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if stop.is_set():
        sys.exit(3)


if __name__ == "__main__":
    main()
