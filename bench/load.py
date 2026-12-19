"""ЛР 4, E3: навантаження. N одночасних видавців проходять головний сценарій:
upload через API -> registerArticle (власний акаунт) -> очікування оцінки оракула -> читання статті через API.

    python bench/load.py scenario --levels 10 50 100 200 --reps 5      -> raw/load_scenario.json
    python bench/load.py components --levels 1 10 50 100               -> raw/load_components.json
    python bench/load.py rounds --rounds 100 --reps 5                  -> raw/load_rounds.json   (НФВ 5)

Потрібен стек: hardhat node (HH_ACCOUNTS>=260) + deploy + register_model + oracle.service + uvicorn backend.app.
"""
import argparse
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from web3.logs import DISCARD

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench.common import Chain, articles, save, summary  # noqa: E402
from ml.predict import load as load_model, predict  # noqa: E402

FIRST_USER = 10  # accounts 0-4 have roles in the deployment; users start at #10


def ensure_publishers(ch, users):
    reg = ch.registry
    todo = [u for u in users if not reg.functions.getPublisher(u).call()[3]]
    with ThreadPoolExecutor(32) as ex:
        list(ex.map(lambda u: ch.transact(ch.registry.functions.registerPublisher(f"pub-{u[-6:]}", "ipfs://p"), u), todo))


