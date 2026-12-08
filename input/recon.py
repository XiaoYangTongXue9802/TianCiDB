#!/usr/bin/env python3
"""A-stage reconciliation: attach poetry.db + annotator.db, run 8 metric groups.

Read-only w.r.t. both source DBs. Builds TEMP tables with indexes so joins are
index lookups instead of a 371k x 385k cross product. Never reads ResponseJson.
"""
import json
import sqlite3
import sys
import time

POETRY = sys.argv[1] if len(sys.argv) > 1 else "src/poetry.db"
ANNOTATOR = sys.argv[2] if len(sys.argv) > 2 else "src/annotator.db"


def main():
    conn = sqlite3.connect(f"file:{ANNOTATOR}?mode=ro", uri=True)
    conn.execute("ATTACH DATABASE ? AS poi", (f"file:{POETRY}?mode=ro",))
    conn.row_factory = sqlite3.Row
    out = {"groups": {}, "timings_ms": {}}

    # --- schema snapshot ---
    out["schema"] = {}
    for db, name in (("poi", "authors_zh_hans"), ("poi", "poems_zh_hans"), ("main", "Tasks")):
        out["schema"][f"{db}.{name}"] = [
            dict(r) for r in conn.execute(f"PRAGMA {db}.table_info({name})")
        ]

    t0 = time.time()
    conn.execute("CREATE TEMP TABLE t_author AS SELECT Id, SourceId, State, ContextJson, StableKey "
                 "FROM main.Tasks WHERE Domain='author'")
    conn.execute("CREATE INDEX temp.idx_ta ON t_author(SourceId)")
    conn.execute("CREATE TEMP TABLE t_poem AS SELECT Id, SourceId, State, ContextJson, StableKey "
                 "FROM main.Tasks WHERE Domain='poem'")
    conn.execute("CREATE INDEX temp.idx_tp ON t_poem(SourceId)")
    out["timings_ms"]["build_temp_tables"] = round((time.time() - t0) * 1000)

    def g(name, sql, params=()):
        t = time.time()
        try:
            cur = conn.execute(sql, params)
            val = cur.fetchone()
            out["groups"][name] = {
                "sql": " ".join(sql.split()),
                "value": None if val is None else (val[0] if len(val) == 1 else list(val)),
                "ms": round((time.time() - t) * 1000),
            }
        except Exception as exc:  # noqa: BLE001
            out["groups"][name] = {"sql": " ".join(sql.split()),
                                   "error": f"{type(exc).__name__}: {exc}"}

    def g_rows(name, sql, params=()):
        t = time.time()
        try:
            cur = conn.execute(sql, params)
            out["groups"][name] = {"sql": " ".join(sql.split()),
                                   "rows": [dict(r) for r in cur.fetchall()],
                                   "ms": round((time.time() - t) * 1000)}
        except Exception as exc:  # noqa: BLE001
            out["groups"][name] = {"sql": " ".join(sql.split()),
                                   "error": f"{type(exc).__name__}: {exc}"}

    # G1 library-level table counts
    g("G1a_authors_zh_hans", "SELECT COUNT(*) FROM poi.authors_zh_hans")
    g("G1b_poems_zh_hans", "SELECT COUNT(*) FROM poi.poems_zh_hans")
    g("G1c_dynasties_zh_hans", "SELECT COUNT(*) FROM poi.dynasties_zh_hans")
    g("G1d_poetry_types_zh_hans", "SELECT COUNT(*) FROM poi.poetry_types_zh_hans")
    g("G1e_authors_description_nonempty",
      "SELECT COUNT(*) FROM poi.authors_zh_hans WHERE description IS NOT NULL AND TRIM(description) <> ''")

    # G2 Tasks total + domain x state distribution
    g("G2a_tasks_total", "SELECT COUNT(*) FROM main.Tasks")
    g_rows("G2b_domain_state",
           "SELECT Domain, State, COUNT(*) AS n FROM main.Tasks GROUP BY Domain, State ORDER BY Domain, State")

    # G3 author task rows
    g("G3_author_tasks", "SELECT COUNT(*) FROM t_author")

    # G4 author tasks with non-empty ContextJson
    g("G4_author_tasks_context_nonempty",
      "SELECT COUNT(*) FROM t_author WHERE ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''")

    # G5 DISTINCT authors covered by non-empty ContextJson (the 11,239 question)
    g("G5_author_distinct_covered_nonempty_context",
      "SELECT COUNT(DISTINCT SourceId) FROM t_author WHERE ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''")
    g("G5b_author_distinct_covered_joined",
      "SELECT COUNT(DISTINCT a.id) FROM poi.authors_zh_hans a JOIN t_author t ON t.SourceId=a.id "
      "WHERE t.ContextJson IS NOT NULL AND TRIM(t.ContextJson) <> ''")
    g("G5c_author_distinct_all_joined",
      "SELECT COUNT(DISTINCT a.id) FROM poi.authors_zh_hans a JOIN t_author t ON t.SourceId=a.id")

    # G6 poem tasks / context
    g("G6a_poem_tasks", "SELECT COUNT(*) FROM t_poem")
    g("G6b_poem_tasks_context_nonempty",
      "SELECT COUNT(*) FROM t_poem WHERE ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''")
    g("G6c_poem_distinct_covered_joined",
      "SELECT COUNT(DISTINCT p.id) FROM poi.poems_zh_hans p JOIN t_poem t ON t.SourceId=p.id")

    # G7 orphan SourceId counts
    g("G7a_author_orphan_tasks",
      "SELECT COUNT(*) FROM t_author t WHERE NOT EXISTS (SELECT 1 FROM poi.authors_zh_hans a WHERE a.id=t.SourceId)")
    g("G7b_author_orphan_distinct_sourceid",
      "SELECT COUNT(DISTINCT SourceId) FROM t_author t WHERE NOT EXISTS "
      "(SELECT 1 FROM poi.authors_zh_hans a WHERE a.id=t.SourceId)")
    g("G7c_poem_orphan_tasks",
      "SELECT COUNT(*) FROM t_poem t WHERE NOT EXISTS (SELECT 1 FROM poi.poems_zh_hans p WHERE p.id=t.SourceId)")
    g("G7d_poem_orphan_distinct_sourceid",
      "SELECT COUNT(DISTINCT SourceId) FROM t_poem t WHERE NOT EXISTS "
      "(SELECT 1 FROM poi.poems_zh_hans p WHERE p.id=t.SourceId)")

    # G8 multiplicity + extraction-relevant coverage
    g_rows("G8a_author_task_multiplicity",
           "SELECT n AS tasks_per_sourceid, COUNT(*) AS sourceids FROM "
           "(SELECT SourceId, COUNT(*) AS n FROM t_author GROUP BY SourceId) GROUP BY n ORDER BY n")
    g("G8b_author_rows_covered_by_tasks",
      "SELECT COUNT(*) FROM poi.authors_zh_hans a WHERE EXISTS "
      "(SELECT 1 FROM t_author t WHERE t.SourceId=a.id)")
    g("G8c_author_rows_with_nonempty_context",
      "SELECT COUNT(*) FROM poi.authors_zh_hans a WHERE EXISTS "
      "(SELECT 1 FROM t_author t WHERE t.SourceId=a.id AND t.ContextJson IS NOT NULL AND TRIM(t.ContextJson) <> '')")
    g("G8d_poem_task_multiplicity_max",
      "SELECT MAX(n) FROM (SELECT COUNT(*) AS n FROM t_poem GROUP BY SourceId)")
    g("G8e_poem_rows_covered_by_tasks",
      "SELECT COUNT(*) FROM poi.poems_zh_hans p WHERE EXISTS (SELECT 1 FROM t_poem t WHERE t.SourceId=p.id)")

    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
