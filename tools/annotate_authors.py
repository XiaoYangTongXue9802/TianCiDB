#!/usr/bin/env python3
"""Annotate one author batch against the TianCiDB contract.

Order (from batch 000002 on): poem_count DESC, id ASC. The batch picks the next
500 not-yet-completed authors starting at the checkpoint rank cursor; completed
task_ids are read back from output/batches/*.jsonl.gz, never from memory.

Writes:
  output/batches/batch-NNNNNN.jsonl.gz
  output/evidence/evidence-NNNNNN.jsonl.gz
  output/failed.jsonl          (appended)
  manifest.json / checkpoint.json
Author batches do NOT write output/eligibility.jsonl (poem batches only).

Stop conditions (any one stops the batch and is reported):
  * batch schema-failure rate > 5%;
  * 3 consecutive schema failures;
  * HTTP 429 ratio > 10% (after at least 50 requests);
  * one task exhausted its 3 attempts.
Content failures are recorded, they do not abort by cumulative ratio.
"""
import argparse
import gzip
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import validate_output as V  # noqa: E402

TZ = timezone(timedelta(hours=8))
MODEL_SLUG = "deepseek-v4.1-flash"
AGENT = {"name": MODEL_SLUG, "model": MODEL_SLUG}
BASE_URL = os.environ.get("TC_GATEWAY", "http://127.0.0.1:8002/v1")
MODEL_ID = os.environ.get("TC_MODEL", "tokenrouter/deepseek/deepseek-v4.1-flash-1017-free")
REASONING_EFFORT = "medium"
# 输出长度交给 OmniRoute 管（模型侧 maxOutputTokenOverride=65536）；
# 仅当显式设置 TC_MAX_TOKENS 时才在客户端限制（应急用）。
MAX_TOKENS = int(os.environ["TC_MAX_TOKENS"]) if os.environ.get("TC_MAX_TOKENS") else None
BATCH_SIZE = int(os.environ.get("TC_BATCH_SIZE", "500"))
MAIN_SYNC = "44c7aec"  # main revision whose spec/templates this batch follows


def _default_key_file():
    env = os.environ.get("TC_KEY_FILE")
    if env:
        return env
    home = os.environ.get("DSH_HOME")
    if home:
        return os.path.join(home, "secrets", "omniroute-inference.token")
    return os.path.expanduser("~/.config/tiancidb/gateway.token")


KEY_FILE = _default_key_file()

ROLES = "诗人、词人、曲家、僧人、道士、帝王、将相、隐士、其他"
STYLES = "豪放、婉约、浪漫、现实、山水田园、边塞、隐逸、宫廷、悼亡、爱国、清新、沉郁"

