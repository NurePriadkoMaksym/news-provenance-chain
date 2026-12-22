"""Inference + per-decision explanation used by the oracle service (ml/serve.py)."""
import joblib
import numpy as np

from .common import DATA_PROCESSED, MODELS, model_input, sha256_file

_cache = {}
_background = {}
SHAP_METHOD = "SHAP (linear, interventional; background = train+val)"


def background_mean(version=1):
    """E[x] of the TF-IDF features over the training data (train+val): the SHAP background.

    Cached next to the model (it is not part of the model file, so the registered SHA-256 does not change).
    Recomputing it from the same splits gives the same vector, so explanations stay deterministic.
    """
    if version not in _background:
        path = MODELS / f"model_v{version}_shap_background.npy"
        if not path.exists():
            import pandas as pd
            model, _ = load(version)
            texts = pd.concat([pd.read_csv(DATA_PROCESSED / f"{n}.csv.gz") for n in ("train", "val")]).text.map(model_input)
            np.save(path, np.asarray(model.named_steps["tfidf"].transform(texts).mean(axis=0)).ravel())
        _background[version] = np.load(path)
    return _background[version]


def shap_values(text, version=1):
    """Exact SHAP values of a linear model (Lundberg & Lee 2017, Linear SHAP): phi_i = w_i * (x_i - E[x_i]).

    Matches shap.LinearExplainer(clf, masker=Independent(background)) and is additive:
    baseValue + sum(phi) = log-odds of the prediction (checked in ml/tests/test_ml.py).
    """
    model, _ = load(version)
    clf = model.named_steps["clf"]
    x = model.named_steps["tfidf"].transform([model_input(text)]).toarray().ravel()
    mu = background_mean(version)
    w = clf.coef_[0]
    return w * (x - mu), float(w @ mu + clf.intercept_[0]), x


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

    For logistic regression the contributions are exact SHAP values in log-odds (see shap_values): they include words
    whose absence pushed the score, and baseValue + sum of all values = log-odds of the decision.
    For other families the term is zeroed and the change of P(FAKE) is reported (occlusion).
    """
    model, sha = load(version)
    x = model_input(text)
    vec, clf = model.named_steps["tfidf"], model.named_steps["clf"]
    X = vec.transform([x])
    p = float(model.predict_proba([x])[0, 1])
    names = vec.get_feature_names_out()
    row = X.tocoo()
    extra = {}
    if hasattr(clf, "coef_"):
        phi, base, _ = shap_values(text, version)
        contrib = {int(j): float(phi[j]) for j in np.flatnonzero(phi)}
        unit, extra = "SHAP, log-odds", {"method": SHAP_METHOD, "baseValue": round(base, 4)}
    else:
        contrib, unit = {}, "delta P(FAKE)"
        for j in row.col[np.argsort(-row.data)[:40]]:
            Xo = X.copy().tolil(); Xo[0, j] = 0
            contrib[int(j)] = p - float(clf.predict_proba(Xo.tocsr())[0, 1])
    top = sorted(contrib.items(), key=lambda kv: -abs(kv[1]))[:top_k]
    present = set(int(j) for j in row.col)
    return {"fakeProbability": int(round(p * 100)), "probability": p, "unit": unit, "modelSha256": sha, **extra,
            "features": [{"token": names[j], "contribution": round(c, 4), "direction": "fake" if c > 0 else "real",
                          "inText": j in present} for j, c in top],
            "inputChars": len(x), "truncated": len(x) < len(text)}
