"""ЛР 4, додаткове завдання: порівняння двох версій моделі, зареєстрованих у ланцюгу, на однакових даних.

    ADMIN_PRIVATE_KEY=0x... python bench/model_versions.py      -> raw/model_versions.json

1. Реєструє ml/models/model_v2.joblib (змагальне навчання, bench/ml_experiments.py adversarial) як нову версію в CredibilityOracle.
2. Читає ВСІ версії з ланцюга і перевіряє, що SHA-256 локальних файлів збігається з modelHash у ланцюгу (аудит).
3. Оцінює обидві версії на тій самій тестовій вибірці та на тих самих змагальних прикладах.
4. Перевіряє, що оцінки вже оцінених статей лишились із versionId = 1 (нова версія нічого не переписує).
"""
import json
import os
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from eth_account import Account

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bench.common import RAW, save  # noqa: E402
from bench.ml_experiments import attack_append, word_lists  # noqa: E402
from ml.common import MAX_CHARS, MODELS, sha256_file  # noqa: E402
from ml.train import metrics  # noqa: E402
from oracle.chain import Chain  # noqa: E402
from oracle.storage import LocalStore  # noqa: E402


def main():
    rpc, net = os.environ.get("RPC_URL", "http://127.0.0.1:8545"), os.environ.get("NETWORK", "localhost")
    chain, admin = Chain(rpc, net), Account.from_key(os.environ["ADMIN_PRIVATE_KEY"])
    files = {1: MODELS / "model_v1.joblib", 2: MODELS / "model_v2.joblib"}
    sha = {v: sha256_file(p) for v, p in files.items()}
    adv = json.loads((RAW / "ml_adversarial.json").read_text(encoding="utf-8"))
    known = {bytes(chain.oracle.functions.getModelVersion(v).call()[0]).hex(): v for v in range(1, chain.oracle.functions.modelVersionCount().call() + 1)}
    reg_tx = None
    if sha[2] not in known:
        card = {"name": "fake-news-logreg-tfidf-adv", "artifact": {"file": "model_v2.joblib", "sha256": sha[2]}, "training": "train+val + 60 % fake articles with appended top-REAL words (k=5..80)",
                "test": {k: round(adv["clean"]["v2"][k], 4) for k in ("precision", "recall", "f1", "roc_auc")}}
        cid = LocalStore().put(json.dumps(card, indent=2, sort_keys=True))
        tx, rc = chain.send(chain.oracle.functions.registerModelVersion(bytes.fromhex(sha[2]), f"ipfs://{cid}"), admin)
        reg_tx = {"tx": "0x" + tx.hex().removeprefix("0x"), "gas": rc["gasUsed"]}
    versions = []
    for v in range(1, chain.oracle.functions.modelVersionCount().call() + 1):
        h, _, ts, active = chain.oracle.functions.getModelVersion(v).call()
        local = next((k for k, s in sha.items() if s == bytes(h).hex()), None)
        versions.append({"versionId": v, "modelHash": bytes(h).hex(), "active": active, "registeredAt": ts, "localFile": files[local].name if local else None, "hashMatches": local is not None})
    # scores already on chain keep their version
    n = chain.registry.functions.articleCount().call()
    sample = range(max(0, n - 200), n)
    kept = [chain.oracle.functions.getScore(i).call()[1] for i in sample if chain.oracle.functions.hasScore(i).call()]
    # same data for both versions
    te = pd.read_csv(ROOT / "ml" / "data" / "processed" / "test.csv.gz")
    te["x"] = te["text"].str.slice(0, MAX_CHARS)
    y = (te["label"] == "FAKE").astype(int).values
    m = {v: joblib.load(files[v]) for v in files}
    real_v1, _ = word_lists(m[1])
    fakes = te[y == 1]["x"]
    res = {"registration": reg_tx, "versions": versions, "scored_articles_checked": len(kept), "scored_articles_versionIds": sorted(set(kept)), "compare": {}}
    for v in files:
        p = m[v].predict_proba(te["x"])[:, 1]
        res["compare"][f"v{v}"] = {"clean": {k: float(x) for k, x in metrics(y, p).items()},
                                    "attack_k20_recall": float((m[v].predict_proba([attack_append(t, real_v1, 20) for t in fakes])[:, 1] >= .5).mean()),
                                    "attack_k40_recall": float((m[v].predict_proba([attack_append(t, real_v1, 40) for t in fakes])[:, 1] >= .5).mean())}
    p1, p2 = m[1].predict_proba(te["x"])[:, 1], m[2].predict_proba(te["x"])[:, 1]
    res["compare"]["disagreement_share"] = float(((p1 >= .5) != (p2 >= .5)).mean())
    res["compare"]["score_points_abs_diff_mean"] = float(np.mean(np.abs(np.round(p1 * 100) - np.round(p2 * 100))))
    save("model_versions.json", res)
    print(json.dumps({k: res[k] for k in ("registration", "versions", "scored_articles_versionIds", "compare")}, indent=1, default=str))


if __name__ == "__main__":
    main()
