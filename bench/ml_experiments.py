"""ЛР 4, E5-E7 (модель): підсумкове порівняння зі статистичними тестами, стійкість до спотворень,
крива навчання, змагальні приклади і захист (модель v2), порівняння версій моделі.

    python bench/ml_experiments.py compare      -> raw/ml_compare.json      (McNemar, bootstrap ΔF1, 5x5 CV + коригований t-тест)
    python bench/ml_experiments.py robust       -> raw/ml_robust.json       (шум у словах, викидання слів, обрізання, 5 зерен)
    python bench/ml_experiments.py curve        -> raw/ml_curve.json        (частка навчальних даних 5..100 %, 5 зерен)
    python bench/ml_experiments.py adversarial  -> raw/ml_adversarial.json  (+ ml/models/model_v2.joblib, захищена версія)

Тестова вибірка та сама, що в ЛР 3 (ml/data/processed/test.csv.gz), гіперпараметри — найкращі з ЛР 3.
"""
import json
import random
import re
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy import stats as st
from sklearn.metrics import f1_score, precision_score, recall_score
from sklearn.model_selection import GroupKFold

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bench.common import save  # noqa: E402
from ml.common import MODELS, SEED, sha256_file  # noqa: E402
from ml.eval_liar import load_liar  # noqa: E402
from ml.train import load, make, metrics  # noqa: E402

BEST = json.loads((ROOT / "reports" / "ml" / "metrics.json").read_text(encoding="utf-8"))["best_params"]
FAMS = ["baseline", "logreg", "mlp"]
NAMES = {"baseline": "NB (базовий)", "logreg": "LogReg (робоча)", "mlp": "MLP", "random_forest": "RandomForest"}
WORD = re.compile(r"\S+")


def hp(fam):
    p = dict(BEST[fam])
    if "hidden_layer_sizes" in p:
        p["hidden_layer_sizes"] = tuple(p["hidden_layer_sizes"])
    return p


def data():
    d = load()
    trva = pd.concat([d["train"], d["val"]], ignore_index=True)
    return trva, d["test"]


def fit_all(trva, fams=FAMS):
    out = {}
    for f in fams:
        t = time.time()
        out[f] = make(f, **hp(f)).fit(trva["x"], trva["y"])
        print(f"fit {f} {time.time() - t:.1f}s", flush=True)
    return out


# ---------------------------------------------------------------- compare
def corrected_ttest(diffs, n_train, n_test):
    """Nadeau & Bengio (2003) corrected resampled t-test for repeated k-fold CV."""
    d = np.asarray(diffs)
    k = len(d)
    var = d.var(ddof=1)
    t = d.mean() / np.sqrt((1 / k + n_test / n_train) * var) if var > 0 else np.inf
    p = 2 * st.t.sf(abs(t), k - 1)
    return float(t), float(p)