SYSTEM = f"""你是古籍诗词数据标注员，为「天赐诗游」项目补全作者资料。只输出一个 JSON 对象。

输出格式（键必须恰好是两个）：
{{"output": {{...}}, "evidence": {{...}}}}

output 必须恰好包含 11 个键：
birth_year, death_year, birth_place, aliases, gender, roles, style_tags, cliques, timeline, intro, confidence

字段规则：
- birth_year / death_year：公元纪年整数或 null；公元前用负数；生年必须早于卒年；只有模糊说法（"约""前后"）时填 null。
- birth_place：古地名，必要时括注今地，如"眉州眉山（今四川眉山）"；查不到填 null。
- aliases：字、号、谥号、别称，最多 10 个，每个 ≤10 字，不含本名。
- gender：只能取 男 / 女 / 不详。
- roles：最多 3 个，只能取 {ROLES}。
- style_tags：最多 4 个，只能取 {STYLES}。
- cliques：流派、社团、并称，最多 5 个，每个 ≤10 字。
- timeline：最多 20 条，每条恰好 {{"year": 整数或 null, "event": ≤15 字}}，按年份升序，只写有明确依据的事件，不要凑数。
- intro：现代汉语事实小传，1–150 字，不能为空，不能整段复制输入 context，不能写"据记载""一般认为"这类空话。
- confidence：恰好 10 个键 birth, death, birth_place, aliases, gender, roles, style_tags, cliques, timeline, intro，每个 0–1，未知填 0.0。

evidence：只给关键、有争议、非显然的事实，0–6 个字段组，格式：
{{"birth_year": [{{"field": "/birth_year", "claim": "生年待考", "basis": "不可考", "confidence": 0.0, "sources": []}}]}}
basis 只能取 原文 / 史料 / 学界共识 / 合理推断 / 不可考。没有可核验来源时 sources 留空数组 []，basis 用 合理推断 或 不可考，confidence 不要超过 0.7。
sources 里的每一项必须是对象，例如 {{"type": "book", "ref": "《旧唐书·冯宿传》"}}；type 只能取 web / book / database / source_text / other，ref 必须是真实可定位的出处，禁止编造。
若 claim 的依据来自输入 context 小传，用 basis="原文" 且给 source_text 来源。

硬性要求：
1. 严禁编造生卒年、籍贯、字号、仕履、交游、流派、书名、卷次、URL。
2. 输入里的 context 是本地小传线索，可能与源库 dynasty 冲突或错配同名人物；错配就忽略，冲突写进 evidence。以你确知的史实为准。
3. 匿名作者（无名氏、佚名、不详）：不得对应到具体人物；gender 填 不详，aliases 为空，intro 写"作者不详，作品见于……"。
4. 查不到就留空：字段 null / 数组 [] / 置信度 0.0，ok 仍为 true，这是合格输出，不是失败。
5. 只输出 JSON，不要 Markdown 围栏，不要任何解释文字。"""

FEWSHOT = """示例（结构参考，不要照抄内容）：
{"output":{"birth_year":null,"death_year":null,"birth_place":null,"aliases":[],"gender":"不详","roles":["僧人"],"style_tags":[],"cliques":[],"timeline":[],"intro":"生卒年、籍贯待考，北宋僧人，存诗数首。","confidence":{"birth":0.0,"death":0.0,"birth_place":0.0,"aliases":0.0,"gender":0.2,"roles":0.8,"style_tags":0.0,"cliques":0.0,"timeline":0.0,"intro":0.6}},"evidence":{"roles":[{"field":"/roles","claim":"僧人","basis":"合理推断","confidence":0.7,"sources":[]}]}}"""


