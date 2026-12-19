"""Shared helpers for the lab 4 benches: contracts over web3, Hardhat unlocked accounts, test articles, stats."""
import json
import statistics
import threading
from pathlib import Path

import pandas as pd
from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "reports" / "lr4" / "raw"
RAW.mkdir(parents=True, exist_ok=True)


def abi(name):
    return json.loads((ROOT / "artifacts" / "contracts" / f"{name}.sol" / f"{name}.json").read_text())["abi"]


_local = threading.local()


class Chain:
    """One Web3 instance per thread (HTTPProvider sessions are not shared between threads)."""

    def __init__(self, rpc, network="localhost"):
        self.rpc = rpc
        self.dep = json.loads((ROOT / "deployments" / f"{network}.json").read_text())
        self.abis = {n: abi(n) for n in ("ProvenanceRegistry", "CredibilityOracle", "VerificationMarket")}

    def w3(self):
        w = getattr(_local, "w3_" + self.rpc.replace(":", "_"), None)
        if w is None:
            w = Web3(Web3.HTTPProvider(self.rpc, request_kwargs={"timeout": 120}))
            setattr(_local, "w3_" + self.rpc.replace(":", "_"), w)
        return w

    def c(self, name):
        w = self.w3()
        return w.eth.contract(address=Web3.to_checksum_address(self.dep["contracts"][name]["address"]), abi=self.abis[name])

    @property
    def registry(self):
        return self.c("ProvenanceRegistry")

    @property
    def oracle(self):
        return self.c("CredibilityOracle")

    @property
    def market(self):
        return self.c("VerificationMarket")

    def accounts(self):
        return self.w3().eth.accounts

    def transact(self, fn, sender, value=0, timeout=600):
        tx = fn.transact({"from": sender, "value": value})
        return self.w3().eth.wait_for_transaction_receipt(tx, timeout=timeout, poll_latency=0.05)


def articles(n, seed=0):
    """Real held-out news texts (pass the API input validation)."""
    df = pd.read_csv(ROOT / "ml" / "data" / "processed" / "test.csv.gz")
    df = df[df.text.str.len().between(800, 8000)].sample(frac=1, random_state=seed)
    texts = df.text.tolist()
    return [texts[i % len(texts)] for i in range(n)]


def summary(xs):
    xs = sorted(xs)
    if not xs:
        return {"n": 0}
    q = lambda p: xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]
    return {"n": len(xs), "mean": statistics.mean(xs), "sd": statistics.stdev(xs) if len(xs) > 1 else 0.0,
            "p50": q(.5), "p95": q(.95), "p99": q(.99), "min": xs[0], "max": xs[-1]}


def save(name, obj):
    p = RAW / name
    p.write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=float), encoding="utf-8")
    print(f"saved {p}")
