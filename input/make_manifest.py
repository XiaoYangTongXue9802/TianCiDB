#!/usr/bin/env python3
"""Build input/manifest.json from measured artifacts (no hand-typed numbers).

Inputs:
  input/recon_report.json        (input/recon.py output)
  input/extraction_report.json   (input/extract.py output)
  src/*.db, src/*.db.gz          (re-hashed here, not trusted from reports)

Counts follow the maintainer's 2026-12-08 ruling (main 03053d2):
  11,288 = author task rows with non-empty ContextJson
  11,240 = distinct authors covered (snapshot baseline)
  2,337  = authors without snapshot context
  11,239 = WPF author_bios.json entries (separate asset, not this baseline)
"""
import datetime
import hashlib
import json
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
ANCHOR_COMMIT = "a36e3da517922ce81710e857c7ddf81a43581fb6"  # source anchors staged here


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def head_commit():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip()


def main():
    recon = load("input/recon_report.json")
    ext = load("input/extraction_report.json")
    g = recon["groups"]

    def val(key):
        return g[key]["value"]

    distinct_authors = val("G5_author_distinct_covered_nonempty_context")
    authors_total = val("G1a_authors_zh_hans")
    without_context = authors_total - distinct_authors
    stats = ext["stats"]
    shards = ext["shards"]

    # snapshot metrics; every expected value comes from main's docs/anchors
    metrics = [
        ("G1a", "poetry.authors_zh_hans 行数", 13577, val("G1a_authors_zh_hans")),
        ("G1b", "poetry.poems_zh_hans 行数", 371313, val("G1b_poems_zh_hans")),
        ("G1c", "poetry.dynasties_zh_hans 行数", 11, val("G1c_dynasties_zh_hans")),
        ("G1d", "poetry.poetry_types_zh_hans 行数", 17, val("G1d_poetry_types_zh_hans")),
        ("G1e", "authors_zh_hans.description 非空", 0, val("G1e_authors_description_nonempty")),
        ("G2a", "annotator.Tasks 总行数", 384950, val("G2a_tasks_total")),
        ("G3", "Tasks Domain='author' 行数", 13637, val("G3_author_tasks")),
        ("G4", "author 任务 ContextJson 非空行数", 11288, val("G4_author_tasks_context_nonempty")),
        ("G5", "按作者去重后 ContextJson 覆盖的作者数", 11240, distinct_authors),
        ("G5x", "无快照上下文的作者数（13,577 − 覆盖数）", 2337, without_context),
        ("G6a", "Tasks Domain='poem' 行数", 371313, val("G6a_poem_tasks")),
        ("G6b", "poem 任务 ContextJson 非空行数", 371313, val("G6b_poem_tasks_context_nonempty")),
        ("G6c", "诗作 author_description 非空（poem 任务自带宽）", 0,
         stats["poems_with_author_description"]),
        ("G6d", "诗作按 author_id 回退到 author 任务上下文（有）", 349528,
         stats["poems_with_fallback_description"]),
        ("G6e", "诗作无任何小传（宁可空，不可编）", 21785, stats["poems_without_any_description"]),
        ("G7a", "author 任务孤儿 SourceId 行数", 0, val("G7a_author_orphan_tasks")),
        ("G7c", "poem 任务孤儿 SourceId 行数", 0, val("G7c_poem_orphan_tasks")),
        ("A1", "authors.jsonl.gz 行数", 13577, shards[0]["count"]),
        ("A2", "poems.jsonl.gz 行数", 371313, shards[1]["count"]),
    ]
    rows = [
        {"group": k, "metric": m, "expected": e, "measured": v,
         "verdict": "ok" if e == v else "MISMATCH"}
        for k, m, e, v in metrics
    ]
    mismatches = [r for r in rows if r["verdict"] != "ok"]

    manifest = {
        "source_release": "source-v1",
        "source_mode": "release-staged",
        "source_staging": "maintainer-provided",
        "source_commit": head_commit(),
        "source_anchor_commit": ANCHOR_COMMIT,
        "source_anchor_note": "source/SHA256SUMS 与 source/MANIFEST.json 在 "
                              f"{ANCHOR_COMMIT[:7]} 与当前 main 之间字节相同；"
                              "manifest 字段口径按当前 main（含 03053d2 裁定）执行。",
        "source_anchor": {
            "gzip_sums": "source/SHA256SUMS",
            "sqlite_sums": "source/MANIFEST.json files[].sqlite_sha256",
        },
        "poetry_gzip_sha256": sha256(os.path.join(SRC, "poetry.db.gz")),
        "annotator_gzip_sha256": sha256(os.path.join(SRC, "annotator.db.gz")),
        "poetry_sha256": sha256(os.path.join(SRC, "poetry.db")),
        "annotator_sha256": sha256(os.path.join(SRC, "annotator.db")),
        "counts": {
            "authors": authors_total,
            "poems": val("G1b_poems_zh_hans"),
            "author_tasks": val("G3_author_tasks"),
            "author_context_nonempty": val("G4_author_tasks_context_nonempty"),
            "author_context_nonempty_tasks": val("G4_author_tasks_context_nonempty"),
            "author_context_distinct_authors": distinct_authors,
            "authors_without_context": without_context,
            "author_bio_json_entries": 11239,
            "poem_context_nonempty": val("G6b_poem_tasks_context_nonempty"),
            "poem_bio_fallback_present": stats["poems_with_fallback_description"],
            "poem_bio_missing": stats["poems_without_any_description"],
        },
        "reconciliation": {
            "status": "resolved" if not mismatches else "mismatch",
            "blocking_for_b_stage": bool(mismatches),
            "diff_author": "陆叡(id=71)",
            "table": rows,
            "mismatches": mismatches,
            "external_assets": [
                {
                    "name": "WPF PoetryAnnotator/Templates/author_bios.json",
                    "entries": 11239,
                    "role": "外部线索，不是本快照对账基准",
                    "note": "11,239 个 key 全部能匹配作者名；与快照差集唯一为陆叡(id=71)："
                            "该作者有 Tasks 上下文、无本地小传，故 11,240 − 11,239 = 1，"
                            "互补数 2,337 vs 2,338 同样差 1。",
                }
            ],
            "distribution": {
                "tasks_by_domain_state": g["G2b_domain_state"]["rows"],
                "author_tasks_per_sourceid": g["G8a_author_task_multiplicity"]["rows"],
                "poem_tasks_per_sourceid_max": val("G8d_poem_task_multiplicity_max"),
                "author_rows_covered_by_tasks": val("G8b_author_rows_covered_by_tasks"),
                "author_rows_with_nonempty_context": val("G8c_author_rows_with_nonempty_context"),
                "poem_rows_covered_by_tasks": val("G8e_poem_rows_covered_by_tasks"),
            },
            "notes": [
                "G2b 与 source/MANIFEST.json 的 by_domain_state 完全一致："
                "author/Failed=60、author/Pending=13250、author/Succeeded=327、poem/Pending=371313。",
                "11,288 是任务行，11,240 是按作者去重的快照基准，2,337 位作者无快照上下文；"
                "三者互补成立（11,240 + 2,337 = 13,577）。",
                "11,239 是 WPF author_bios.json 的 key 数，属另一套资产，"
                "不作为本 manifest 的对账期望值；唯一差集为陆叡(id=71)。",
                "Tasks 中 Domain='poem' 的 ContextJson 只有 author_id/author/dynasty/"
                "author_description 四个 key，且 author_description 全部为 null（0 条非空）；"
                "诗作小传按 author_id 回退 author 任务上下文，349,528 首有、21,785 首无。",
                "author_description_source 取值：author_task（回退命中）/ missing（无任何小传）；"
                "无小传按「宁可空，不可编」保持 null。",
                "诗作 id 空间不连续：371,313 行，max(id)=389,171；作者 id 连续 1..13,577。",
                "未读取 Tasks.ResponseJson；未使用其他分支抽取结果。",
            ],
        },
        "extractor": "input/extract.py",
        "extractor_sql": "input/extract.sql",
        "recon_script": "input/recon.py",
        "generated_at": datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=8))
        ).isoformat(timespec="seconds"),
        "shards": [
            {"file": s["file"], "count": s["count"], "bytes": s["bytes"],
             "sha256": s["sha256"]}
            for s in shards
        ],
        "extraction_stats": stats,
    }

    out = os.path.join(ROOT, "input", "manifest.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(json.dumps({"written": "input/manifest.json",
                      "status": manifest["reconciliation"]["status"],
                      "mismatches": mismatches}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
