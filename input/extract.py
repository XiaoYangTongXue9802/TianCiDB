#!/usr/bin/env python3
"""A-stage extractor for TianCiDB source-v1.

Reads src/poetry.db + src/annotator.db (read-only), writes:
  input/data/authors.jsonl.gz   (13,577 rows)
  input/data/poems.jsonl.gz     (371,313 rows)

Rules enforced here:
  * author rows: one per authors_zh_hans row, LEFT JOIN a single deduped author task
    (ContextJson non-empty first, State='Failed' last, max Id on ties);
  * poem rows: one per poems_zh_hans row, content kept as the parsed JSON array
    (never joined, never split into several records, never text-edited);
  * Tasks.ResponseJson is never read;
  * no absolute host paths are written into output rows.
"""
import gzip
import hashlib
import json
import os
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POETRY = os.path.join(ROOT, "src", "poetry.db")
ANNOTATOR = os.path.join(ROOT, "src", "annotator.db")
SCRATCH = os.path.join(ROOT, "src", "work.db")
OUTDIR = os.path.join(ROOT, "input", "data")
EXPECT_AUTHORS = 13577
EXPECT_POEMS = 371313

NE_CTX = "ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''"
DEDUP_ORDER = (
    "CASE WHEN " + NE_CTX + " THEN 0 ELSE 1 END, "
    "CASE WHEN State='Failed' THEN 1 ELSE 0 END, "
    "Id DESC"
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_scratch():
    if os.path.exists(SCRATCH):
        os.remove(SCRATCH)
    src = sqlite3.connect(f"file:{ANNOTATOR}?mode=ro", uri=True)
    dst = sqlite3.connect(SCRATCH)
    dst.execute("PRAGMA journal_mode=OFF")
    dst.execute("PRAGMA synchronous=OFF")
    for domain, table in (("author", "author_ctx"), ("poem", "poem_ctx")):
        dst.execute(
            f"CREATE TABLE {table} (Id INTEGER PRIMARY KEY, SourceId INTEGER, "
            "StableKey TEXT, State TEXT, ContextJson TEXT)"
        )
        rows = src.execute(
            f"SELECT Id, SourceId, StableKey, State, ContextJson FROM ("
            f"  SELECT Id, SourceId, StableKey, State, ContextJson,"
            f"    ROW_NUMBER() OVER (PARTITION BY SourceId ORDER BY {DEDUP_ORDER}) AS rn"
            f"  FROM main.Tasks WHERE Domain=?) WHERE rn=1",
            (domain,),
        ).fetchall()
        dst.executemany(f"INSERT INTO {table} VALUES (?,?,?,?,?)", rows)
        dst.execute(f"CREATE INDEX idx_{table}_src ON {table}(SourceId)")
        print(f"[scratch] {table}: {len(rows)} deduped tasks", file=sys.stderr)
    dst.commit()
    return dst, src


def ctx_fields(raw):
    """Parse a ContextJson blob defensively; never trust shape."""
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def main():
    t0 = time.time()
    os.makedirs(OUTDIR, exist_ok=True)
    scratch, src = build_scratch()
    scratch.execute("ATTACH DATABASE ? AS poi", (f"file:{POETRY}?mode=ro",))
    scratch.row_factory = sqlite3.Row

    stats = {
        "authors": 0, "poems": 0,
        "authors_with_description": 0, "authors_with_context": 0,
        "poems_with_author_description": 0, "poems_with_fallback_description": 0,
        "poems_without_any_description": 0,
        "poems_content_parse_failures": 0,
        "authors_missing_task": 0, "poems_missing_task": 0,
    }

    authors_path = os.path.join(OUTDIR, "authors.jsonl.gz")
    sql_a = f"""
        SELECT a.id, a.name, a.dynasty_id, d.name AS dynasty,
               t.Id AS task_row_id, t.StableKey AS stable_key, t.ContextJson AS context_json
        FROM poi.authors_zh_hans a
        LEFT JOIN poi.dynasties_zh_hans d ON d.id = a.dynasty_id
        LEFT JOIN author_ctx t ON t.SourceId = a.id
        ORDER BY a.id
    """
    with gzip.open(authors_path, "wt", encoding="utf-8", compresslevel=6) as fh:
        for r in scratch.execute(sql_a):
            ctx = ctx_fields(r["context_json"])
            desc = ctx.get("author_description")
            if not isinstance(desc, str) or not desc.strip():
                desc = None
            if r["task_row_id"] is None:
                stats["authors_missing_task"] += 1
            rec = {
                "task_id": f"author:{r['id']}",
                "source_id": r["id"],
                "domain": "author",
                "stable_key": r["stable_key"],
                "name": r["name"],
                "dynasty_id": r["dynasty_id"],
                "dynasty": r["dynasty"],
                "author_description": desc,
                "context_source": ctx.get("source"),
                "task_row_id": r["task_row_id"],
            }
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            stats["authors"] += 1
            if desc:
                stats["authors_with_description"] += 1
            if r["context_json"]:
                stats["authors_with_context"] += 1

    poems_path = os.path.join(OUTDIR, "poems.jsonl.gz")
    sql_p = """
        SELECT p.id, p.title, p.content, p.content_hash, p.author_id, p.dynasty_id,
               p.type_id, a.name AS author, d.name AS dynasty, ty.name AS type_name,
               pt.StableKey AS stable_key, pt.ContextJson AS poem_context,
               at.ContextJson AS author_context
        FROM poi.poems_zh_hans p
        LEFT JOIN poi.authors_zh_hans a ON a.id = p.author_id
        LEFT JOIN poi.dynasties_zh_hans d ON d.id = p.dynasty_id
        LEFT JOIN poi.poetry_types_zh_hans ty ON ty.id = p.type_id
        LEFT JOIN poem_ctx pt ON pt.SourceId = p.id
        LEFT JOIN author_ctx at ON at.SourceId = p.author_id
        ORDER BY p.id
    """
    with gzip.open(poems_path, "wt", encoding="utf-8", compresslevel=6) as fh:
        for r in scratch.execute(sql_p):
            pctx = ctx_fields(r["poem_context"])
            actx = ctx_fields(r["author_context"])
            desc = pctx.get("author_description")
            desc_src = "poem_context"
            if not isinstance(desc, str) or not desc.strip():
                desc = actx.get("author_description")
                desc_src = "author_task"
                if isinstance(desc, str) and desc.strip():
                    stats["poems_with_fallback_description"] += 1
            if not isinstance(desc, str) or not desc.strip():
                desc, desc_src = None, "missing"
                stats["poems_without_any_description"] += 1
            elif desc_src == "poem_context":
                stats["poems_with_author_description"] += 1

            raw_content = r["content"]
            try:
                lines = json.loads(raw_content)
            except (ValueError, TypeError):
                lines = None
            if not isinstance(lines, list):
                # keep the record but mark it; do not fabricate content
                stats["poems_content_parse_failures"] += 1
                content_out, line_count = raw_content, None
            else:
                content_out = lines
                line_count = len(lines)

            rec = {
                "task_id": f"poem:{r['id']}",
                "source_id": r["id"],
                "domain": "poem",
                "stable_key": r["stable_key"],
                "title": r["title"],
                "content": content_out,
                "line_count": line_count,
                "content_hash": r["content_hash"],
                "author_id": r["author_id"],
                "author": r["author"],
                "dynasty_id": r["dynasty_id"],
                "dynasty": r["dynasty"],
                "type_id": r["type_id"],
                "type_name": r["type_name"],
                "author_description": desc,
                "author_description_source": desc_src,
            }
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            stats["poems"] += 1

    report = {
        "stats": stats,
        "assertions": {
            "authors_count": stats["authors"] == EXPECT_AUTHORS,
            "poems_count": stats["poems"] == EXPECT_POEMS,
            "content_all_parsed": stats["poems_content_parse_failures"] == 0,
        },
        "shards": [
            {"file": "input/data/authors.jsonl.gz", "count": stats["authors"],
             "bytes": os.path.getsize(authors_path), "sha256": sha256_file(authors_path)},
            {"file": "input/data/poems.jsonl.gz", "count": stats["poems"],
             "bytes": os.path.getsize(poems_path), "sha256": sha256_file(poems_path)},
        ],
        "elapsed_sec": round(time.time() - t0, 1),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not all(report["assertions"].values()):
        print("ASSERTION FAILED", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
