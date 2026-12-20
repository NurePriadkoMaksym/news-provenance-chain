"""ЛР 4: зведення ключових чисел із сирих результатів -> reports/lr4/summary.json (для звіту і таблиці НФВ)."""
import json
import statistics as st
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "reports" / "lr4" / "raw"


def j(n):
    p = RAW / n
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]


out = {}
for lab in ("local-automine", "local-12s", "sepolia"):
    d = j(f"latency_{lab}.json")
    if d:
        by, gas, blocks, failed = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(int)
        for r in d["rows"]:
            by[r["op"]].append(r["ms"]); gas[r["op"]].append(r.get("gas", 0)); blocks[r["op"]].append(r.get("blocksWaited", 0))
            failed[r["op"]] += int(r.get("status", 1) != 1)
        out[f"latency_{lab}"] = {op: {"n": len(v), "median_ms": st.median(v), "p95_ms": q(v, .95), "mean_ms": st.mean(v), "sd_ms": st.stdev(v), "max_ms": max(v),
                                      "gas_median": st.median(gas[op]), "blocks_waited_median": st.median(blocks[op]), "failed": failed[op]} for op, v in by.items()}
fg = j("fork_gas.json")
if fg:
    out["fork_gas"] = fg
pub = j("public_networks.json")
if pub:
    out["public"] = {k: {kk: v.get(kk) for kk in ("interval_mean_s", "interval_max_s", "missed_slot_share", "sim_latency_s", "base_fee_gwei_median", "priority_fee_gwei_median")}
                     for k, v in pub["networks"].items()}
    out["eth_usd"] = pub["eth_usd"]
    out["public_generatedAt"] = pub["generatedAt"]
g = j("gas_scaling.json")
if g:
    import numpy as np
    out["gas"] = {}
    for k in ("registerArticle_vs_url", "registerArticle_vs_cid", "submitScore_vs_cid"):
        x = [r["bytes"] for r in g[k]]
        y = [r["values"][-1] for r in g[k]]
        out["gas"][k + "_slope_per_byte"] = float(np.polyfit(x, y, 1)[0])
    rr = g["registerArticle_vs_records"]
    out["gas"]["registerArticle_at_records"] = {r["records"]: r["values"][-1] for r in rr}
    out["gas"]["first_call_extra"] = g["registerArticle_vs_url"][0]["values"][0] - g["registerArticle_vs_url"][0]["values"][1]
    out["gas"]["market"] = {r["stakers"]: {k: r[k]["mean"] for k in ("stakeLast", "finalize", "claimWinner")} for r in g["market_vs_stakers"]}
d = j("load_scenario.json")
if d:
    by = defaultdict(list)
    for r in d["levels"]:
        by[r["users"]].append(r)
    out["load"] = {u: {"reps": len(v), "ok": sum(r["ok"] for r in v), "total": sum(r["users"] for r in v),
                       "fail_share": sum(r["failed"] for r in v) / sum(r["users"] for r in v),
                       "tput_e2e_mean": st.mean(r["throughput_end_to_end_per_s"] for r in v), "tput_e2e_sd": st.stdev(r["throughput_end_to_end_per_s"] for r in v),
                       "tput_reg_mean": st.mean(r["throughput_registered_per_s"] for r in v),
                       "p50_total": st.mean(r["total"]["p50"] for r in v), "p95_total": st.mean(r["total"]["p95"] for r in v),
                       **{f"p50_{s}": st.mean(r[s]["p50"] for r in v) for s in ("upload", "register", "oracle_wait", "read")}} for u, v in sorted(by.items())}
c = j("load_components.json")
if c:
    comp = {}
    for k in ("api_analyze", "api_upload", "api_read", "chain_register"):
        cc = defaultdict(list)
        for r in c[k]:
            cc[r["concurrency"]].append(r["rps"])
        comp[k] = {conc: st.mean(v) for conc, v in sorted(cc.items())}
    comp["model_inproc_ms"] = c["model_inproc"]["ms_per_call"]
    log = ROOT / "oracle" / "logs" / "oracle.jsonl"
    if log.exists():
        L = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if '"article_scored"' in x and "inferMs" in x]
        comp["oracle_ms_per_article_median"] = st.median(x["latencyMs"] for x in L)
        comp["oracle_infer_ms_median"] = st.median(x["inferMs"] for x in L)
        comp["oracle_articles"] = len(L)
    out["components"] = comp
r = j("load_rounds.json")
if r:
    out["rounds"] = {"rounds": r["rounds"], "reps": len(r["reps"]), "tx_total": sum(x["tx_total"] for x in r["reps"]), "tx_failed": sum(x["tx_failed"] for x in r["reps"]),
                     "open_simultaneously": [x["simultaneously_open"] for x in r["reps"]],
                     "p95_by_phase": {ph: st.mean(x["phases"][ph]["latency"]["p95"] for x in r["reps"]) for ph in ("openRound", "stake", "finalize", "claim")}}
for lab in ("automine", "12s"):
    e = j(f"e2e_{lab}.json")
    if e:
        out[f"e2e_{lab}"] = {k: {"mean": v["mean"], "p50": v["p50"], "p95": v["p95"], "sd": v["sd"]} for k, v in e["summary"].items()}
for n in ("ml_compare.json", "ml_adversarial.json", "model_versions.json", "central_latency.json", "central_tamper.json", "attacks_chain.json", "attacks_offchain.json", "failures.json"):
    d = j(n)
    if d is not None:
        out[n.removesuffix(".json")] = d if n not in ("central_latency.json",) else d["summary"]
rb = j("ml_robust.json")
if rb:
    agg = defaultdict(list)
    for x in rb["results"]:
        agg[(x["kind"], x["level"], x["model"])].append(x["f1"])
    out["ml_robust"] = {f"{k}|{lv}|{m}": {"mean": st.mean(v), "sd": st.stdev(v) if len(v) > 1 else 0} for (k, lv, m), v in sorted(agg.items())}
    out["ml_robust_liar"] = rb["liar"]
cu = j("ml_curve.json")
if cu:
    agg = defaultdict(list)
    for x in cu["rows"]:
        agg[(x["frac"], x["model"])].append((x["n_train"], x["test_f1"]))
    out["ml_curve"] = {f"{fr}|{m}": {"n": st.mean(a for a, _ in v), "f1": st.mean(b for _, b in v), "sd": st.stdev(b for _, b in v) if len(v) > 1 else 0} for (fr, m), v in sorted(agg.items())}
cl = j("central_load.json")
if cl:
    by = defaultdict(list)
    for x in cl["levels"]:
        by[x["users"]].append(x)
    out["central_load"] = {u: {"tput_mean": st.mean(x["throughput_per_s"] for x in v), "tput_sd": st.stdev(x["throughput_per_s"] for x in v), "p50": st.mean(x["total"]["p50"] for x in v),
                               "fail": sum(x["failed"] for x in v)} for u, v in sorted(by.items())}
co = j("costs_lr4.json")
if co:
    out["costs"] = {k: co[k] for k in ("eth_usd", "gwei", "l2_exec_gwei", "article_registration_usd", "full_cycle_usd", "monthly_usd", "fixed_monthly_usd")}
    out["costs"]["per_op"] = {op: {k: v for k, v in row.items()} for op, row in co["per_op_usd"].items()}
(ROOT / "reports" / "lr4" / "summary.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
print("saved reports/lr4/summary.json", list(out))
