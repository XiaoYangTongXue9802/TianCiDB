#!/usr/bin/env python3
"""Derive output/poems/eligibility.jsonl from annotated poem batches.

Deterministic, no model calls:
  content_kind  <- output.content_kind
  game_eligible <- content_kind in {诗,词,曲}
  attribution   <- 无名氏 when the source author is anonymous, 存疑 when the same
                   content_hash is also attributed to a different author, else 确定
  reason        <- short human-readable rationale

Safe to re-run at any time; it only reads batch files and the extracted input.
"""
import argparse
import gzip
import json
import os
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAYABLE = {"诗", "词", "曲"}
ANON_PREFIX = ("无名氏", "无名", "佚名", "不详", "阙名")


def load_source(path):
    meta = {}
    by_hash = defaultdict(list)
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            meta[r["task_id"]] = r
            if r.get("content_hash"):
                by_hash[r["content_hash"]].append(
                    (r.get("author_id"), r.get("author") or ""))
    return meta, by_hash


def load_batches(bdir):
    out = {}
    for name in sorted(os.listdir(bdir)):
        if not name.endswith(".jsonl.gz"):
            continue
        with gzip.open(os.path.join(bdir, name), "rt", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    rec = json.loads(line)
                    out[rec["task_id"]] = rec
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=os.path.join(ROOT, "input/data/poems.jsonl.gz"))
    ap.add_argument("--batches", default=os.path.join(ROOT, "output/poems/batches"))
    ap.add_argument("--out", default=os.path.join(ROOT, "output/poems/eligibility.jsonl"))
    args = ap.parse_args()

    source, by_hash = load_source(args.input)
    recs = load_batches(args.batches)

    rows = []
    stats = {"确定": 0, "存疑": 0, "无名氏": 0, "误署": 0}
    kinds = defaultdict(int)
    playable = 0
    for task_id in sorted(recs, key=lambda t: int(t.split(":")[1])):
        rec = recs[task_id]
        if not rec.get("ok") or not rec.get("output"):
            continue
        src = source.get(task_id) or {}
        kind = rec["output"].get("content_kind")
        kinds[kind] += 1
        eligible = kind in PLAYABLE
        playable += bool(eligible)
        author = (src.get("author") or "").strip()
        others = [(aid, an) for aid, an in by_hash.get(src.get("content_hash"), [])
                  if aid != src.get("author_id")]
        reason_parts = []
        if author.startswith(ANON_PREFIX):
            attribution = "无名氏"
            reason_parts.append(f"作者不详（源库署“{author}”）")
        elif others:
            attribution = "存疑"
            aid, an = others[0]
            reason_parts.append(f"同文另见 author:{aid}（{an}）")
        else:
            attribution = "确定"
        stats[attribution] += 1
        if eligible:
            reason_parts.append(f"文体为{kind}，可入题库")
        else:
            reason_parts.append(f"文体为{kind}，不是诗/词/曲，不入题库")
        rows.append({
            "task_id": task_id,
            "content_kind": kind,
            "game_eligible": eligible,
            "attribution": attribution,
            "reason": "；".join(reason_parts),
        })

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, args.out)
    print(json.dumps({
        "rows": len(rows),
        "game_eligible": playable,
        "not_eligible": len(rows) - playable,
        "attribution": stats,
        "content_kind": dict(sorted(kinds.items(), key=lambda kv: -kv[1])),
        "out": os.path.relpath(args.out, ROOT),
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
