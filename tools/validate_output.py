#!/usr/bin/env python3
"""Validate TianCiDB output envelopes against spec/CLOUD_AGENT_BRIEF.md.

Usage:
  python3 tools/validate_output.py --batch output/batches/batch-000001.jsonl.gz \
      --domain author [--evidence output/evidence/evidence-000001.jsonl.gz] \
      [--input input/data/authors.jsonl.gz] [--json]

Checks, per record:
  * JSON parses, no wrapper junk;
  * envelope keys present (task_id/domain/source_id/stable_key/source_sha256/
    ok/output/error/agent/created_at), task_id == "<domain>:<source_id>";
  * ok=true  -> output passes the domain schema (exact key set, enums, limits,
                confidence key set, year ordering, timeline ordering);
  * ok=false -> output is null and error is a non-empty string
                (long_text_needs_manual is an accepted failure code);
  * task_id unique within the batch.

Exit code: 0 all valid; 1 schema failures; 2 file/format problems.
"""
import argparse
import gzip
import json
import os
import re
import sys

AUTHOR_KEYS = [
    "birth_year", "death_year", "birth_place", "aliases", "gender", "roles",
    "style_tags", "cliques", "timeline", "intro", "confidence",
]
AUTHOR_CONF = ["birth", "death", "birth_place", "aliases", "gender", "roles",
               "style_tags", "cliques", "timeline", "intro"]
POEM_KEYS = [
    "content_kind", "themes", "seasons", "festivals", "emotions", "imagery",
    "translation", "notes", "appreciation", "famous_lines", "difficulty",
    "rare_chars", "allusions", "creation", "word_tune", "confidence",
]
# v3.1：imagery_free（B 项）是可选的自由意象，老记录没有该键也照样合法
POEM_KEYS_OPTIONAL = ["imagery_free"]


_CURVE_TYPE = "元曲"

# 源文本勘误层：input/corrections/*.jsonl 是「原文不动、改动留痕」的独立资产。
# 源库快照（poetry.db）与抽取出的 poems.jsonl.gz 一个字节都不改；这里只在读取时套用，
# 让标注与校验看到同一份订正后的原文。每条都必须带证据（页/版本/摘录）才会被应用。
_CORRECTIONS = None


def _load_corrections():
    global _CORRECTIONS
    if _CORRECTIONS is not None:
        return _CORRECTIONS
    import glob
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    table = {}
    for path in sorted(glob.glob(os.path.join(root, "input", "corrections", "*.jsonl"))):
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                row = json.loads(ln)
                if not row.get("applied", True):
                    continue
                if not row.get("evidence") or row.get("verified") is not True:
                    sys.exit(f"correction without verified evidence: {path}: {row.get('source_id')}")
                table.setdefault(row["source_id"], []).append(row)
    _CORRECTIONS = table
    return table


def _apply_corrections(rec):
    """把勘误层的 find→replace 应用到 title/content，返回 (title, content)。"""
    table = _load_corrections()
    title = rec.get("title") or ""
    content = rec.get("content") or []
    for row in table.get(rec.get("source_id"), []):
        find, repl, field = row["find"], row["replace"], row["field"]
        if field == "title":
            if title.count(find) != 1:
                sys.exit(f"correction anchor not unique in title of {rec.get('source_id')}: {find!r}")
            title = title.replace(find, repl)
        elif field == "content":
            joined = "".join(content)
            if joined.count(find) != 1:
                sys.exit(f"correction anchor not unique in content of {rec.get('source_id')}: {find!r}")
            joined = joined.replace(find, repl)
            content = [joined] if len(content) == 1 else content
            if len(content) != 1:
                # 跨行替换：逐行重拼后按原行长度切回
                out, pos = [], 0
                for ln in (rec.get("content") or []):
                    out.append(joined[pos:pos + len(ln)])
                    pos += len(ln)
                content = out
        else:
            sys.exit(f"unknown correction field {field!r}")
    return title, content