def now_iso():
    return datetime.now(TZ).isoformat(timespec="seconds")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Gateway:
    def __init__(self):
        with open(KEY_FILE, encoding="utf-8") as fh:
            self.key = fh.read().strip()
        self.lock = threading.Lock()
        self.requests = 0
        self.rate_limited = 0
        self.systemic = 0
        self.consecutive_systemic = 0

    def chat(self, messages, timeout=300):
        body = {
            "model": MODEL_ID,
            "messages": messages,
            "temperature": 0.2,
            "reasoning_effort": REASONING_EFFORT,
        }
        if MAX_TOKENS:
            body["max_tokens"] = MAX_TOKENS
        payload = json.dumps(body, ensure_ascii=False).encode()
        req = urllib.request.Request(
            f"{BASE_URL}/chat/completions", data=payload,
            headers={"Authorization": f"Bearer {self.key}",
                     "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            with self.lock:
                self.requests += 1
                if exc.code == 429:
                    self.rate_limited += 1
                else:
                    self.systemic += 1
                    self.consecutive_systemic += 1
            raise
        except Exception:
            with self.lock:
                self.requests += 1
                self.systemic += 1
                self.consecutive_systemic += 1
            raise
        with self.lock:
            self.requests += 1
            self.consecutive_systemic = 0
        return body["choices"][0]["message"].get("content") or ""


def extract_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    if start < 0:
        raise ValueError("no json object in response")
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("unbalanced json in response")


def build_user_prompt(rec, poem_count):
    payload = {
        "id": rec["source_id"],
        "name": rec["name"],
        "dynasty": rec["dynasty"],
        "dynasty_id": rec["dynasty_id"],
        "context": rec.get("author_description"),
        "context_source": rec.get("context_source"),
        "poem_count": poem_count,
    }
    return (f"作者输入：\n{json.dumps(payload, ensure_ascii=False)}\n\n"
            f"{FEWSHOT}\n\n"
            "请输出该作者的 JSON（严格按上述键，只输出 JSON）。")


def annotate_one(gw, rec, poem_count, max_calls=5, hint=None):
    user_prompt = build_user_prompt(rec, poem_count)
    if hint:
        user_prompt = f"{user_prompt}\n\n【本条特别要求】{hint}"
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user_prompt},
    ]
    calls = 0
    normal_retries = 0
    compress_retries = 0
    prev_out = None
    last_err = None
    while calls < max_calls:
        calls += 1
        try:
            content = gw.chat(messages)
            obj = extract_json(content)
            if not isinstance(obj, dict) or "output" not in obj:
                raise ValueError("missing output key")
            out, ev = obj.get("output"), obj.get("evidence") or {}
            if isinstance(out, dict):
                prev_out = out  # baseline for the length-compression guard
            warnings = V.validate_author_output(out, rec.get("author_description"))
            if not isinstance(ev, dict):
                raise ValueError("evidence must be object")
            kwargs = {"task_id": rec["task_id"], "evidence": ev if ev else _minimal_evidence(out)}
            ev_bad = V.validate_evidence(kwargs, "author", strict=True)
            if ev_bad:
                raise ValueError(ev_bad)
            lost = _lost_facts(prev_out, out)
            if lost:
                return {"ok": False, "kind": "content", "attempts": calls,
                        "error": f"compression_lost_facts:{lost}"}
            return {
                "ok": True,
                "record": {
                    "task_id": rec["task_id"], "domain": "author",
                    "source_id": rec["source_id"], "stable_key": rec["stable_key"],
                    "source_sha256": None, "ok": True, "output": out,
                    "error": None, "agent": dict(AGENT, run_id=rec["_run_id"]),
                    "created_at": now_iso(),
                },
                "evidence": kwargs,
                "warnings": warnings, "attempts": calls,
            }
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_err = f"systemic: {type(exc).__name__}: {exc}"
            time.sleep(min(2 ** (calls - 1) * 2, 20) + random.random())
            continue
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            msg = str(exc)
            if "intro 超过 150 字" in msg and prev_out is not None and compress_retries < 2:
                compress_retries += 1
                n = msg.split("（")[1].split("）")[0] if "（" in msg else "超出"
                messages = messages + [
                    {"role": "assistant", "content": "（上一版 intro 过长）"},
                    {"role": "user",
                     "content": f"你上一版 intro 为 {n}，超过 150 字硬上限。"
                                "请压缩到 150 字以内，但必须保留生卒年、籍贯、身份、"
                                "仕履等已有事实，不得为了过长度限制删掉事实。只输出完整 JSON。"},
                ]
                continue
            if normal_retries < 2:
                normal_retries += 1
                messages = messages + [
                    {"role": "assistant", "content": "（上一次输出不合格）"},
                    {"role": "user",
                     "content": f"上一次输出不合格：{last_err}。请修正后重新输出完整 JSON，"
                                "键必须与规范完全一致，不要任何解释。"},
                ]
                continue
            break
    kind = "systemic" if str(last_err).startswith("systemic") else "content"
    return {"ok": False, "error": last_err or "unknown", "kind": kind, "attempts": calls}


def _lost_facts(prev, cur):
    """Facts that existed in the pre-compression draft but vanished afterwards."""
    if not isinstance(prev, dict) or not isinstance(cur, dict):
        return None
    lost = []
    for k in ("birth_year", "death_year"):
        if prev.get(k) is not None and cur.get(k) is None:
            lost.append(k)
    if prev.get("birth_place") and not cur.get("birth_place"):
        lost.append("birth_place")
    if prev.get("aliases") and not cur.get("aliases"):
        lost.append("aliases")
    return ",".join(lost) if lost else None


def _minimal_evidence(out):
    return {"intro": [{"field": "/intro", "claim": "小传基于有限资料整理",
                       "basis": "合理推断", "confidence": out["confidence"].get("intro", 0.0),
                       "sources": []}]}


