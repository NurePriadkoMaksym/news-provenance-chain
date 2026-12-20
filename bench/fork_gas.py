"""Порівняння газу розгортання одного байткоду в різних мережах (eth_estimateGas) і поточного форку (eth_config, EIP-7910).

Показує, що в Sepolia вже діє хардфорк із дорожчим створенням стану, якого ще немає в mainnet / L2.
    python bench/fork_gas.py   -> reports/lr4/raw/fork_gas.json
"""
import json, urllib.request
from pathlib import Path
from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent
NETS = {"ethereum-mainnet": "https://ethereum-rpc.publicnode.com", "sepolia": "https://ethereum-sepolia-rpc.publicnode.com",
        "arbitrum-one": "https://arbitrum-one-rpc.publicnode.com", "base-mainnet": "https://base-rpc.publicnode.com",
        "optimism-mainnet": "https://optimism-rpc.publicnode.com"}
DUMMY = "0x" + "00" * 19 + "01"


def rpc(url, method, params):
    req = urllib.request.Request(url, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                 {"content-type": "application/json", "user-agent": "lab-bench/1.0"})
    return json.load(urllib.request.urlopen(req, timeout=20)).get("result")


def main():
    art = json.loads((ROOT / "artifacts/contracts/ProvenanceRegistry.sol/ProvenanceRegistry.json").read_text(encoding="utf-8"))
    data = art["bytecode"] + "00" * 12 + DUMMY[2:]
    out = {"contract": "ProvenanceRegistry (deploy)", "networks": {}}
    for name, url in NETS.items():
        w = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 20}))
        row = {"deploy_gas_estimate": w.eth.estimate_gas({"from": "0x" + "00" * 19 + "02", "data": data})}
        if name in ("ethereum-mainnet", "sepolia"):
            cfg = rpc(url, "eth_config", []) or {}
            cur = cfg.get("current") or {}
            row.update({"forkId": cur.get("forkId"), "forkActivationTime": cur.get("activationTime")})
        out["networks"][name] = row
        print(name, row)
    (ROOT / "reports/lr4/raw/fork_gas.json").write_text(json.dumps(out, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
