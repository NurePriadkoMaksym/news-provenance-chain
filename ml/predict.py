"""Inference + per-decision explanation used by the oracle service (ml/serve.py)."""
import joblib
import numpy as np

from .common import MODELS, model_input, sha256_file

_cache = {}


def load(version=1):
    if version not in _cache:
        path = MODELS / f"model_v{version}.joblib"
        pinned = (MODELS / f"model_v{version}.sha256").read_text(encoding="utf-8").strip()
        actual = sha256_file(path)
        if actual != pinned:  # a replaced model file must never be served under the registered version
            raise RuntimeError(f"model_v{version}.joblib hash {actual} != registered {pinned}")
        _cache[version] = (joblib.load(path), actual)
    return _cache[version]


def predict(text, version=1, top_k=8):
    """Returns the score (0..100) and the contributions of the strongest terms.

    For logistic regression the contribution of term i is coef_i * tfidf_i in log-odds: exact, not approximate.
    For other families the term is zeroed and the change of P(FAKE) is reported (occlusion).
    """
    model, sha = load(version)
    x = model_input(text)
    vec, clf = model.named_steps["tfidf"], model.named_steps["clf"]
    X = vec.transform([x])
    p = float(model.predict_proba([x])[0, 1])
    names = vec.get_feature_names_out()
    row = X.tocoo()
    if hasattr(clf, "coef_"):
        contrib = {int(j): float(clf.coef_[0, j] * v) for j, v in zip(row.col, row.data)}
        unit = "log-odds"
    else:
        contrib, unit = {}, "delta P(FAKE)"
        for j in row.col[np.argsort(-row.data)[:40]]:
            Xo = X.copy().tolil(); Xo[0, j] = 0
            contrib[int(j)] = p - float(clf.predict_proba(Xo.tocsr())[0, 1])
    top = sorted(contrib.items(), key=lambda kv: -abs(kv[1]))[:top_k]
    return {"fakeProbability": int(round(p * 100)), "probability": p, "unit": unit, "modelSha256": sha,
            "features": [{"token": names[j], "contribution": round(c, 4), "direction": "fake" if c > 0 else "real"} for j, c in top],
            "inputChars": len(x), "truncated": len(x) < len(text)}