def record_lines(rec):
    """原文行清单。元曲数据源把正文前段写进了 title（形如「曲牌・正文…」），
    这里把「・」之后、按句末标点断开的正文段还原到行首，与 content 拼成完整正文。
    返回 (lines, restored)。stable_key / content_hash 不动，只扩大标注/校验的原文范围。
    """
    _title, _content = _apply_corrections(rec)
    content = [ln for ln in _content if ln and ln.strip()]
    title = (_title or "").strip()
    if rec.get("type_name") != _CURVE_TYPE or "・" not in title:
        return content, False
    _tune, _, body = title.partition("・")
    body = body.strip()
    if not body or not any(ch in body for ch in "，。；！？"):
        return content, False
    # 少数记录是「曲牌・南/北・正文」（南吕宫、北调）
    body = re.sub(r"^[南北]・\s*", "", body)
    segs = [x for x in re.split(r"(?<=[。！？])", body)
            if x.strip() and re.search(r"[\u4e00-\u9fff0-9A-Za-z]", x)]
    if not segs:
        return content, False
    if content and not segs[-1].rstrip().endswith(("。", "！", "？")):
        segs[-1] = segs[-1] + content[0]
        content = content[1:]
    lines = [x.strip() for x in segs if x.strip()] + content
    return (lines, True) if lines else (content, False)
POEM_CONF = [
    "themes", "seasons", "festivals", "emotions", "translation", "notes",
    "appreciation", "famous_lines", "difficulty", "rare_chars", "allusions",
    "imagery", "creation",
]
CREATION_KEYS = ["year", "year_label", "place", "place_present", "occasion",
                 "basis", "confidence"]
ROLES = {"诗人", "词人", "曲家", "僧人", "道士", "帝王", "将相", "隐士", "其他"}
STYLES = {"豪放", "婉约", "浪漫", "现实", "山水田园", "边塞", "隐逸", "宫廷",
          "悼亡", "爱国", "清新", "沉郁"}
GENDERS = {"男", "女", "不详"}
THEMES = {"山水田园", "边塞", "送别", "思乡", "友情", "爱情", "闺怨", "悼亡",
          "咏史怀古", "咏物言志", "人生哲理", "豪情壮志", "爱国", "羁旅", "讽喻",
          "题画", "游仙", "宫怨", "闲适", "饮酒", "读书", "节令", "隐逸", "民生"}
SEASONS = {"春", "夏", "秋", "冬"}
FESTIVALS = {"元宵", "寒食", "清明", "端午", "七夕", "中秋", "重阳", "除夕", "上巳"}
EMOTIONS = {"豪放", "婉约", "哀愁", "闲适", "旷达", "愤懑", "思慕", "孤寂", "喜悦", "悲慨"}
# 单一事实源是 spec/vocab.json；spec 缺失时退回内置表，避免校验器因文件缺失停摆。
try:
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "spec", "vocab.json"), encoding="utf-8") as _fh:
        IMAGERY = set(json.load(_fh)["imagery"])
except Exception:  # pragma: no cover
    IMAGERY = {"月", "风", "雨", "雪", "花", "草", "柳", "梅", "兰", "竹", "菊", "荷",
               "桃", "杏", "雁", "莺", "鸟", "蝉", "猿", "山", "水", "江", "河", "湖",
               "海", "云", "烟", "酒", "舟", "楼", "关", "塞", "灯", "钟", "日", "星"}
IMAGERY_FREE_MAX, IMAGERY_FREE_LEN = 6, 4
NOTE_TYPES = {"词", "人名", "地名", "制度", "名物"}
CONTENT_KINDS = {"诗", "词", "曲", "赋", "文", "经典", "蒙学", "其他"}
BASES = {"编年考证", "学界共识", "合理推断", "不可考", "无"}
EVIDENCE_BASES = {"原文", "史料", "学界共识", "合理推断", "不可考"}


class Fail(Exception):
    pass


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _str_list(v, max_items, max_len, what, allow_empty=True):
    if not isinstance(v, list):
        raise Fail(f"{what} 必须是数组")
    if len(v) > max_items:
        raise Fail(f"{what} 超过 {max_items} 项")
    for x in v:
        if not isinstance(x, str) or not x.strip():
            raise Fail(f"{what} 含空项")
        if len(x) > max_len:
            raise Fail(f"{what} 项超过 {max_len} 字: {x[:20]}")
    if not allow_empty and not v:
        raise Fail(f"{what} 不能为空")


