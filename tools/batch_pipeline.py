#!/usr/bin/env python3
"""Batch pipeline: at most N batches in flight, commits strictly in batch order.

Design (per maintainer ruling 2026-12-09):
  * each batch is one process with its own partial file, isolated rank window
    [START, END) (`--rank-window`), so windows never overlap;
  * at most `--max-inflight` (default 2) batch processes alive at once;
  * a finished batch may only be committed when every smaller batch number in
    the plan has already been committed; otherwise it is marked
    `ready_uncommitted` and committed later, in order;
  * checkpoint.next_author_rank only moves to the end of the contiguous
    committed window prefix.

Usage:
  python3 tools/batch_pipeline.py \
      --plan "991:6705:6715,992:6715:6725" --workers 4 --max-inflight 2 \
      --ledger /tmp/tc-smoke/output/pipeline.json   # smoke: no git

  add --git to actually `git add`/`git commit` the batch files in this repo.

The batch runner is invoked with --no-global-state so parallel batches never
race on manifest.json / checkpoint.json; this script owns those two files.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TZ = timezone(timedelta(hours=8))
PY = sys.executable or "python3"


def now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def parse_plan(spec):
    plan = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        parts = item.split(":")
        if len(parts) != 3:
            sys.exit(f"bad plan item {item!r}, expected BATCH:START:END")
        b, s, e = (int(x) for x in parts)
        if e <= s:
            sys.exit(f"empty window in {item!r}")
        plan.append({"batch": b, "start": s, "end": e})
    if not plan:
        sys.exit("empty plan")
    plan.sort(key=lambda x: x["batch"])
    return plan


def load_ledger(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return {"batches": {}, "committed": [], "events": []}


def save_ledger(path, led):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(led, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def commit_batch(repo, batch, use_git):
    bid = f"{batch:06d}"
    paths = [f"output/batches/batch-{bid}.jsonl.gz",
             f"output/evidence/evidence-{bid}.jsonl.gz"]
    paths = [p for p in paths if os.path.exists(os.path.join(repo, p))]
    count = 0
    batch_file = os.path.join(repo, paths[0]) if paths else None
    if batch_file:
        import gzip
        with gzip.open(batch_file, "rt", encoding="utf-8") as fh:
            count = sum(1 for line in fh if line.strip())
    if not use_git:
        return {"batch": bid, "count": count, "committed_at": now()}
    subprocess.run(["git", "add"] + paths + ["manifest.json", "checkpoint.json"],
                   cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m",
                    f"data(deepseek-v4.1-flash): batch {bid} ({count})"],
                   cwd=repo, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"],
                                  cwd=repo).decode().strip()
    return {"batch": bid, "count": count, "commit": sha, "committed_at": now()}


def _win_bounds(w):
    """Accept either [start, end] or {"start":..,"end":..}."""
    if isinstance(w, dict):
        return int(w["start"]), int(w["end"])
    return int(w[0]), int(w[1])


def update_checkpoint(repo, committed_windows):
    """Advance next_author_rank only over the contiguous committed prefix."""
    path = os.path.join(repo, "checkpoint.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        ck = json.load(fh)
    ordered = sorted((_win_bounds(w) for w in committed_windows), key=lambda x: x[0])
    end = None
    for start, stop in ordered:
        if end is not None and start > end:
            break
        end = stop if end is None else max(end, stop)
    if end is not None:
        ck["next_author_rank"] = end
        ck["updated_at"] = now()
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(ck, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    return end


PROGRESS_RE = __import__("re").compile(r"\[batch \d+\] (\d+)/(\d+)")


def batch_progress(repo, batch, item):
    """Fraction of the batch's window already handled (0..1]. Log first, partial fallback."""
    bid = f"{batch:06d}"
    log = os.path.join(repo, "output", f".pipeline-{bid}.log")
    if os.path.exists(log):
        try:
            with open(log, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            matches = PROGRESS_RE.findall(text)
            if matches:
                done, total = (int(x) for x in matches[-1])
                if total:
                    return min(done / total, 1.0)
        except OSError:
            pass
    partial = os.path.join(repo, "output", f".partial-{bid}.jsonl")
    window = max(item["end"] - item["start"], 1)
    if os.path.exists(partial):
        try:
            with open(partial, encoding="utf-8") as fh:
                return min(sum(1 for _ in fh) / window, 1.0)
        except OSError:
            pass
    return 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-inflight", type=int, default=2,
                    help="hard cap on concurrent batches")
    ap.add_argument("--topup-at", type=float, default=0.9,
                    help="start the next batch only when the oldest in-flight batch "
                         "has finished at least this fraction of its window (default 0.9)")
    ap.add_argument("--repo", default=ROOT)
    ap.add_argument("--ledger", default=None)
    ap.add_argument("--git", action="store_true")
    ap.add_argument("--stagger", default="", help="BATCH:SECONDS e.g. 991:25")
    args = ap.parse_args()

    repo = os.path.abspath(args.repo)
    plan = parse_plan(args.plan)
    ledger_path = args.ledger or os.path.join(repo, "output", "pipeline.json")
    led = load_ledger(ledger_path)
    stagger = {}
    if args.stagger:
        for item in args.stagger.split(","):
            b, s = item.split(":")
            stagger[int(b)] = float(s)

    procs = {}
    results = {}
    pending = list(plan)
    t0 = time.time()

    while pending or procs:
        # start policy: one batch normally; a second is a sparse top-up that only
        # starts once the oldest in-flight batch is nearly done (--topup-at).
        may_start = False
        if pending and not procs:
            may_start = True                      # avoid an idle gap
        elif pending and len(procs) < args.max_inflight:
            oldest = min(procs.values(), key=lambda st: st["started_at"])
            if batch_progress(repo, oldest["item"]["batch"], oldest["item"]) >= args.topup_at:
                may_start = True
        if may_start and pending and len(procs) < args.max_inflight:
            item = pending[0]
            b = item["batch"]
            if time.time() - t0 >= stagger.get(b, 0):
                pending.pop(0)
                cmd = [PY, "-u", os.path.join(repo, "tools", "annotate_authors.py"),
                       "--batch", str(b), "--workers", str(args.workers),
                       "--rank-window", f"{item['start']}:{item['end']}",
                       "--no-global-state"]
                log = os.path.join(repo, "output", f".pipeline-{b:06d}.log")
                os.makedirs(os.path.dirname(log), exist_ok=True)
                fh = open(log, "w", encoding="utf-8")
                proc = subprocess.Popen(cmd, cwd=repo, stdout=fh, stderr=subprocess.STDOUT)
                procs[b] = {"proc": proc, "fh": fh, "item": item, "started": now(),
                            "started_at": time.time()}
                led["events"].append({"event": "start", "batch": f"{b:06d}",
                                      "window": [item["start"], item["end"]], "at": now()})
                save_ledger(ledger_path, led)

        # reap
        for b in list(procs):
            st = procs[b]
            rc = st["proc"].poll()
            if rc is None:
                continue
            st["fh"].close()
            results[b] = {"rc": rc, "item": st["item"], "finished_at": now()}
            led["events"].append({"event": "exit", "batch": f"{b:06d}",
                                  "rc": rc, "at": now()})
            del procs[b]
            save_ledger(ledger_path, led)

        # commit in strict batch order
        committed_numbers = {int(x["batch"]) for x in led["committed"]}
        for b in sorted(results):
            if b in committed_numbers:
                continue
            smaller = [p["batch"] for p in plan if p["batch"] < b]
            if not all(x in committed_numbers for x in smaller):
                led["batches"][f"{b:06d}"] = {"status": "ready_uncommitted",
                                              "rc": results[b]["rc"],
                                              "window": [results[b]["item"]["start"],
                                                         results[b]["item"]["end"]]}
                continue
            if results[b]["rc"] != 0:
                led["batches"][f"{b:06d}"] = {"status": "stopped", "rc": results[b]["rc"]}
                committed_numbers.add(b)  # unblock ordering accounting
                continue
            entry = commit_batch(repo, b, args.git)
            entry["window"] = [results[b]["item"]["start"], results[b]["item"]["end"]]
            led["committed"].append(entry)
            committed_numbers.add(b)
            led["batches"][f"{b:06d}"] = {"status": "committed", "commit": entry.get("commit"),
                                          "count": entry["count"],
                                          "window": entry["window"]}
            led["events"].append({"event": "commit", "batch": f"{b:06d}",
                                  "at": now()})
            save_ledger(ledger_path, led)
            if results[b]["rc"] != 0:
                print(f"batch {b} exited rc={results[b]['rc']}; stopping pipeline",
                      file=sys.stderr)
                for p in procs.values():
                    p["proc"].terminate()
                pending = []
        time.sleep(1)

    end = update_checkpoint(repo, [c["window"] for c in led["committed"]])
    led["next_author_rank"] = end
    save_ledger(ledger_path, led)
    print(json.dumps({
        "committed": led["committed"],
        "ready_uncommitted": [k for k, v in led["batches"].items()
                              if v.get("status") == "ready_uncommitted"],
        "next_author_rank": end,
        "ledger": ledger_path,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