def compare():
    trva, te = data()
    fams = FAMS + ["random_forest"]
    models = fit_all(trva, fams)
    y = te["y"].values
    proba = {f: models[f].predict_proba(te["x"])[:, 1] for f in fams}
    pred = {f: (proba[f] >= .5).astype(int) for f in fams}
    res = {"test_n": int(len(y)), "models": {}, "vs_baseline": {}}
    for f in fams:
        res["models"][f] = {k: float(v) for k, v in metrics(y, proba[f]).items()}
    rng = np.random.default_rng(SEED)
    idx = [rng.integers(0, len(y), len(y)) for _ in range(2000)]
    for f in fams:
        if f == "baseline":
            continue
        b, c = int(((pred[f] == y) & (pred["baseline"] != y)).sum()), int(((pred[f] != y) & (pred["baseline"] == y)).sum())
        mc = st.binomtest(min(b, c), b + c, 0.5).pvalue if b + c else 1.0
        deltas = [f1_score(y[i], pred[f][i]) - f1_score(y[i], pred["baseline"][i]) for i in idx]
        res["vs_baseline"][f] = {"model_right_baseline_wrong": b, "model_wrong_baseline_right": c, "mcnemar_exact_p": float(mc),
                                 "delta_f1": float(f1_score(y, pred[f]) - f1_score(y, pred["baseline"])),
                                 "delta_f1_ci95": [float(np.percentile(deltas, 2.5)), float(np.percentile(deltas, 97.5))],
                                 "bootstrap_share_le0": float(np.mean(np.array(deltas) <= 0))}
        print(f"{f:14s} vs NB: b={b} c={c} McNemar p={mc:.2e} ΔF1={res['vs_baseline'][f]['delta_f1']:.4f} CI={res['vs_baseline'][f]['delta_f1_ci95']}", flush=True)
    # 5 x 5-fold grouped CV on train+val (5 repetitions with different group shuffles)
    cv = {f: [] for f in FAMS}
    sizes = []
    for rep in range(5):
        gkf = GroupKFold(n_splits=5, shuffle=True, random_state=rep)
        for a, b_ in gkf.split(trva, trva["y"], trva["group"]):
            sizes.append((len(a), len(b_)))
            for f in FAMS:
                m = make(f, **hp(f)).fit(trva["x"].iloc[a], trva["y"].iloc[a])
                cv[f].append(f1_score(trva["y"].iloc[b_], m.predict(trva["x"].iloc[b_])))
        print(f"cv rep {rep}: " + " ".join(f"{f}={np.mean(cv[f][-5:]):.4f}" for f in FAMS), flush=True)
    n_tr, n_te = np.mean([s[0] for s in sizes]), np.mean([s[1] for s in sizes])
    res["cv"] = {"scheme": "5 x 5-fold GroupKFold (shuffle), train+val", "f1": cv, "tests": {}}
    for f in ("logreg", "mlp"):
        d = np.array(cv[f]) - np.array(cv["baseline"])
        t, p = corrected_ttest(d, n_tr, n_te)
        w = st.wilcoxon(d)
        res["cv"]["tests"][f"{f}_vs_baseline"] = {"mean_delta": float(d.mean()), "sd_delta": float(d.std(ddof=1)), "corrected_t": t, "corrected_p": p, "wilcoxon_p": float(w.pvalue)}
    d = np.array(cv["logreg"]) - np.array(cv["mlp"])
    t, p = corrected_ttest(d, n_tr, n_te)
    res["cv"]["tests"]["logreg_vs_mlp"] = {"mean_delta": float(d.mean()), "sd_delta": float(d.std(ddof=1)), "corrected_t": t, "corrected_p": p, "wilcoxon_p": float(st.wilcoxon(d).pvalue)}
    print(json.dumps(res["cv"]["tests"], indent=1))
    save("ml_compare.json", res)


# ---------------------------------------------------------------- robustness
ALPH = "abcdefghijklmnopqrstuvwxyz"


def typo(text, p, rnd):
    def edit(w):
        if len(w) < 2 or rnd.random() >= p:
            return w
        i = rnd.randrange(len(w))
        op = rnd.randrange(3)
        if op == 0:
            return w[:i] + w[i + 1:]
        if op == 1:
            return w[:i] + rnd.choice(ALPH) + w[i + 1:]
        j = min(i + 1, len(w) - 1)
        lst = list(w)
        lst[i], lst[j] = lst[j], lst[i]
        return "".join(lst)
    return " ".join(edit(w) for w in text.split())


def dropout(text, p, rnd):
    ws = text.split()
    kept = [w for w in ws if rnd.random() >= p]
    return " ".join(kept or ws[:1])


def truncate(text, p, rnd):
    ws = text.split()
    return " ".join(ws[: max(5, int(round(len(ws) * (1 - p))))])


PERTURB = {"typo": typo, "dropout": dropout, "truncate": truncate}
LEVELS = [0.0, 0.1, 0.2, 0.3, 0.5, 0.7]


def robust():
    trva, te = data()
    models = fit_all(trva)
    y = te["y"].values
    res = {"levels": LEVELS, "seeds": 5, "results": []}
    for kind, fn in PERTURB.items():
        for lev in LEVELS:
            seeds = range(5) if kind != "truncate" and lev > 0 else range(1)  # truncation is deterministic
            for seed in seeds:
                rnd = random.Random(seed)
                xs = [fn(t, lev, rnd) for t in te["x"]]
                for f, m in models.items():
                    p = m.predict_proba(xs)[:, 1]
                    met = metrics(y, p)
                    res["results"].append({"kind": kind, "level": lev, "seed": seed, "model": f, **{k: float(v) for k, v in met.items()},
                                           "share_pred_fake": float((p >= .5).mean())})
            agg = {f: np.mean([r["f1"] for r in res["results"] if r["kind"] == kind and r["level"] == lev and r["model"] == f]) for f in models}
            print(f"{kind:9s} {lev:.1f} " + " ".join(f"{f}={v:.4f}" for f, v in agg.items()), flush=True)
    # domain shift: LIAR (short political statements, other source)
    liar = load_liar()
    res["liar"] = {}
    for f, m in models.items():
        p = m.predict_proba(liar["x"])[:, 1]
        res["liar"][f] = {k: float(v) for k, v in metrics(liar["y"].values, p).items()}
    save("ml_robust.json", res)