def _confidence(obj, keys, what):
    if not isinstance(obj, dict):
        raise Fail(f"{what}.confidence 必须是对象")
    if set(obj) != set(keys):
        extra = set(obj) - set(keys)
        missing = set(keys) - set(obj)
        raise Fail(f"{what}.confidence 键不符 多余={sorted(extra)} 缺少={sorted(missing)}")
    for k, v in obj.items():
        if not _is_num(v) or not 0 <= v <= 1:
            raise Fail(f"{what}.confidence.{k} 必须是 0–1 的数")


def validate_author_output(out, ctx=None):
    if not isinstance(out, dict):
        raise Fail("output 必须是对象")
    if set(out) != set(AUTHOR_KEYS):
        raise Fail(f"output 键不符 多余={sorted(set(out) - set(AUTHOR_KEYS))} "
                   f"缺少={sorted(set(AUTHOR_KEYS) - set(out))}")
    for k in ("birth_year", "death_year"):
        if out[k] is not None and not _is_int(out[k]):
            raise Fail(f"{k} 必须是整数或 null")
    if out["birth_year"] is not None and not -3000 <= out["birth_year"] <= 2100:
        raise Fail("birth_year 超出合理范围")
    if out["death_year"] is not None and not -3000 <= out["death_year"] <= 2100:
        raise Fail("death_year 超出合理范围")
    if out["birth_year"] is not None and out["death_year"] is not None:
        if out["birth_year"] >= out["death_year"]:
            raise Fail("birth_year 必须早于 death_year")
    if out["birth_place"] is not None and not isinstance(out["birth_place"], str):
        raise Fail("birth_place 必须是字符串或 null")
    _str_list(out["aliases"], 10, 10, "aliases")
    if len(set(out["aliases"])) != len(out["aliases"]):
        raise Fail("aliases 有重复")
    if out["gender"] not in GENDERS:
        raise Fail(f"gender 非法: {out['gender']!r}")
    _str_list(out["roles"], 3, 10, "roles")
    if set(out["roles"]) - ROLES:
        raise Fail(f"roles 含词表外取值: {sorted(set(out['roles']) - ROLES)}")
    _str_list(out["style_tags"], 4, 10, "style_tags")
    if set(out["style_tags"]) - STYLES:
        raise Fail(f"style_tags 含词表外取值: {sorted(set(out['style_tags']) - STYLES)}")
    _str_list(out["cliques"], 5, 10, "cliques")

    if not isinstance(out["timeline"], list) or len(out["timeline"]) > 20:
        raise Fail("timeline 必须是 ≤20 项的数组")
    last_year = None
    for item in out["timeline"]:
        if not isinstance(item, dict) or set(item) != {"year", "event"}:
            raise Fail("timeline 项必须恰好含 year/event")
        if item["year"] is not None and not _is_int(item["year"]):
            raise Fail("timeline.year 必须是整数或 null")
        if not isinstance(item["event"], str) or not item["event"].strip():
            raise Fail("timeline.event 必须是非空字符串")
        if len(item["event"]) > 15:
            raise Fail(f"timeline.event 超过 15 字: {item['event'][:20]}")
        if item["year"] is not None:
            if last_year is not None and item["year"] < last_year:
                raise Fail("timeline 未按年份升序")
            last_year = item["year"]

    intro = out["intro"]
    if not isinstance(intro, str) or not intro.strip():
        raise Fail("intro 不能为空")
    if len(intro) > 150:
        raise Fail(f"intro 超过 150 字（{len(intro)}）")
    if ctx and isinstance(ctx, str) and ctx.strip() and intro.strip() == ctx.strip():
        raise Fail("intro 是源小传原文照抄")
    _confidence(out["confidence"], AUTHOR_CONF, "author")

    warnings = []
    if out["birth_year"] is not None and out["death_year"] is not None:
        if out["death_year"] - out["birth_year"] > 110:
            warnings.append("lifespan_over_110")
    return warnings


