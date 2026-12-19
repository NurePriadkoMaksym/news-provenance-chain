"""ЛР 4, E8: вартість експлуатації на одну операцію і на місяць (1000 операцій на добу) в основній мережі і на L2.

    python bench/costs_lr4.py         -> raw/costs_lr4.json

Газ виконання — виміряний (reports/scenario-localhost.json, raw/gas_scaling.json); той самий байткод на L2 витрачає
той самий газ виконання. Плата L2 = газ x ціна газу L2 + плата за публікацію даних в L1, яку беремо у самих мереж:
  * OP Stack (Base, Optimism): GasPriceOracle 0x42..0F getL1FeeUpperBound(розмір транзакції);
  * Arbitrum One: NodeInterface 0x..C8 gasEstimateL1Component(to, false, calldata) -> газ L1-компоненти в одиницях L2-газу.
Ціни газу і курс ETH — з raw/public_networks.json (знято тим самим днем).
"""
import json
import sys
import urllib.request
from pathlib import Path

from eth_abi import decode, encode
from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bench.common import RAW, abi, save  # noqa: E402

UA = {"content-type": "application/json", "user-agent": "lab-bench/1.0"}
CID = "bafkreieene4zrxm6x6lbvuhilbpzb5bmz767y3za3g2nafzvp5g4tuu4e4"
URL = "https://example.org/news/2026/12/kharkiv-bridge-opened-on-schedule"
H = "0x" + "ab" * 32
DUMMY = "0x" + "11" * 20


def rpc(url, method, params):
    req = urllib.request.Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(), headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.loads(r.read())
    if "error" in out:
        raise RuntimeError(out["error"])
    return out["result"]


def calldata():
    w3 = Web3()
    reg = w3.eth.contract(abi=abi("ProvenanceRegistry"))
    orc = w3.eth.contract(abi=abi("CredibilityOracle"))
    mkt = w3.eth.contract(abi=abi("VerificationMarket"))
    return {
        "registerArticle": reg.encode_abi("registerArticle", [H, CID, URL]),
        "submitScore": orc.encode_abi("submitScore", [1, 87, 1, H, CID]),
        "openRound": mkt.encode_abi("openRound", [1]),
        "stake": mkt.encode_abi("stake", [1, 1]),
        "finalize": mkt.encode_abi("finalize", [1]),
        "claimReward": mkt.encode_abi("claimReward", [1, 1]),
    }


def main():
    pub = json.loads((RAW / "public_networks.json").read_text())
    eth = pub["eth_usd"]
    nets = pub["networks"]
    scen = json.loads((ROOT / "reports" / "scenario-localhost.json").read_text())
    gas = {}
    for s in scen["steps"]:
        op = s["step"].split(": ")[1].split(" ")[0]
        gas.setdefault(op, []).append(s["gas"])
    gas = {k: v for k, v in gas.items() if k in ("registerArticle", "submitScore", "openRound", "stake", "finalize", "claimReward")}
    cd = calldata()
    sizes = {k: (len(v) - 2) // 2 + 110 for k, v in cd.items()}  # + signed envelope (nonce, fees, to, value, v r s)

    # L1 data fee per operation, from the networks themselves
    l1fee_wei = {"base-mainnet": {}, "optimism-mainnet": {}, "arbitrum-one": {}}
    for net in ("base-mainnet", "optimism-mainnet"):
        for op, n in sizes.items():
            data = "0x" + Web3.keccak(text="getL1FeeUpperBound(uint256)")[:4].hex() + encode(["uint256"], [n]).hex()
            l1fee_wei[net][op] = int(rpc(nets[net]["rpc"], "eth_call", [{"to": "0x420000000000000000000000000000000000000F", "data": data}, "latest"]), 16)
    arb_l2_price = int(rpc(nets["arbitrum-one"]["rpc"], "eth_gasPrice", []), 16)
    for op, data in cd.items():
        call = "0x" + Web3.keccak(text="gasEstimateL1Component(address,bool,bytes)")[:4].hex() + encode(["address", "bool", "bytes"], [DUMMY, False, bytes.fromhex(data[2:])]).hex()
        res = rpc(nets["arbitrum-one"]["rpc"], "eth_call", [{"to": "0x00000000000000000000000000000000000000C8", "data": call}, "latest"])
        g_l1, base_fee, _ = decode(["uint64", "uint256", "uint256"], bytes.fromhex(res[2:]))
        l1fee_wei["arbitrum-one"][op] = g_l1 * base_fee

    price = {  # gwei for L2 execution / L1 execution
        "ethereum-mainnet (поточна)": nets["ethereum-mainnet"]["base_fee_gwei_median"] + nets["ethereum-mainnet"]["priority_fee_gwei_median"],
        "ethereum-mainnet (1 gwei)": 1.0,
        "ethereum-mainnet (10 gwei, пік)": 10.0,
    }
    l2_exec = {"arbitrum-one": arb_l2_price / 1e9, "base-mainnet": nets["base-mainnet"]["base_fee_gwei_median"] + nets["base-mainnet"]["priority_fee_gwei_median"],
               "optimism-mainnet": max(nets["optimism-mainnet"]["eth_gasPrice_gwei"], 1e-6)}
    per_op = {}
    for op, gs in gas.items():
        g = sum(gs) / len(gs)
        row = {"gas": g, "calldata_bytes": sizes[op]}
        for name, gwei in price.items():
            row[name] = g * gwei * 1e-9 * eth
        for net, gwei in l2_exec.items():
            row[net] = (g * gwei * 1e9 + l1fee_wei[net][op]) / 1e18 * eth
            row[net + " (L1-частка)"] = l1fee_wei[net][op] / 1e18 * eth
        per_op[op] = row
    # operation bundles
    cycle_ops = {"registerArticle": 1, "submitScore": 1, "openRound": 1, "stake": 2, "finalize": 1, "claimReward": 2}
    article_ops = {"registerArticle": 1, "submitScore": 1}
    nets_all = list(price) + list(l2_exec)

    def bundle(ops):
        return {n: sum(per_op[o][n] * k for o, k in ops.items()) for n in nets_all} | {"gas": sum(per_op[o]["gas"] * k for o, k in ops.items())}
    art, cyc = bundle(article_ops), bundle(cycle_ops)
    per_day = 1000
    monthly = {}
    for n in nets_all:
        monthly[n] = {"article_only_usd": art[n] * per_day * 30, "full_cycle_usd": cyc[n] * per_day * 30}
    vps = {"VPS 2 vCPU/4 GB (оракул + API + індекс)": 12.0, "IPFS-пінінг 1000 статей/добу x ~6 КБ ≈ 0,2 ГБ/міс": 0.0, "RPC-провайдер (безкоштовний тариф до ~100 тис. запитів/добу)": 0.0}
    out = {"eth_usd": eth, "gwei": price, "l2_exec_gwei": l2_exec, "l1_fee_wei": l1fee_wei, "per_op_usd": per_op,
           "article_registration_usd": art, "full_cycle_usd": cyc, "ops_per_day": per_day, "monthly_usd": monthly, "fixed_monthly_usd": vps,
           "centralized_monthly_usd": {"VPS + PostgreSQL/SQLite": 12.0, "резервні копії": 2.0}}
    save("costs_lr4.json", out)
    print(f"ETH ${eth}")
    for n in nets_all:
        print(f"{n:32s} стаття ${art[n]:.4f}  цикл ${cyc[n]:.4f}  місяць(цикл x1000/добу) ${monthly[n]['full_cycle_usd']:,.0f}")


if __name__ == "__main__":
    main()