# ---------------------------------------------------------------- learning curve
def curve():
    trva, te = data()
    y = te["y"].values
    fracs = [0.05, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0]
    res = {"fracs": fracs, "n_full": int(len(trva)), "rows": []}
    groups = trva["group"].unique()
    for frac in fracs:
        for seed in range(5 if frac < 1 else 1):
            rng = np.random.default_rng(seed)
            g = set(rng.choice(groups, size=max(10, int(len(groups) * frac)), replace=False)) if frac < 1 else set(groups)
            sub = trva[trva["group"].isin(g)]
            for f in ("baseline", "logreg"):
                m = make(f, **hp(f)).fit(sub["x"], sub["y"])
                p = m.predict_proba(te["x"])[:, 1]
                tr_f1 = f1_score(sub["y"], m.predict(sub["x"]))
                res["rows"].append({"frac": frac, "n_train": int(len(sub)), "seed": seed, "model": f, "test_f1": float(f1_score(y, p >= .5)), "train_f1": float(tr_f1)})
        print(f"frac={frac:.2f} " + " ".join(f"{f}={np.mean([r['test_f1'] for r in res['rows'] if r['frac'] == frac and r['model'] == f]):.4f}" for f in ("baseline", "logreg")), flush=True)
    save("ml_curve.json", res)


# ---------------------------------------------------------------- adversarial
def word_lists(model, n=300):
    vec, clf = model.named_steps["tfidf"], model.named_steps["clf"]
    names = vec.get_feature_names_out()
    coef = clf.coef_[0]
    uni = np.array([(" " not in w) and w.isalpha() for w in names])
    order = np.argsort(coef)
    real = [names[i] for i in order if uni[i]][:n]
    fake = [names[i] for i in order[::-1] if uni[i]][:n]
    return real, fake


def attack_append(text, words, k):
    return text if k == 0 else text + "\n" + " ".join(words[:k])


def attack_delete(text, model, k):
    """White-box greedy deletion: remove every occurrence of the k tokens with the largest positive (FAKE) contribution."""
    if k == 0:
        return text
    vec, clf = model.named_steps["tfidf"], model.named_steps["clf"]
    X = vec.transform([text]).tocoo()
    names = vec.get_feature_names_out()
    contrib = sorted(((clf.coef_[0, j] * v, names[j]) for j, v in zip(X.col, X.data)), reverse=True)
    kill = {w for c, tok in contrib[:k] if c > 0 for w in tok.split()}
    return " ".join(w for w in text.split() if re.sub(r"\W", "", w.lower()) not in kill)


def suspicious_share(text, lexicon):
    ws = [re.sub(r"\W", "", w.lower()) for w in text.split()]
    tail = ws[-60:]  # injected word lists are appended; look at the tail
    return sum(w in lexicon for w in tail) / max(1, len(tail))