def validate_poem_output(out, src=None, title=None):
    """src=原文行清单（元曲已由调用方还原 title 里的正文段）；title=标题。

    notes.term 允许取自标题：唐诗标题里的人名、地名、篇名（宋之悌、北固、卷阿…）
    对读者同样需要释义，但其余字段（imagery_free/famous_lines/allusions/rare_chars）
    仍必须落在正文行上。
    """
    if not isinstance(out, dict):
        raise Fail("output 必须是对象")
    extra = set(out) - set(POEM_KEYS) - set(POEM_KEYS_OPTIONAL)
    missing = set(POEM_KEYS) - set(out)
    if extra or missing:
        raise Fail(f"output 键不符 多余={sorted(extra)} 缺少={sorted(missing)}")
    if out["content_kind"] not in CONTENT_KINDS:
        raise Fail(f"content_kind 非法: {out['content_kind']!r}")
    for field, vocab, limit in (("themes", THEMES, 4), ("seasons", SEASONS, 2),
                                ("festivals", FESTIVALS, 2), ("emotions", EMOTIONS, 3),
                                ("imagery", IMAGERY, 6)):
        _str_list(out[field], limit, 10, field)
        if set(out[field]) - vocab:
            raise Fail(f"{field} 含词表外取值: {sorted(set(out[field]) - vocab)}")
    free = out.get("imagery_free")
    if free is not None:
        _str_list(free, IMAGERY_FREE_MAX, IMAGERY_FREE_LEN, "imagery_free")
        dup = set(free) & set(out["imagery"])
        if dup:
            raise Fail(f"imagery_free 与 imagery 重复: {sorted(dup)}")
        if src is not None:
            body = "".join(src) if isinstance(src, list) else str(src)
            outside = [w for w in free if w not in body]
            if outside:
                raise Fail(f"imagery_free 含原文外取值: {outside}")
    if not isinstance(out["translation"], list) or not out["translation"]:
        raise Fail("translation 必须是非空数组")
    for x in out["translation"]:
        if not isinstance(x, str) or not x.strip():
            raise Fail("translation 含空项")
    if src is not None:
        src_lines = [ln for ln in src if ln.strip()]
        if len(out["translation"]) != len(src_lines):
            raise Fail(f"translation 行数 {len(out['translation'])} != 原文非空行数 {len(src_lines)}")
    if not isinstance(out["appreciation"], str) or not out["appreciation"].strip():
        raise Fail("appreciation 不能为空")
    if len(out["appreciation"]) > 200:
        raise Fail(f"appreciation 超过 200 字（{len(out['appreciation'])}）")
    if not _is_int(out["difficulty"]) or not 1 <= out["difficulty"] <= 5:
        raise Fail("difficulty 必须是 1–5 的整数")
    for item in out["notes"]:
        if set(item) != {"term", "type", "gloss"}:
            raise Fail("notes 项必须恰好含 term/type/gloss")
        if len(item["term"]) > 12:
            raise Fail("notes.term 超过 12 字")
        if item["type"] not in NOTE_TYPES:
            raise Fail(f"notes.type 非法: {item['type']!r}")
        if len(item["gloss"]) > 40:
            raise Fail("notes.gloss 超过 40 字")
    for item in out["famous_lines"]:
        if set(item) != {"text", "meaning"}:
            raise Fail("famous_lines 项必须恰好含 text/meaning")
        if len(item["meaning"]) > 60:
            raise Fail("famous_lines.meaning 超过 60 字")
    for item in out["allusions"]:
        if set(item) != {"text", "source", "note"}:
            raise Fail("allusions 项必须恰好含 text/source/note")
        if len(item["note"]) > 60:
            raise Fail("allusions.note 超过 60 字")
    for item in out["rare_chars"]:
        if set(item) != {"char", "pinyin", "gloss"}:
            raise Fail("rare_chars 项必须恰好含 char/pinyin/gloss")
        if len(item["char"]) != 1:
            raise Fail("rare_chars.char 必须是单字")
        if len(item["gloss"]) > 20:
            raise Fail("rare_chars.gloss 超过 20 字")
    if out["word_tune"] is not None and not isinstance(out["word_tune"], str):
        raise Fail("word_tune 必须是字符串或 null")
    creation = out["creation"]
    if not isinstance(creation, dict) or set(creation) != set(CREATION_KEYS):
        raise Fail("creation 键不符")
    if creation["basis"] not in BASES:
        raise Fail(f"creation.basis 非法: {creation['basis']!r}")
    if creation["basis"] == "不可考":
        for k in ("year", "year_label", "place", "place_present", "occasion"):
            if creation[k] is not None:
                raise Fail(f"basis=不可考 时 {k} 必须为 null")
        if creation["confidence"] not in (0, 0.0):
            raise Fail("basis=不可考 时 creation.confidence 必须为 0")
    if creation["year"] is not None and not _is_int(creation["year"]):
        raise Fail("creation.year 必须是整数或 null")
    _confidence(out["confidence"], POEM_CONF, "poem")

    if src is not None:
        text = "\n".join(src)
        notes_text = (f"{title}\n{text}" if title else text)
        for item in out["notes"]:
            if item["term"] not in notes_text:
                raise Fail(f"notes.term 不是原文子串: {item['term']}")
        for item in out["famous_lines"]:
            if item["text"] not in text:
                raise Fail(f"famous_lines.text 不是原文子串: {item['text'][:20]}")
        for item in out["allusions"]:
            if item["text"] not in text:
                raise Fail(f"allusions.text 不是原文子串: {item['text'][:20]}")
        for item in out["rare_chars"]:
            if item["char"] not in text:
                raise Fail(f"rare_chars.char 不在原文: {item['char']}")
    return []


