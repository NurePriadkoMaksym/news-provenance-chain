"""ЛР 4, E5 (крок 5): заміри централізованого варіанту і демонстрація непомітної зміни даних оператором.

    uvicorn centralized.app:app --port 8100
    python bench/centralized_bench.py latency   -> raw/central_latency.json
    python bench/centralized_bench.py load      -> raw/central_load.json   (10/50/100/200 користувачів x 5)
    python bench/centralized_bench.py tamper    -> raw/central_tamper.json
"""
import argparse
import json
import sqlite3
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bench.common import articles, save, summary  # noqa: E402

API = "http://127.0.0.1:8100"


def latency(args):
    s = requests.Session()
    key = "pub-latency"
    s.post(f"{API}/c/publishers", json={"name": "Latency"}, headers={"x-api-key": key})
    texts = articles(args.n, seed=11)
    rows = {"register+score": [], "read": [], "openRound": [], "stake": [], "finalize": []}
    for i, t in enumerate(texts):
        t0 = time.perf_counter()
        r = s.post(f"{API}/c/articles", json={"text": t + f"\n[{uuid.uuid4().hex}]"}, headers={"x-api-key": key})
        r.raise_for_status()
        aid = r.json()["id"]
        t1 = time.perf_counter()
        s.get(f"{API}/c/articles/{aid}").raise_for_status()
        t2 = time.perf_counter()
        s.post(f"{API}/c/articles/{aid}/round").raise_for_status()
        t3 = time.perf_counter()
        s.post(f"{API}/c/articles/{aid}/stake", json={"side": 1, "amount": 2}, headers={"x-api-key": "verA"}).raise_for_status()
        t4 = time.perf_counter()
        s.post(f"{API}/c/articles/{aid}/stake", json={"side": 2, "amount": 1}, headers={"x-api-key": "verB"}).raise_for_status()
        t5 = time.perf_counter()
        s.post(f"{API}/c/articles/{aid}/finalize?force=true").raise_for_status()
        t6 = time.perf_counter()
        for k, v in zip(rows, (t1 - t0, t2 - t1, t3 - t2, t4 - t3, t6 - t5)):
            rows[k].append(v * 1000)
    save("central_latency.json", {"n": args.n, "ms": rows, "summary": {k: summary(v) for k, v in rows.items()}})
    for k, v in rows.items():
        print(f"{k:15s} p50={summary(v)['p50']:.2f} ms p95={summary(v)['p95']:.2f} ms")


def load(args):
    texts = articles(sum(args.levels) * args.reps + 10, seed=12)
    k = 0
    out = {"levels": []}
    for n in args.levels:
        keys = [f"loadpub-{i}" for i in range(n)]
        for key in keys:
            requests.post(f"{API}/c/publishers", json={"name": key}, headers={"x-api-key": key})
        for rep in range(args.reps):
            barrier = threading.Barrier(n)
            batch = [texts[k + i] + f"\n[{uuid.uuid4().hex}]" for i in range(n)]
            k += n

            def user(i):
                s = requests.Session()
                barrier.wait()
                t0 = time.perf_counter()
                try:
                    r = s.post(f"{API}/c/articles", json={"text": batch[i]}, headers={"x-api-key": keys[i]}, timeout=120)
                    r.raise_for_status()
                    s.get(f"{API}/c/articles/{r.json()['id']}", timeout=120).raise_for_status()
                    return {"ok": True, "total": time.perf_counter() - t0, "t0": t0, "t1": time.perf_counter()}
                except Exception as e:  # noqa: BLE001
                    return {"ok": False, "error": str(e)[:120]}
            with ThreadPoolExecutor(n) as ex:
                res = list(ex.map(user, range(n)))
            ok = [r for r in res if r["ok"]]
            tput = len(ok) / (max(r["t1"] for r in ok) - min(r["t0"] for r in ok)) if ok else 0
            out["levels"].append({"users": n, "rep": rep, "ok": len(ok), "failed": n - len(ok), "throughput_per_s": tput, "total": summary([r["total"] for r in ok])})
            print(f"users={n:4d} rep={rep} ok={len(ok)}/{n} tput={tput:.1f}/s p50={out['levels'][-1]['total']['p50']:.3f}s", flush=True)
    save("central_load.json", out)


def tamper(args):
    """The operator (DB admin) silently rewrites a score, a verdict and the audit trail. A reader cannot tell."""
    s = requests.Session()
    key = "pub-tamper"
    s.post(f"{API}/c/publishers", json={"name": "Tamper"}, headers={"x-api-key": key})
    text = articles(1, seed=99)[0] + f"\n[{uuid.uuid4().hex}]"
    a = s.post(f"{API}/c/articles", json={"text": text}, headers={"x-api-key": key}).json()
    before = s.get(f"{API}/c/articles/{a['id']}").json()
    audit_before = [x for x in s.get(f"{API}/c/audit?limit=1000").json() if json.loads(x["payload"]).get("id") == a["id"]]
    db = sqlite3.connect(ROOT / "centralized" / "central.db", timeout=30)
    t0 = time.perf_counter()
    new_score = 100 - before["fakeProbability"]
    db.execute("UPDATE articles SET fake_probability=?, status='ConfirmedCredible', published_at=published_at-86400 WHERE id=?", (new_score, a["id"]))
    for row in db.execute("SELECT id, payload FROM audit").fetchall():
        p = json.loads(row[1])
        if p.get("id") == a["id"] and "score" in p:
            p["score"] = new_score
            db.execute("UPDATE audit SET payload=? WHERE id=?", (json.dumps(p), row[0]))
    db.commit()
    dt = (time.perf_counter() - t0) * 1000
    after = s.get(f"{API}/c/articles/{a['id']}").json()
    audit_after = [x for x in s.get(f"{API}/c/audit?limit=1000").json() if json.loads(x["payload"]).get("id") == a["id"]]
    res = {"article": a["id"], "before": before, "after": after, "audit_before": audit_before, "audit_after": audit_after, "tamper_ms": dt,
           "visible_to_reader": False,
           "note": "score, status and publish time changed by one SQL transaction; the audit row was rewritten too, so the API shows a consistent, false history"}
    save("central_tamper.json", res)
    print(json.dumps({k: res[k] for k in ("before", "after", "tamper_ms")}, indent=1))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["latency", "load", "tamper"])
    p.add_argument("--n", type=int, default=100)
    p.add_argument("--levels", type=int, nargs="+", default=[10, 50, 100, 200])
    p.add_argument("--reps", type=int, default=5)
    a = p.parse_args()
    {"latency": latency, "load": load, "tamper": tamper}[a.mode](a)