def load_authors(path):
    rows = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            rows[rec["source_id"]] = rec
    return rows


def poem_counts(poetry_db):
    conn = sqlite3.connect(f"file:{poetry_db}?mode=ro", uri=True)
    return dict(conn.execute(
        "SELECT author_id, COUNT(*) FROM poems_zh_hans GROUP BY author_id"))


def completed_task_ids():
    done = set()
    bdir = os.path.join(ROOT, "output", "batches")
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, required=True)
    ap.add_argument("--rank-start", type=int, default=None)
    ap.add_argument("--rank-window", default=None,
                    help="half-open rank window START:END; never steps past END")
    ap.add_argument("--task-ids", default=None,
                    help="retry mode: only these task ids (author: prefix optional), id ascending")
    ap.add_argument("--no-global-state", action="store_true",
                    help="pipeline mode: do not write manifest.json/checkpoint.json")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--input", default=os.path.join(ROOT, "input/data/authors.jsonl.gz"))
    ap.add_argument("--poetry-db", default=os.path.join(ROOT, "src/poetry.db"))
    args = ap.parse_args()

    batch_id = f"{args.batch:06d}"
    run_id = f"batch-{batch_id}"
    out_dir = os.path.join(ROOT, "output")
    os.makedirs(os.path.join(out_dir, "batches"), exist_ok=True)
    partial_path = os.path.join(out_dir, f".partial-{batch_id}.jsonl")
    cpath = os.path.join(ROOT, "checkpoint.json")
    ckpt = {}
    if os.path.exists(cpath):
        with open(cpath, encoding="utf-8") as fh:
            ckpt = json.load(fh)
    rank_start = args.rank_start
    if rank_start is None:
        rank_start = ckpt.get("next_author_rank") or 0

    authors = load_authors(args.input)
    counts = poem_counts(args.poetry_db)
    order = sorted(authors.values(), key=lambda r: (-counts.get(r["source_id"], 0),
                                                    r["source_id"]))
    done = completed_task_ids()
    partial = {}
    if os.path.exists(partial_path):
        with open(partial_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                o = json.loads(line)
                partial[o["record"]["task_id"]] = o
    retry_ids = None
    if args.task_ids:
        retry_ids = []
        for part in args.task_ids.split(","):
            part = part.strip()
            if not part:
                continue
            if part.count(":"):
                dom, num = part.split(":", 1)
                if dom != "author":
                    sys.exit(f"--task-ids only supports author:*: {part!r}")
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

    picked, skipped = [], 0
    if retry_ids is not None:
        missing = [i for i in retry_ids if i not in authors]
        if missing:
            sys.exit(f"--task-ids not found in extraction shard: {missing}")
        picked = [(idx, authors[i]) for idx, i in enumerate(retry_ids)]
        scan = []
        limit = None
        rank_start = None
        rank_end = None
    elif window:
        rank_start = window[0]
        scan = range(window[0], min(window[1], len(order)))
        limit = None
    else:
        scan = range(rank_start, len(order))
        limit = BATCH_SIZE - len(partial)
    for rank in scan:
        rec = order[rank]
        if rec["task_id"] in done or rec["task_id"] in partial:
            skipped += 1
            continue
        picked.append((rank, rec))
        if limit is not None and len(picked) >= limit:
            break
    if not picked:
        print(json.dumps({"batch": batch_id, "done": True,
                          "message": "no uncompleted authors in range",
                          "window": list(window) if window else None,
                          "rank_start": rank_start}, ensure_ascii=False))
        return
    rank_end = (window[1] - 1) if window else picked[-1][0]
    recs = []
    for _, rec in picked:
        rec["_run_id"] = run_id
        recs.append(rec)

    retry_failed = {}
    failed_path_early = os.path.join(ROOT, "output", "failed.jsonl")
    if retry_ids is not None and os.path.exists(failed_path_early):
        with open(failed_path_early, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    e = json.loads(line)
                    retry_failed[e["task_id"]] = e

    def hint_for(rec):
        if retry_ids is None:
            return None
        prev = retry_failed.get(rec["task_id"], {})
        reason = str(prev.get("reason", ""))
        if "intro 超过 150 字" in reason:
            return ("上一次 intro 为 171 字，超出 21 字硬上限。必须压到 150 字以内，"
                    "且不得删掉生卒年、籍贯、仕履等已有事实；只输出完整 JSON。")
        if "evidence_claims_source_but_empty" in reason:
            return ("evidence 规则：basis 为 合理推断 / 不可考 时 sources 允许为空数组；"
                    "basis 为 史料 / 学界共识 / 原文 时必须给出可定位的 sources（对象，含 type+ref），"
                    "否则请把 basis 降为 合理推断。只输出完整 JSON。")
        if "no json object" in reason or "unbalanced json" in reason:
            return ("只输出裸 JSON：不要 Markdown 围栏、不要任何解释文字、"
                    "确保花括号配对完整，输出必须是单一合法 JSON 对象。")
        return f"上一次失败原因：{reason}。请修正后只输出完整合法的 JSON。"

    gw = Gateway()
    out_dir = os.path.join(ROOT, "output")
    os.makedirs(os.path.join(out_dir, "batches"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "evidence"), exist_ok=True)
    partial_path = os.path.join(out_dir, f".partial-{batch_id}.jsonl")
    tmp_rec = os.path.join(out_dir, f".batch-{batch_id}.jsonl")
    tmp_ev = os.path.join(out_dir, f".evidence-{batch_id}.jsonl")

    results = {"ok": 0, "failed": 0, "content": 0, "systemic": 0, "warnings": 0,
               "schema_failures": 0, "errors": [], "attempts": 0}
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
        rank, rec = item
        if stop.is_set():
            return None
        budget = 8 if retry_ids is not None else 5
        res = annotate_one(gw, rec, counts.get(rec["source_id"], 0),
                           max_calls=budget, hint=hint_for(rec))
        with lock:
            done_n[0] += 1
            results["attempts"] += res.get("attempts", 0)
            if res["ok"]:
                res["_rank"] = rank
                with open(partial_path, "a", encoding="utf-8") as ph:
                    ph.write(json.dumps({"rank": rank, "record": res["record"],
                                         "evidence": res["evidence"]},
                                        ensure_ascii=False, separators=(",", ":")) + "\n")
                    ph.flush(); os.fsync(ph.fileno())
                results["ok"] += 1
                results["warnings"] += len(res.get("warnings") or [])
                consecutive_schema[0] = 0
            else:
                results["failed"] += 1
                kind = res.get("kind", "content")
                results[kind] = results.get(kind, 0) + 1
                results["errors"].append((rec["task_id"], kind, res["error"]))
                if kind == "content":
                    results["schema_failures"] += 1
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
            if n >= 20 and results["failed"] / n > 0.20:
                trigger("batch_failure_rate_gt_20pct")
            if n >= 20 and results["schema_failures"] / n > 0.05:
                trigger("schema_fail_rate_gt_5pct")
            if n % 25 == 0 or n == len(recs):
                print(f"[batch {batch_id}] {n}/{len(recs)} ok={results['ok']} "
                      f"failed={results['failed']} attempts={results['attempts']}",
                      flush=True)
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
                           "detail": f"kind={res.get('kind')}; attempts={res.get('attempts')}; "
                                     f"context={'有' if rec.get('author_description') else '无'}"})

    # 合并历史 partial（被杀后续跑），按 rank 排序后作为本批完整结果
    if os.path.exists(partial_path):
        merged = {}
        with open(partial_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                o = json.loads(line)
                merged[o["record"]["task_id"]] = o
        if merged:
            ordered = sorted(merged.values(), key=lambda o: o["rank"])
            records = [o["record"] for o in ordered]
            evidences = [o["evidence"] for o in ordered]
            rank_end = max(rank_end, ordered[-1]["rank"])

    with open(tmp_rec, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    with open(tmp_ev, "w", encoding="utf-8") as fh:
        for e in evidences:
            fh.write(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n")

    batch_path = os.path.join(out_dir, "batches", f"batch-{batch_id}.jsonl.gz")
    ev_path = os.path.join(out_dir, "evidence", f"evidence-{batch_id}.jsonl.gz")
    with open(tmp_rec, "rb") as src, gzip.open(batch_path, "wb", compresslevel=6) as dst:
        dst.write(src.read())
    with open(tmp_ev, "rb") as src, gzip.open(ev_path, "wb", compresslevel=6) as dst:
        dst.write(src.read())
    os.remove(tmp_rec)
    os.remove(tmp_ev)
    if os.path.exists(partial_path):
        os.remove(partial_path)

    failed_path = os.path.join(out_dir, "failed.jsonl")
    if retry_ids is not None:
        succeeded = {r["task_id"] for r in records}
        by_id = {f["task_id"]: f for f in failed}
        kept = []
        old_entries = {}
        if os.path.exists(failed_path):
            with open(failed_path, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        e = json.loads(line)
                        old_entries[e["task_id"]] = e
        for tid, e in old_entries.items():
            if tid in succeeded:
                continue
            kept.append(by_id.get(tid, e))
        for tid, e in by_id.items():
            if tid not in old_entries:
                kept.append(e)
        with open(failed_path, "w", encoding="utf-8") as fh:
            for e in kept:
                fh.write(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n")
    else:
        with open(failed_path, "a", encoding="utf-8") as fh:
            for f in failed:
                fh.write(json.dumps(f, ensure_ascii=False, separators=(",", ":")) + "\n")

    mpath = os.path.join(ROOT, "manifest.json")
    manifest = {}
    if args.no_global_state:
        manifest = {"batches": []}
    elif os.path.exists(mpath):
        with open(mpath, encoding="utf-8") as fh:
            manifest = json.load(fh)
    inp = json.load(open(os.path.join(ROOT, "input", "manifest.json"), encoding="utf-8"))
    manifest.update({
        "model": MODEL_SLUG,
        "branch": f"model/{MODEL_SLUG}",
        "spec": "cloud-brief-v1.2",
        "created_at": manifest.get("created_at") or now_iso(),
        "updated_at": now_iso(),
        "source": {
            "release": "source-v1",
            "poetry_sha256": inp["poetry_sha256"],
            "annotator_sha256": inp["annotator_sha256"],
            "authors": inp["counts"]["authors"],
            "poems": inp["counts"]["poems"],
            "author_context_nonempty": inp["counts"]["author_context_nonempty_tasks"],
            "author_context_distinct_authors": inp["counts"]["author_context_distinct_authors"],
        },
        "extraction": {"manifest": "input/manifest.json",
                       "script": "input/extract.py",
                       "verified_at": inp["generated_at"]},
    })
    req = gw.requests or 1
    manifest.setdefault("batches", [])
    manifest["batches"] = [b for b in manifest["batches"] if b.get("batch") != batch_id]
    manifest["batches"].append({
        "batch": batch_id,
        "domain": "author",
        "kind": "retry" if retry_ids is not None else "normal",
        "retry_of": [f"author:{i}" for i in retry_ids] if retry_ids is not None else None,
        "order": "poem_count_desc_id",
        "main_sync": MAIN_SYNC,
        "window": list(window) if window else None,
        "rank_start": rank_start,
        "rank_end": rank_end,
        "file": f"output/batches/batch-{batch_id}.jsonl.gz",
        "count": len(records),
        "sha256": sha256_file(batch_path),
        "evidence_file": f"output/evidence/evidence-{batch_id}.jsonl.gz",
        "evidence_count": len(evidences),
        "evidence_sha256": sha256_file(ev_path),
        "requested": len(recs) + len(partial),
        "partial_resumed": len(partial),
        "unattempted": len(unattempted),
        "skipped_completed": skipped,
        "ok": len(records),
        "failed": len(failed),
        "schema_failures": results["schema_failures"],
        "schema_fail_rate": round(results["schema_failures"] / len(recs), 4),
        "reasoning_effort": REASONING_EFFORT,
        "max_tokens": MAX_TOKENS,
        "workers": args.workers,
        "elapsed_sec": round(time.time() - t0, 1),
        "requests": gw.requests,
        "rate_limited_429": gw.rate_limited,
        "rate_limit_rate": round(gw.rate_limited / req, 4),
        "aborted": stop.is_set(),
        "stop_reason": stop_reason[0],
    })
    manifest["coverage"] = manifest.get("coverage") or {
        "authors": {"requested": 0, "ok": 0, "failed": 0},
        "poems": {"requested": 0, "ok": 0, "failed": 0}}
    if "authors" not in manifest["coverage"]:
        manifest["coverage"]["authors"] = {"requested": 0, "ok": 0, "failed": 0}
    if retry_ids is not None:
        manifest["coverage"]["authors"]["ok"] += len(records)
        manifest["coverage"]["authors"]["failed"] -= len(records)
        if manifest["coverage"]["authors"]["failed"] < 0:
            manifest["coverage"]["authors"]["failed"] = 0
    else:
        manifest["coverage"]["authors"]["requested"] += len(recs) + len(partial)
        manifest["coverage"]["authors"]["ok"] += len(records)
        manifest["coverage"]["authors"]["failed"] += len(failed)
    if retry_ids is not None:
        manifest["failed"] = [{"task_id": e["task_id"], "reason": e["reason"]}
                              for e in kept]
    else:
        manifest["failed"] = (manifest.get("failed") or []) + [
            {"task_id": f["task_id"], "reason": f["reason"]} for f in failed]
        manifest["failed"] = manifest["failed"][-500:]
    if not args.no_global_state:
        with open(mpath, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

    attempted = [rank for (rank, _), res in zip(picked, outcomes) if res is not None]
    if stop.is_set() and unattempted:
        next_rank = min(unattempted)
    else:
        next_rank = rank_end + 1
    if args.no_global_state:
        ckpt = {}
    if retry_ids is not None:
        next_rank = ckpt.get("next_author_rank") or 0
    elif window:
        # window mode: the pipeline advances the cursor only after in-order commits
        next_rank = ckpt.get("next_author_rank") or rank_start
    ckpt.update({
        "model": MODEL_SLUG,
        "source_release": "source-v1",
        "extraction_manifest": "input/manifest.json",
        "author_order": "poem_count_desc_id",
        "next_author_rank": next_rank,
        "next_author_id": None,
        "last_batch": args.batch,
        "completed_task_ids": (ckpt.get("completed_task_ids") or 0) + len(records) + len(failed),
        "next_poem_id": ckpt.get("next_poem_id") or 1,
        "updated_at": now_iso(),
    })
    if not args.no_global_state:
        with open(cpath, "w", encoding="utf-8") as fh:
            json.dump(ckpt, fh, ensure_ascii=False, indent=2)
            fh.write("\n")

    report = {
        "batch": batch_id,
        "rank_window": list(window) if window else [rank_start, rank_end],
        "requested": len(recs) + len(partial),
        "partial_resumed": len(partial),
        "unattempted": len(unattempted),
        "skipped_completed": skipped,
        "ok": len(records),
        "failed": len(failed),
        "schema_failures": results["schema_failures"],
        "schema_fail_rate": round(results["schema_failures"] / max(len(recs), 1), 4),
        "requests": gw.requests,
        "rate_limited_429": gw.rate_limited,
        "rate_limit_rate": round(gw.rate_limited / req, 4),
        "workers": args.workers,
        "throughput_per_sec": round(len(recs) / max(time.time() - t0, 1e-6), 4),
        "elapsed_sec": round(time.time() - t0, 1),
        "aborted": stop.is_set(),
        "stop_reason": stop_reason[0],
        "next_author_rank": next_rank,
        "batch_file": f"output/batches/batch-{batch_id}.jsonl.gz",
        "batch_sha256": sha256_file(batch_path),
        "evidence_sha256": sha256_file(ev_path),
        "failure_examples": results["errors"][:5],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if stop.is_set():
        sys.exit(3)


if __name__ == "__main__":
    main()