ENVELOPE_KEYS = {"task_id", "domain", "source_id", "stable_key", "source_sha256",
                 "ok", "output", "error", "agent", "created_at"}


def validate_envelope(rec, domain, ctx_by_task=None, src_by_task=None, title_by_task=None):
    """Return (warnings, error). error is None when valid."""
    if not isinstance(rec, dict):
        return [], "envelope_not_object"
    missing = {"task_id", "domain", "source_id", "ok", "output", "error"} - set(rec)
    if missing:
        return [], f"envelope_missing_keys:{sorted(missing)}"
    for k in ENVELOPE_KEYS - set(rec):
        return [], f"envelope_missing_keys:{k}"
    if rec["domain"] != domain:
        return [], f"domain_mismatch:{rec['domain']}"
    expected_id = f"{domain}:{rec['source_id']}"
    if rec["task_id"] != expected_id:
        return [], f"task_id_mismatch:{rec['task_id']}!={expected_id}"
    if not isinstance(rec["ok"], bool):
        return [], "ok_not_bool"
    agent = rec.get("agent")
    if not isinstance(agent, dict) or not all(k in agent for k in ("name", "model", "run_id")):
        return [], "agent_incomplete"
    if not isinstance(rec.get("created_at"), str) or not rec["created_at"]:
        return [], "created_at_missing"
    if rec["source_sha256"] is not None:
        return [], "source_sha256_must_be_null"
    if not rec["ok"]:
        if rec["output"] is not None:
            return [], "failed_record_has_output"
        if not isinstance(rec["error"], str) or not rec["error"].strip():
            return [], "failed_record_missing_error"
        return [], None
    if rec["error"] is not None:
        return [], "ok_record_has_error"
    out = rec["output"]
    ctx = (ctx_by_task or {}).get(rec["task_id"])
    src = (src_by_task or {}).get(rec["task_id"])
    title = (title_by_task or {}).get(rec["task_id"])
    try:
        if domain == "author":
            return validate_author_output(out, ctx), None
        return validate_poem_output(out, src, title=title), None
    except Fail as exc:
        return [], str(exc)


def validate_evidence(ev, domain, strict=False):
    if not isinstance(ev, dict) or "task_id" not in ev or "evidence" not in ev:
        return "evidence_envelope_bad"
    if not isinstance(ev["evidence"], dict) or not ev["evidence"]:
        return "evidence_empty"
    for field, items in ev["evidence"].items():
        if not isinstance(items, list) or not items:
            return f"evidence_field_empty:{field}"
        for it in items:
            if not isinstance(it, dict):
                return f"evidence_item_not_object:{field}"
            for k in ("field", "claim", "basis", "confidence"):
                if k not in it:
                    return f"evidence_item_missing:{field}.{k}"
            if it["basis"] not in EVIDENCE_BASES:
                return f"evidence_basis_invalid:{field}"
            if not _is_num(it["confidence"]) or not 0 <= it["confidence"] <= 1:
                return f"evidence_confidence_invalid:{field}"
            sources = it.get("sources", [])
            if not isinstance(sources, list):
                return f"evidence_sources_not_list:{field}"
            if strict and it["basis"] in ("史料", "学界共识", "原文") and not sources:
                return f"evidence_claims_source_but_empty:{field}"
            for src in sources:
                if not isinstance(src, dict) or "type" not in src or "ref" not in src:
                    return f"evidence_source_not_object:{field}"
                if src["type"] not in {"web", "book", "database", "source_text", "other"}:
                    return f"evidence_source_type_invalid:{field}"
                if not isinstance(src["ref"], str) or not src["ref"].strip():
                    return f"evidence_source_ref_empty:{field}"
    return None