def adversarial():
    trva, te = data()
    v1, sha1 = joblib.load(MODELS / "model_v1.joblib"), sha256_file(MODELS / "model_v1.joblib")
    others = fit_all(trva, ["baseline", "mlp"])
    real_v1, fake_v1 = word_lists(v1)
    fakes = te[te["y"] == 1]
    reals = te[te["y"] == 0]
    K = [0, 5, 10, 20, 40, 80]
    res = {"model_v1_sha256": sha1, "n_fake": int(len(fakes)), "append": [], "delete": [], "top_real_words_v1": real_v1[:20]}

    # --- defense 1: adversarial training -> model v2 (attacker's exact list is unknown to the defender:
    # augmentation samples random subsets of the top-300 REAL words of v1, k ~ U{5..80})
    rnd = random.Random(SEED)
    aug = trva[trva["y"] == 1].sample(frac=0.6, random_state=SEED).copy()
    aug["x"] = [t + "\n" + " ".join(rnd.sample(real_v1, rnd.randint(5, 80))) for t in aug["x"]]
    trva_aug = pd.concat([trva, aug], ignore_index=True)
    t = time.time()
    v2 = make("logreg", **hp("logreg")).fit(trva_aug["x"], trva_aug["y"])
    print(f"fit v2 (adversarial training) {time.time() - t:.1f}s", flush=True)
    joblib.dump(v2, MODELS / "model_v2.joblib", compress=3)
    sha2 = sha256_file(MODELS / "model_v2.joblib")
    (MODELS / "model_v2.sha256").write_text(sha2 + "\n")
    res["model_v2_sha256"] = sha2
    real_v2, _ = word_lists(v2)
    models = {"v1": v1, "v2": v2, "baseline": others["baseline"], "mlp": others["mlp"]}

    def recall_on(xs, m):
        return float((m.predict_proba(xs)[:, 1] >= .5).mean())
    base_det = {n: (m.predict_proba(fakes["x"])[:, 1] >= .5) for n, m in models.items()}
    for k in K:
        row = {"k": k}
        xs1 = [attack_append(t, real_v1, k) for t in fakes["x"]]  # list built against v1 (transfer to others)
        xs2 = [attack_append(t, real_v2, k) for t in fakes["x"]]  # adaptive: list built against v2
        for n, m in models.items():
            p = m.predict_proba(xs1)[:, 1] >= .5
            row[f"recall_{n}"] = float(p.mean())
            row[f"success_{n}"] = float((base_det[n] & ~p).sum() / max(1, base_det[n].sum()))
        row["recall_v2_adaptive"] = recall_on(xs2, v2)
        res["append"].append(row)
        print(f"append k={k:3d} " + " ".join(f"{n}={row['recall_' + n]:.3f}" for n in models) + f" v2_adaptive={row['recall_v2_adaptive']:.3f}", flush=True)
    for k in [0, 5, 10, 20, 40]:
        row = {"k": k}
        xs = [attack_delete(t, v1, k) for t in fakes["x"]]
        for n, m in models.items():
            row[f"recall_{n}"] = recall_on(xs, m)
        xs2 = [attack_delete(t, v2, k) for t in fakes["x"]]
        row["recall_v2_adaptive"] = recall_on(xs2, v2)
        res["delete"].append(row)
        print(f"delete k={k:3d} " + " ".join(f"{n}={row['recall_' + n]:.3f}" for n in models) + f" v2_adaptive={row['recall_v2_adaptive']:.3f}", flush=True)

    # --- defense 2: detector of injected word lists (share of top-|coef| words in the last 60 words)
    lex = set(real_v1[:300]) | set(fake_v1[:300])
    clean_scores = np.array([suspicious_share(t, lex) for t in te["x"]])
    thr = float(np.percentile(clean_scores, 99))  # 1 % false alarms on clean texts by construction
    det = {"threshold": thr, "false_alarm_clean": float((clean_scores > thr).mean()), "by_k": []}
    for k in K[1:]:
        s = np.array([suspicious_share(attack_append(t, real_v1, k), lex) for t in fakes["x"]])
        det["by_k"].append({"k": k, "detected": float((s > thr).mean())})
    res["detector"] = det
    print("detector", json.dumps(det))

    # --- clean quality of both versions on the same data (extra task: two on-chain versions)
    y = te["y"].values
    res["clean"] = {n: {k: float(v) for k, v in metrics(y, m.predict_proba(te["x"])[:, 1]).items()} for n, m in (("v1", v1), ("v2", v2))}
    p1, p2 = v1.predict_proba(te["x"])[:, 1], v2.predict_proba(te["x"])[:, 1]
    res["clean"]["score_agreement"] = {"same_label_share": float(((p1 >= .5) == (p2 >= .5)).mean()),
                                       "mean_abs_score_diff_pts": float(np.mean(np.abs(np.round(p1 * 100) - np.round(p2 * 100))))}
    liar = load_liar()
    res["liar"] = {n: {k: float(v) for k, v in metrics(liar["y"].values, m.predict_proba(liar["x"])[:, 1]).items()} for n, m in (("v1", v1), ("v2", v2))}
    print(json.dumps(res["clean"], indent=1))
    save("ml_adversarial.json", res)


if __name__ == "__main__":
    {"compare": compare, "robust": robust, "curve": curve, "adversarial": adversarial}[sys.argv[1]]()
