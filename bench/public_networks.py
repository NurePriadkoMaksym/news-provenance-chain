"""ЛР 4, E1/E8: публічні дані мереж без ключів — інтервали між блоками (проксі затримки підтвердження),
поточна ціна газу (медіана priority fee + base fee за останні блоки) і курс ETH.

    python bench/public_networks.py            -> reports/lr4/raw/public_networks.json

Затримка підтвердження транзакції в мережі ≈ час до наступного блоку, у який її включено. Ми не надсилаємо
транзакцій (немає ключів), тому моделюємо її за спостереженими інтервалами блоків: транзакція з'являється в
рівномірно випадковий момент, чекає кінця поточного інтервалу (+ інтервал, якщо не встигла в блок).
"""
import json
import random
import statistics
import time
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "reports" / "lr4" / "raw" / "public_networks.json"
NETWORKS = {
    "ethereum-mainnet": "https://ethereum-rpc.publicnode.com",
    "sepolia": "https://ethereum-sepolia-rpc.publicnode.com",
    "arbitrum-one": "https://arbitrum-one-rpc.publicnode.com",
    "arbitrum-sepolia": "https://arbitrum-sepolia-rpc.publicnode.com",
    "base-mainnet": "https://base-rpc.publicnode.com",
    "base-sepolia": "https://base-sepolia-rpc.publicnode.com",
    "optimism-mainnet": "https://optimism-rpc.publicnode.com",
}
N_BLOCKS = 300
UA = {"content-type": "application/json", "user-agent": "lab-bench/1.0"}


def rpc(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def block_times(url):
    head = int(rpc(url, {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []})["result"], 16)
    nums = list(range(head - N_BLOCKS, head + 1))
    ts = {}
    for i in range(0, len(nums), 50):  # batches of 50
        batch = [{"jsonrpc": "2.0", "id": n, "method": "eth_getBlockByNumber", "params": [hex(n), False]} for n in nums[i:i + 50]]
        for res in rpc(url, batch):
            if res.get("result"):
                ts[res["id"]] = int(res["result"]["timestamp"], 16)
        time.sleep(0.2)
    seq = [ts[n] for n in sorted(ts)]
    return head, [b - a for a, b in zip(seq, seq[1:])]


def fees(url):
    fh = rpc(url, {"jsonrpc": "2.0", "id": 1, "method": "eth_feeHistory", "params": [hex(100), "latest", [50]]})["result"]
    base = [int(x, 16) for x in fh["baseFeePerGas"]]
    tip = [int(r[0], 16) for r in fh.get("reward", []) if r]
    gp = int(rpc(url, {"jsonrpc": "2.0", "id": 1, "method": "eth_gasPrice", "params": []})["result"], 16)
    return {"base_fee_gwei_median": statistics.median(base) / 1e9, "priority_fee_gwei_median": (statistics.median(tip) / 1e9) if tip else 0.0,
            "eth_gasPrice_gwei": gp / 1e9}


def simulate_latency(intervals, n=20000, seed=42):
    """Arrival uniformly in time; wait = remaining part of the interval in which it arrives (lower bound: assumes the next block includes it)."""
    rnd = random.Random(seed)
    total = sum(intervals)
    cum = []
    acc = 0
    for d in intervals:
        acc += d
        cum.append(acc)
    out = []
    for _ in range(n):
        t = rnd.uniform(0, total - max(intervals))
        i = next(k for k, c in enumerate(cum) if c > t)
        out.append(cum[i] - t)
    return out


def eth_usd():
    try:
        req = urllib.request.Request("https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=usd", headers={"user-agent": "lab-bench/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return float(json.loads(r.read())["ethereum"]["usd"]), "coingecko"
    except Exception as e:  # noqa: BLE001
        return None, f"unavailable: {e}"


def main():
    res = {"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "n_blocks": N_BLOCKS, "networks": {}}
    for name, url in NETWORKS.items():
        try:
            head, iv = block_times(url)
            sim = simulate_latency(iv)
            f = fees(url)
            q = statistics.quantiles(sim, n=20)
            res["networks"][name] = {"rpc": url, "head": head, "intervals_s": iv, "interval_mean_s": statistics.mean(iv),
                                     "interval_max_s": max(iv), "missed_slot_share": (sum(1 for d in iv if d > 12) / len(iv)) if "arb" not in name and "base" not in name and "optimism" not in name else None,
                                     "sim_latency_s": {"mean": statistics.mean(sim), "median": statistics.median(sim), "p95": q[18], "max": max(sim)},
                                     "sim_latency_sample": sim[:2000], **f}
            print(f"{name:18s} interval={statistics.mean(iv):.2f}s sim_median={statistics.median(sim):.2f}s p95={q[18]:.2f}s base={f['base_fee_gwei_median']:.4f} tip={f['priority_fee_gwei_median']:.4f} gwei")
        except Exception as e:  # noqa: BLE001
            res["networks"][name] = {"rpc": url, "error": str(e)}
            print(f"{name}: {e}")
    res["eth_usd"], res["eth_usd_source"] = eth_usd()
    print("ETH/USD", res["eth_usd"], res["eth_usd_source"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