def load_jsonl(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                yield lineno, json.loads(line)
            except json.JSONDecodeError as exc:
                yield lineno, exc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", required=True)
    ap.add_argument("--domain", choices=["author", "poem"], required=True)
    ap.add_argument("--evidence", default=None)
    ap.add_argument("--input", default=None, help="extraction shard for ctx/src checks")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true",
                    help="flag basis=史料/学界共识/原文 with empty sources")
    args = ap.parse_args()

    ctx_by_task, src_by_task, title_by_task = {}, {}, {}
    if args.input:
        for _, rec in load_jsonl(args.input):
            if isinstance(rec, dict) and "task_id" in rec:
                if args.domain == "author":
                    ctx_by_task[rec["task_id"]] = rec.get("author_description")
                else:
                    src_by_task[rec["task_id"]] = record_lines(rec)[0] or None
                    title_by_task[rec["task_id"]] = rec.get("title") or ""

    errors, warnings, seen = [], [], set()
    total = ok_n = fail_n = 0
    for lineno, rec in load_jsonl(args.batch):
        total += 1
        if isinstance(rec, json.JSONDecodeError):
            errors.append({"line": lineno, "task_id": None, "detail": f"json_decode:{rec}"})
            fail_n += 1
            continue
        tid = rec.get("task_id") if isinstance(rec, dict) else None
        if tid in seen:
            errors.append({"line": lineno, "task_id": tid, "detail": "duplicate_task_id"})
            fail_n += 1
            continue
        seen.add(tid)
        warns, err = validate_envelope(rec, args.domain, ctx_by_task, src_by_task, title_by_task)
        if err:
            errors.append({"line": lineno, "task_id": tid, "detail": err})
            fail_n += 1
            continue
        if rec["ok"]:
            ok_n += 1
            for w in warns:
                warnings.append({"task_id": tid, "detail": w})
        else:
            fail_n += 1

    ev_n = ev_bad = 0
    if args.evidence:
        ev_ids = set()
        for lineno, rec in load_jsonl(args.evidence):
            ev_n += 1
            if isinstance(rec, json.JSONDecodeError):
                ev_bad += 1
                errors.append({"line": lineno, "task_id": None,
                               "detail": f"evidence_json_decode:{rec}"})
                continue
            bad = validate_evidence(rec, args.domain, strict=args.strict)
            if bad:
                ev_bad += 1
                errors.append({"line": lineno, "task_id": rec.get("task_id"), "detail": bad})
            else:
                ev_ids.add(rec["task_id"])
        missing_ev = sorted(seen - ev_ids)
        if missing_ev:
            errors.append({"task_id": None,
                           "detail": f"records_without_evidence:{len(missing_ev)}"})

    summary = {
        "batch": args.batch,
        "domain": args.domain,
        "records": total,
        "ok": ok_n,
        "failed": fail_n,
        "schema_fail": len(errors),
        "error_count": len(errors),
        "errors": errors[:200],
        "warnings": warnings[:200],
        "warning_count": len(warnings),
        "evidence_records": ev_n,
        "evidence_invalid": ev_bad,
        "valid": not errors and total > 0,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"{args.batch}: records={total} ok={ok_n} failed={fail_n} "
              f"schema_fail={summary['schema_fail']} warnings={summary['warning_count']} "
              f"evidence={ev_n}(invalid {ev_bad})")
        for e in errors[:20]:
            print(f"  FAIL line={e['line']} {e['task_id']}: {e['detail']}")
    sys.exit(0 if summary["valid"] else (2 if any(
        str(e["detail"]).startswith("json_decode") for e in errors) else 1))


if __name__ == "__main__":
    main()
