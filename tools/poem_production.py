#!/usr/bin/env python3
"""Drive poem annotation batches back-to-back until the corpus is covered.

Runs tools/annotate_poems.py sequentially (global checkpoint cursor), validates each
finished batch with tools/validate_output.py, optionally commits it, then starts the
next batch. State lives in checkpoint.json, so killing the supervisor is safe: a
restart resumes from the cursor.

Usage:
  setsid nohup python3 tools/poem_production.py --workers 24 --commit \
      > output/poems/supervisor.log 2>&1 < /dev/null &

Stop: create output/poems/STOP (checked between batches), or kill the process.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output/poems")
LOG = os.path.join(OUT, "production.log")
CKPT = os.path.join(ROOT, "checkpoint.json")
MANIFEST = os.path.join(ROOT, "manifest.json")
INPUT = os.path.join(ROOT, "input/data/poems.jsonl.gz")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def log(msg, logfile=None):
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def read_ckpt():
    with open(CKPT, encoding="utf-8") as fh:
        return json.load(fh)


def total_poems():
    with open(MANIFEST, encoding="utf-8") as fh:
        return int(json.load(fh)["source"]["poems"])


def run(cmd, logfile, env=None):
    with open(logfile, "a", encoding="utf-8") as fh:
        return subprocess.run(cmd, cwd=ROOT, env=env, stdout=fh,
                              stderr=subprocess.STDOUT).returncode


def validate(batch_id):
    b = os.path.join(OUT, f"batches/batch-{batch_id}.jsonl.gz")
    e = os.path.join(OUT, f"evidence/evidence-{batch_id}.jsonl.gz")
    if not (os.path.exists(b) and os.path.exists(e)):
        return {"valid": False, "error": "missing batch/evidence file"}
    cmd = [sys.executable, "tools/validate_output.py", "--batch", b,
           "--domain", "poem", "--evidence", e, "--input", INPUT,
           "--strict", "--json"]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    try:
        return json.loads(p.stdout)
    except Exception:
        return {"valid": False, "raw": (p.stdout or "")[-500:], "stderr": p.stderr[-500:]}


def commit_batch(batch_id, count):
    paths = [
        f"output/poems/batches/batch-{batch_id}.jsonl.gz",
        f"output/poems/evidence/evidence-{batch_id}.jsonl.gz",
        "output/poems/failed.jsonl",
        "output/poems/manual_queue.jsonl",
        "manifest.json",
        "checkpoint.json",
        "tools/poem_production.py",
    ]
    subprocess.run(["git", "add"] + paths, cwd=ROOT, check=False)
    msg = f"data(deepseek-v4.1-flash): poem batch {batch_id} ({count})"
    return subprocess.run(["git", "commit", "-q", "-m", msg],
                          cwd=ROOT, check=False).returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=24)
    ap.add_argument("--batch-size", type=int, default=500)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--max-batches", type=int, default=0,
                    help="stop after N batches (0 = until corpus done)")
    ap.add_argument("--stop-file", default=os.path.join(OUT, "STOP"))
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    lock_path = os.path.join(OUT, ".supervisor.lock")
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(lock_fd, str(os.getpid()).encode())
    except FileExistsError:
        with open(lock_path, encoding="utf-8") as fh:
            pid = fh.read().strip()
        alive = False
        if pid.isdigit():
            alive = os.path.exists(f"/proc/{pid}")
        if alive:
            raise SystemExit(f"another poem_production.py is running (pid {pid})")
        os.remove(lock_path)
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(lock_fd, str(os.getpid()).encode())
    env = os.environ.copy()
    env.update(TZ="Asia/Shanghai", TC_MODEL="om/chat",
               TC_POEM_TIMEOUT=str(args.timeout), TC_POEM_ATTEMPTS="3",
               TC_POEM_BATCH_SIZE=str(args.batch_size))
    total = total_poems()
    log(f"supervisor start workers={args.workers} batch_size={args.batch_size} "
        f"total_poems={total} commit={args.commit}")
    n_batches = 0
    same_rank_tries = 0

    while True:
        if os.path.exists(args.stop_file):
            log(f"STOP file present ({args.stop_file}); exiting")
            break
        ck = read_ckpt()
        rank = int(ck.get("next_poem_rank") or 0)
        if rank >= total:
            log(f"corpus complete: next_poem_rank={rank} >= {total}")
            break
        batch = int(ck.get("last_batch") or 0) + 1
        batch_id = f"{batch:06d}"
        log(f"batch {batch_id} start rank={rank} workers={args.workers}")
        t0 = time.time()
        rc = run([sys.executable, "tools/annotate_poems.py", "--batch", str(batch),
                  "--workers", str(args.workers)], LOG, env)
        elapsed = round(time.time() - t0, 1)
        ck2 = read_ckpt()
        rank2 = int(ck2.get("next_poem_rank") or 0)
        progressed = rank2 > rank
        log(f"batch {batch_id} exit={rc} elapsed={elapsed}s rank {rank} -> {rank2}")

        aborted_with_progress = rc == 3 and progressed
        if aborted_with_progress:
            log(f"batch {batch_id} aborted mid-batch with progress; validating partial batch")
        if not progressed or (rc != 0 and not aborted_with_progress):
            same_rank_tries += 1
            log(f"batch {batch_id} produced no progress (try {same_rank_tries})")
            if same_rank_tries >= 2:
                log("two consecutive no-progress runs; stopping for inspection")
                break
            time.sleep(120)
            continue
        same_rank_tries = 0

        v = validate(batch_id)
        log(f"batch {batch_id} validate valid={v.get('valid')} "
            f"records={v.get('records')} errors={v.get('error_count')} "
            f"warnings={v.get('warning_count')}")
        if not v.get("valid"):
            log(f"batch {batch_id} validation failed; stopping for inspection")
            break
        entry = None
        with open(MANIFEST, encoding="utf-8") as fh:
            for b in json.load(fh).get("batches", []):
                if b.get("batch") == batch_id:
                    entry = b
        if args.commit:
            r = commit_batch(batch_id, entry.get("count") if entry else None)
            log(f"batch {batch_id} git commit rc={r}")
        if entry and entry.get("aborted"):
            log(f"batch {batch_id} ABORTED reason={entry.get('stop_reason')}; "
                f"backing off 600s")
            time.sleep(600)
        n_batches += 1
        if args.max_batches and n_batches >= args.max_batches:
            log(f"reached --max-batches {args.max_batches}; exiting")
            break

    log("supervisor exit")
    try:
        os.remove(lock_path)
    except OSError:
        pass


if __name__ == "__main__":
    main()
