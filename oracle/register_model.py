"""Registers the local model file as a new on-chain model version (MODEL_ADMIN_ROLE).

    export ADMIN_PRIVATE_KEY=0x...
    python -m oracle.register_model --network localhost

modelHash = SHA-256 of ml/models/model_v1.joblib (32 bytes, the same value as in ml/models/model_v1.sha256).
metadataURI = ipfs://<CID of the model card JSON> with metrics from reports/ml/metrics.json.
Registering a new version never changes scores of articles that are already scored (the contract keeps versionId per score).
"""
import argparse
import json
import os
import sys

from eth_account import Account

from ml.common import REPORTS

from .chain import Chain
from .storage import LocalStore


def model_card() -> dict:
    m = json.loads((REPORTS / "metrics.json").read_text(encoding="utf-8"))
    prod = next(r for r in m["models"] if r["family"] == m["production_family"])
    return {"name": f"fake-news-{m['production_family']}-tfidf", "artifact": m["artifact"], "params": prod["params"], "dataset": "see ml/MODEL_CARD.md",
            "test": {k: round(prod[k], 4) for k in ("precision", "recall", "f1", "roc_auc", "pr_auc")}, "liarRocAuc": round(m["liar"]["models"][m["production_family"]]["roc_auc"], 3),
            "limitations": "Does not generalise to short statements (LIAR ROC-AUC ~0.5); trained on one dataset and period."}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--network", default=os.environ.get("NETWORK", "localhost"))
    p.add_argument("--rpc-url", default=os.environ.get("RPC_URL", "http://127.0.0.1:8545"))
    args = p.parse_args(argv)
    key = os.environ.get("ADMIN_PRIVATE_KEY")
    if not key:
        print("ADMIN_PRIVATE_KEY is not set")
        return 2
    chain, account = Chain(args.rpc_url, args.network), Account.from_key(key)
    card = model_card()
    sha = card["artifact"]["sha256"]
    count = chain.oracle.functions.modelVersionCount().call()
    for v in range(1, count + 1):
        h, _, _, active = chain.oracle.functions.getModelVersion(v).call()
        if active and bytes(h).hex() == sha:
            print(f"already registered as version {v}")
            return 0
    cid = LocalStore().put(json.dumps(card, indent=2, sort_keys=True, ensure_ascii=False))
    tx_hash, receipt = chain.send(chain.oracle.functions.registerModelVersion(bytes.fromhex(sha), f"ipfs://{cid}"), account)
    print(f"registered version {count + 1}: sha256 {sha}, card ipfs://{cid}, tx 0x{tx_hash.hex().removeprefix('0x')}, gas {receipt['gasUsed']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
