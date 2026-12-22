import json, subprocess
from pathlib import Path

import pandas as pd, pytest
from ml.common import DATA_PROCESSED, MODELS, normalize, sha256_file
from ml.predict import predict

ROOT = Path(__file__).resolve().parents[2]  # project root: node and reports/ are resolved from here, not from the cwd
METRICS = ROOT / "reports" / "ml" / "metrics.json"


def split(n): return pd.read_csv(DATA_PROCESSED / f"{n}.csv.gz")


def test_no_group_or_text_leakage():
    tr, va, te = split("train"), split("val"), split("test")
    for a, b in ((tr, va), (tr, te), (va, te)):
        assert not set(a.group.fillna("")) & set(b.group.fillna(""))
        assert not set(a.text) & set(b.text)


def test_model_hash_matches_registered_file():
    assert sha256_file(MODELS / "model_v1.joblib") == (MODELS / "model_v1.sha256").read_text(encoding="utf-8").strip()


def test_prediction_is_deterministic_and_in_range():
    t = split("test").text.iloc[0]
    a, b = predict(t), predict(t)
    assert a == b and 0 <= a["fakeProbability"] <= 100


def test_explanation_is_exact_shap_for_logreg():
    import math
    from ml.predict import shap_values
    t = split("test").text.iloc[3]
    r = predict(t)
    assert r["unit"] == "SHAP, log-odds" and r["method"].startswith("SHAP") and len(r["features"]) == 8
    assert all(f["direction"] == ("fake" if f["contribution"] > 0 else "real") for f in r["features"])
    phi, base, _ = shap_values(t)
    p = r["probability"]
    assert abs(base + phi.sum() - math.log(p / (1 - p))) < 1e-8  # additivity (local accuracy)


def test_shap_values_match_the_shap_library():
    shap = pytest.importorskip("shap")
    import numpy as np
    from ml.predict import background_mean, load, shap_values
    from ml.common import model_input
    model, _ = load()
    clf, vec = model.named_steps["clf"], model.named_steps["tfidf"]
    t = split("test").text.iloc[3]
    mu = background_mean()
    expl = shap.LinearExplainer(clf, shap.maskers.Independent(mu.reshape(1, -1)))  # interventional, background mean = mu
    ref = expl.shap_values(vec.transform([model_input(t)]).toarray())[0]
    phi, base, _ = shap_values(t)
    assert np.allclose(phi, ref, atol=1e-9) and abs(float(np.ravel(expl.expected_value)[0]) - base) < 1e-9


def test_metrics_file_has_three_plus_metrics_and_beats_baseline():
    m = json.loads(METRICS.read_text(encoding="utf-8"))
    base = next(r for r in m["models"] if r["family"] == "baseline")
    best = next(r for r in m["models"] if r["family"] == m["production_family"])
    assert best["f1"] > base["f1"] + 0.02 and all(k in best for k in ("precision", "recall", "f1", "pr_auc"))


SAMPLES = ["  Hello\r\nworld\t\t x  \n\n\n\nend ", "Caf\u0065\u0301 \u00a0 test", "\ufeffBOM start", "a\u2003b  c", "\u0085x\u001c", "\u2028 y \u2029"]


@pytest.mark.parametrize("s", SAMPLES)
def test_normalize_matches_node(s):
    js = "const {normalize}=require('./offchain/hash');process.stdout.write(JSON.stringify(normalize(JSON.parse(process.argv[1]))))"
    r = subprocess.run(["node", "-e", js, json.dumps(s)], capture_output=True, text=True, encoding="utf-8", cwd=ROOT)
    assert r.returncode == 0, f"node failed (run `npm install` in the project root first): {r.stderr.strip()[:300]}"
    assert json.loads(r.stdout) == normalize(s)


def test_liar_cross_domain_is_reported():
    m = json.loads(METRICS.read_text(encoding="utf-8"))
    assert m["liar"]["n"] > 10000 and set(m["liar"]["models"]) == {"baseline", "logreg", "random_forest", "mlp"}


def test_isot_loader_removes_reuters_leak(tmp_path):
    from ml.prepare_data import load_isot
    pd.DataFrame({"title": ["a"], "text": ["WASHINGTON (Reuters) - The senate voted today. Reuters reported more."], "subject": ["politicsNews"], "date": ["x"]}).to_csv(tmp_path / "True.csv", index=False)
    pd.DataFrame({"title": ["b"], "text": ["Some fake text."], "subject": ["News"], "date": ["y"]}).to_csv(tmp_path / "Fake.csv", index=False)
    df = load_isot(tmp_path)
    assert "Reuters" not in " ".join(df.text) and df.text.iloc[0].startswith("The senate") and set(df.label) == {"REAL", "FAKE"} and "subject" not in df