def one_user(ch, api, user, text, barrier, deadline_s=600):
    r = {"user": user, "ok": False}
    sess = requests.Session()
    barrier.wait()
    t0 = time.perf_counter()
    try:
        up = sess.post(f"{api}/api/articles/upload", json={"text": text}, timeout=120)
        up.raise_for_status()
        u = up.json()
        t1 = time.perf_counter()
        rc = ch.transact(ch.registry.functions.registerArticle(u["contentHash"], u["cid"], "https://example.org/load"), user)
        t2 = time.perf_counter()
        if rc["status"] != 1:
            r["error"] = "register reverted"
            return r
        ev = ch.registry.events.ArticleRegistered().process_receipt(rc, errors=DISCARD)
        aid = int(ev[0]["args"]["articleId"])
        oracle = ch.oracle
        while not oracle.functions.hasScore(aid).call():
            if time.perf_counter() - t2 > deadline_s:
                r["error"] = "score timeout"
                return r
            time.sleep(0.1)
        t3 = time.perf_counter()
        g = sess.get(f"{api}/api/articles/{aid}", timeout=120)
        g.raise_for_status()
        t4 = time.perf_counter()
        r.update(ok=True, articleId=aid, upload=t1 - t0, register=t2 - t1, oracle_wait=t3 - t2, read=t4 - t3, total=t4 - t0, t_start=t0, t_registered=t2, t_scored=t3, t_end=t4)
    except Exception as e:  # noqa: BLE001
        r["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    return r


def run_scenario(args):
    ch = Chain(args.rpc)
    accs = ch.accounts()
    out = {"levels": [], "reps": args.reps}
    texts = articles(sum(args.levels) * args.reps + 10, seed=1)
    k = 0
    users_all = accs[FIRST_USER:FIRST_USER + max(args.levels)]
    ensure_publishers(ch, users_all)
    for n in args.levels:
        for rep in range(args.reps):
            users = users_all[:n]
            barrier = threading.Barrier(n)
            batch = []
            for i in range(n):
                batch.append(texts[k] + f"\n\n[load {uuid.uuid4().hex}]")
                k += 1
            t0 = time.perf_counter()
            with ThreadPoolExecutor(n) as ex:
                res = list(ex.map(lambda a: one_user(ch, args.api, a[0], a[1], barrier), zip(users, batch)))
            wall = time.perf_counter() - t0
            ok = [r for r in res if r["ok"]]
            start = min(r["t_start"] for r in ok) if ok else t0
            row = {"users": n, "rep": rep, "wall_s": wall, "ok": len(ok), "failed": n - len(ok), "errors": [r.get("error") for r in res if not r["ok"]][:5],
                   "throughput_registered_per_s": len(ok) / (max(r["t_registered"] for r in ok) - start) if ok else 0,
                   "throughput_end_to_end_per_s": len(ok) / (max(r["t_end"] for r in ok) - start) if ok else 0}
            for stage in ("upload", "register", "oracle_wait", "read", "total"):
                row[stage] = summary([r[stage] for r in ok])
            out["levels"].append(row)
            print(f"users={n:4d} rep={rep} ok={len(ok)}/{n} wall={wall:6.1f}s e2e_tput={row['throughput_end_to_end_per_s']:.2f}/s "
                  f"p50: upload={row['upload'].get('p50', 0):.3f} reg={row['register'].get('p50', 0):.3f} oracle={row['oracle_wait'].get('p50', 0):.2f} total={row['total'].get('p50', 0):.2f}", flush=True)
            save("load_scenario.json", out)


def rate(fn, n_req, conc):
    lat = []
    errs = 0
    lock = threading.Lock()

    def call(i):
        nonlocal errs
        t = time.perf_counter()
        try:
            fn(i)
            with lock:
                lat.append(time.perf_counter() - t)
        except Exception:  # noqa: BLE001
            with lock:
                errs += 1
    t0 = time.perf_counter()
    with ThreadPoolExecutor(conc) as ex:
        list(ex.map(call, range(n_req)))
    wall = time.perf_counter() - t0
    return {"concurrency": conc, "requests": n_req, "errors": errs, "wall_s": wall, "rps": (n_req - errs) / wall, "latency": summary(lat)}


def run_components(args):
    ch = Chain(args.rpc)
    accs = ch.accounts()
    users = accs[FIRST_USER:FIRST_USER + max(args.levels)]
    ensure_publishers(ch, users)
    texts = articles(5000, seed=2)
    load_model()
    out = {"api_analyze": [], "api_upload": [], "api_read": [], "chain_register": [], "model_inproc": None}
    t = time.perf_counter()
    for i in range(200):
        predict(texts[i])
    out["model_inproc"] = {"calls": 200, "ms_per_call": (time.perf_counter() - t) / 200 * 1000}
    print("model in-process ms/call", out["model_inproc"]["ms_per_call"], flush=True)
    sess_local = threading.local()

    def sess():
        s = getattr(sess_local, "s", None)
        if s is None:
            s = sess_local.s = requests.Session()
        return s
    cnt = [0]
    for c in args.levels:
        for rep in range(args.reps):
            n_req = max(100, 4 * c)
            out["api_analyze"].append({**rate(lambda i: sess().post(f"{args.api}/api/analyze", json={"text": texts[i]}, timeout=120).raise_for_status(), n_req, c), "rep": rep})
            out["api_upload"].append({**rate(lambda i: sess().post(f"{args.api}/api/articles/upload", json={"text": texts[i] + f" [{uuid.uuid4().hex}]"}, timeout=120).raise_for_status(), n_req, c), "rep": rep})
            out["api_read"].append({**rate(lambda i: sess().get(f"{args.api}/api/articles/{i % 50}", timeout=120).raise_for_status(), n_req, c), "rep": rep})

            def reg_tx(i):
                cnt[0] += 1
                h = "0x" + uuid.uuid4().hex + uuid.uuid4().hex
                rc = ch.transact(ch.registry.functions.registerArticle(h, "bafkreibench", "u"), users[i % c])
                if rc["status"] != 1:
                    raise RuntimeError("reverted")
            out["chain_register"].append({**rate(reg_tx, n_req, c), "rep": rep})
            print(f"conc={c:4d} rep={rep} analyze={out['api_analyze'][-1]['rps']:.1f}/s upload={out['api_upload'][-1]['rps']:.1f}/s "
                  f"read={out['api_read'][-1]['rps']:.1f}/s chain={out['chain_register'][-1]['rps']:.1f} tx/s", flush=True)
            save("load_components.json", out)


def run_rounds(args):
    """НФВ 5: 100 одночасно відкритих голосувань, частка неуспішних транзакцій <= 5 %."""
    ch = Chain(args.rpc)
    w3 = ch.w3()
    accs = ch.accounts()
    pubs = accs[FIRST_USER:FIRST_USER + args.rounds]
    vers = accs[FIRST_USER: FIRST_USER + 2 * args.rounds]
    ensure_publishers(ch, pubs)
    texts = articles(args.rounds * args.reps + 5, seed=3)
    min_stake = ch.market.functions.minStake().call()
    out = {"rounds": args.rounds, "reps": []}
    k = 0
    for rep in range(args.reps):
        # 1) N scored articles
        ids = []

        def reg(i):
            text = texts[k + i] + f"\n\n[rounds {uuid.uuid4().hex}]"
            u = requests.post(f"{args.api}/api/articles/upload", json={"text": text}, timeout=120).json()
            rc = ch.transact(ch.registry.functions.registerArticle(u["contentHash"], u["cid"], "u"), pubs[i])
            return int(ch.registry.events.ArticleRegistered().process_receipt(rc, errors=DISCARD)[0]["args"]["articleId"])
        with ThreadPoolExecutor(50) as ex:
            ids = list(ex.map(reg, range(args.rounds)))
        k += args.rounds
        t = time.perf_counter()
        while not all(ch.oracle.functions.hasScore(a).call() for a in ids):
            time.sleep(0.5)
            if time.perf_counter() - t > 900:
                break
        phases = {}

        def phase(name, jobs):
            ok = fail = 0
            lat = []
            errs = []
            t0 = time.perf_counter()
            with ThreadPoolExecutor(min(200, len(jobs))) as ex:
                futs = [ex.submit(j) for j in jobs]
                for f in as_completed(futs):
                    try:
                        st, dt = f.result()
                        lat.append(dt)
                        ok += st == 1
                        fail += st != 1
                    except Exception as e:  # noqa: BLE001
                        fail += 1
                        errs.append(str(e)[:120])
            phases[name] = {"tx": ok + fail, "ok": ok, "failed": fail, "fail_share": fail / max(1, ok + fail), "wall_s": time.perf_counter() - t0, "latency": summary(lat), "errors": errs[:3]}
            print(f"rep={rep} {name:10s} ok={ok} failed={fail} wall={phases[name]['wall_s']:.1f}s", flush=True)

        def tx(fn, sender, value=0):
            def job():
                t0 = time.perf_counter()
                rc = ch.transact(fn, sender, value)
                return rc["status"], time.perf_counter() - t0
            return job
        m = ch.market.functions
        phase("openRound", [tx(m.openRound(a), vers[i]) for i, a in enumerate(ids)])
        # all rounds are open at the same time here
        open_now = sum(1 for a in ids if not ch.market.functions.getRound(a, ch.market.functions.roundCount(a).call()).call()[4])
        stake_jobs = []
        for i, a in enumerate(ids):
            stake_jobs.append(tx(m.stake(a, 1), vers[2 * i % len(vers)], 2 * min_stake))
            stake_jobs.append(tx(m.stake(a, 2), vers[(2 * i + 1) % len(vers)], min_stake))
        phase("stake", stake_jobs)
        period = ch.market.functions.votingPeriod().call()
        w3.provider.make_request("evm_increaseTime", [period + 1])
        w3.provider.make_request("evm_mine", [])
        phase("finalize", [tx(m.finalize(a), vers[i]) for i, a in enumerate(ids)])
        claim_jobs = []
        for i, a in enumerate(ids):
            rid = ch.market.functions.roundCount(a).call()
            claim_jobs.append(tx(m.claimReward(a, rid), vers[2 * i % len(vers)]))
            claim_jobs.append(tx(m.claimReward(a, rid), vers[(2 * i + 1) % len(vers)]))
        phase("claim", claim_jobs)
        total = sum(p["tx"] for p in phases.values())
        failed = sum(p["failed"] for p in phases.values())
        out["reps"].append({"rep": rep, "simultaneously_open": open_now, "phases": phases, "tx_total": total, "tx_failed": failed, "fail_share": failed / total})
        print(f"rep={rep} open_simultaneously={open_now} tx={total} failed={failed} ({failed / total:.2%})", flush=True)
        save("load_rounds.json", out)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["scenario", "components", "rounds"])
    p.add_argument("--rpc", default="http://127.0.0.1:8545")
    p.add_argument("--api", default="http://127.0.0.1:8000")
    p.add_argument("--levels", type=int, nargs="+", default=[10, 50, 100, 200])
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--rounds", type=int, default=100)
    a = p.parse_args()
    {"scenario": run_scenario, "components": run_components, "rounds": run_rounds}[a.mode](a)


if __name__ == "__main__":
    main()
