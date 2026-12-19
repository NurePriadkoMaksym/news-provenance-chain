"""ЛР 4, E4: час повного проходження головного сценарію з розкладом по компонентах (послідовно, без навантаження).

    python bench/e2e_timing.py --n 20 --label automine
    python bench/e2e_timing.py --n 10 --label 12s --rpc http://127.0.0.1:8546 --api http://127.0.0.1:8001 --network local12 --oracle-log oracle/logs/oracle12.jsonl

Етапи: API upload (IPFS) -> registerArticle (підпис + включення в блок) -> виявлення події оракулом (опитування) ->
обробка оракулом (читання та перевірка тексту, інференс, пояснення в IPFS, submitScore до квитанції) -> читання результату
через API (стаття + пояснення + перевірка цілісності). Розклад обробки оракула береться з його JSON-журналу.
"""
import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import requests
from web3.logs import DISCARD

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bench.common import Chain, articles, save, summary  # noqa: E402


def oracle_entry(log, aid, timeout=5):
    t = time.time()
    while time.time() - t < timeout:
        for line in reversed(log.read_text(encoding="utf-8").splitlines()):
            x = json.loads(line)
            if x.get("event") == "article_scored" and x.get("articleId") == aid:
                return x
        time.sleep(0.2)
    return {}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--label", default="automine")
    p.add_argument("--rpc", default="http://127.0.0.1:8545")
    p.add_argument("--api", default="http://127.0.0.1:8000")
    p.add_argument("--network", default="localhost")
    p.add_argument("--oracle-log", default="oracle/logs/oracle.jsonl")
    a = p.parse_args()
    ch = Chain(a.rpc, a.network)
    pub = ch.accounts()[2]
    if not ch.registry.functions.getPublisher(pub).call()[3]:
        ch.transact(ch.registry.functions.registerPublisher("E2E Daily", "ipfs://p"), pub)
    log = ROOT / a.oracle_log
    s = requests.Session()
    rows = []
    for i, text in enumerate(articles(a.n, seed=31)):
        text += f"\n\n[e2e {uuid.uuid4().hex}]"
        t0 = time.perf_counter()
        u = s.post(f"{a.api}/api/articles/upload", json={"text": text}, timeout=60).json()
        t1 = time.perf_counter()
        rc = ch.transact(ch.registry.functions.registerArticle(u["contentHash"], u["cid"], "https://example.org/e2e"), pub)
        t2 = time.perf_counter()
        aid = int(ch.registry.events.ArticleRegistered().process_receipt(rc, errors=DISCARD)[0]["args"]["articleId"])
        while not ch.oracle.functions.hasScore(aid).call():
            time.sleep(0.05)
        t3 = time.perf_counter()
        art = s.get(f"{a.api}/api/articles/{aid}", timeout=60).json()
        s.get(f"{a.api}/api/articles/{aid}/explanation", timeout=60).raise_for_status()
        integ = s.get(f"{a.api}/api/articles/{aid}/integrity", timeout=60).json()
        t4 = time.perf_counter()
        o = oracle_entry(log, aid)
        processing = o.get("latencyMs", 0) / 1000
        infer = o.get("inferMs", 0) / 1000
        row = {"articleId": aid, "upload": t1 - t0, "register_tx": t2 - t1, "oracle_detect": max(0.0, (t3 - t2) - processing),
               "oracle_infer": infer, "oracle_other": max(0.0, processing - infer), "read_verify": t4 - t3, "total": t4 - t0,
               "fakeProbability": art.get("fakeProbability"), "integrity_ok": integ.get("ok")}
        rows.append(row)
        print(f"#{i + 1:2d} total={row['total']:.2f}s upload={row['upload']*1000:.0f}ms reg={row['register_tx']:.2f}s detect={row['oracle_detect']:.2f}s "
              f"infer={infer*1000:.0f}ms oracle_rest={row['oracle_other']:.2f}s read={row['read_verify']:.2f}s integrity={row['integrity_ok']}", flush=True)
        time.sleep(0.3)
    stages = ["upload", "register_tx", "oracle_detect", "oracle_infer", "oracle_other", "read_verify", "total"]
    save(f"e2e_{a.label}.json", {"label": a.label, "n": a.n, "rows": rows, "summary": {k: summary([r[k] for r in rows]) for k in stages}})


if __name__ == "__main__":
    main()
