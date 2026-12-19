"""Steps 2-5. Baseline, models, grid search on validation, final test evaluation, plots, artifact.

    python -m ml.train            # about 3-6 minutes on a laptop CPU

Order of operations (the test split is touched exactly once, at the end):
  1. baseline + three models, hyper-parameters chosen on the VALIDATION split only;
  2. the best configuration of each family is refitted on train+val;
  3. test metrics + bootstrap CI, grouped 5-fold CV on train+val, plots, model file, hash, card.
"""
import itertools
from pathlib import Path
import json
import platform
import time
import warnings

import joblib
import matplotlib
import numpy as np
import pandas as pd
import sklearn
from sklearn.base import clone
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score, log_loss, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score, roc_curve)
from sklearn.model_selection import GroupKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.naive_bayes import MultinomialNB

from .common import DATA_PROCESSED, MAX_CHARS, MODELS, REPORTS, SEED, sha256_file
from .eval_liar import evaluate_liar

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

warnings.filterwarnings("ignore")
np.random.seed(SEED)
plt.rcParams.update({"figure.dpi": 130, "axes.grid": True, "grid.alpha": 0.25, "axes.spines.top": False, "axes.spines.right": False})
COLORS = {"baseline": "#8a8a8a", "logreg": "#2a6fdb", "random_forest": "#2a9d5c", "mlp": "#d9822b"}
VERSION = 1
STATE_DIR = Path(__file__).resolve().parent / ".cache"


def load():
    parts = {n: pd.read_csv(DATA_PROCESSED / f"{n}.csv.gz") for n in ("train", "val", "test")}
    for p in parts.values():
        p["x"] = p["text"].str.slice(0, MAX_CHARS)
        p["y"] = (p["label"] == "FAKE").astype(int)
        p["group"] = p["group"].fillna("").astype(str)
        p["title"] = p["title"].fillna("")
    return parts


def tfidf():
    return TfidfVectorizer(stop_words="english", ngram_range=(1, 2), min_df=3, max_df=0.9, max_features=30000, sublinear_tf=True, dtype=np.float32)


def make(family, **hp):
    """Full pipeline (vectorizer is part of it, so it is refitted per fold / per split and never sees held-out text)."""
    if family == "baseline":
        clf = MultinomialNB(**hp)  # the baseline fixed in lab 1: TF-IDF + Multinomial Naive Bayes
    elif family == "logreg":
        clf = LogisticRegression(max_iter=2000, solver="liblinear", random_state=SEED, **hp)
    elif family == "random_forest":
        clf = RandomForestClassifier(n_jobs=-1, random_state=SEED, **hp)
    elif family == "mlp":
        clf = MLPClassifier(early_stopping=True, validation_fraction=0.1, n_iter_no_change=4, max_iter=60, random_state=SEED, **hp)
    return Pipeline([("tfidf", tfidf()), ("clf", clf)])


def make_clf(family, **hp):
    return make(family, **hp).named_steps["clf"]


GRIDS = {
    "baseline": {"alpha": [0.01, 0.03, 0.1, 0.3, 1.0]},
    "logreg": {"C": [0.1, 0.3, 1, 3, 10, 30, 100]},
    "random_forest": {"n_estimators": [100, 300], "min_samples_leaf": [1, 3]},
    "mlp": {"hidden_layer_sizes": [(32,), (64,), (128,)], "alpha": [1e-4, 1e-2]},
}
LABELS = {"baseline": "Базовий метод (TF-IDF + MultinomialNB)", "logreg": "Логістична регресія (TF-IDF)",
          "random_forest": "Випадковий ліс (TF-IDF)", "mlp": "Нейронна мережа MLP (TF-IDF)"}


def metrics(y, proba, thr=0.5):
    pred = (proba >= thr).astype(int)
    return {"precision": precision_score(y, pred, zero_division=0), "recall": recall_score(y, pred), "f1": f1_score(y, pred),
            "roc_auc": roc_auc_score(y, proba), "pr_auc": average_precision_score(y, proba), "accuracy": float((pred == y).mean())}


def bootstrap_ci(y, proba, n=1000):
    rng = np.random.default_rng(SEED)
    out = {k: [] for k in ("precision", "recall", "f1", "roc_auc", "pr_auc")}
    for _ in range(n):
        i = rng.integers(0, len(y), len(y))
        if len(set(y[i])) < 2:
            continue
        m = metrics(y[i], proba[i])
        for k in out:
            out[k].append(m[k])
    return {k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] for k, v in out.items()}


def save(fig, name):
    REPORTS.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(REPORTS / name)
    plt.close(fig)


def main(stage="all"):
    t0 = time.time()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    d = load()
    tr, va, te = d["train"], d["val"], d["test"]
    trva = pd.concat([tr, va], ignore_index=True)
    out = {"seed": SEED, "sizes": {k: len(v) for k, v in d.items()}}
    REPORTS.mkdir(parents=True, exist_ok=True)
    if stage in ("all", "search"):
        # ---------- 1. grid search on validation ----------
        vec = tfidf().fit(tr["x"]); Xtr, Xva = vec.transform(tr["x"]), vec.transform(va["x"])
        search_rows, best = [], {}
        for fam, grid in GRIDS.items():
            keys = list(grid)
            for combo in itertools.product(*grid.values()):
                hp = dict(zip(keys, combo))
                t = time.time()
                if fam == "baseline":
                    m = make(fam, **hp).fit(tr["x"], tr["y"]); p = m.predict_proba(va["x"])[:, 1]
                else:  # the TF-IDF vocabulary is fitted on train only and reused for every combination
                    m = make_clf(fam, **hp).fit(Xtr, tr["y"]); p = m.predict_proba(Xva)[:, 1]
                r = {"family": fam, "params": json.dumps(hp, default=str), "val_f1": f1_score(va["y"], p >= .5), "val_pr_auc": average_precision_score(va["y"], p),
                     "val_logloss": log_loss(va["y"], p), "fit_s": time.time() - t}
                search_rows.append(r)
                print(f"{fam:14s} {r['params']:60s} f1={r['val_f1']:.4f} pr_auc={r['val_pr_auc']:.4f} ({r['fit_s']:.1f}s)", flush=True)
                if fam not in best or (r["val_f1"], r["val_pr_auc"]) > (best[fam][1], best[fam][2]):
                    best[fam] = (hp, r["val_f1"], r["val_pr_auc"])
        search = pd.DataFrame(search_rows)
        search.to_csv(REPORTS / "hyperparameter_search.csv", index=False)
        out["best_params"] = {f: b[0] for f, b in best.items()}

        joblib.dump({"search": search, "best": best, "out": out}, STATE_DIR / "s1.joblib")
    if stage in ("all", "final"):
        S = joblib.load(STATE_DIR / "s1.joblib"); search, best, out = S["search"], S["best"], S["out"]
        # ---------- 2. refit on train+val, evaluate on test ----------
        fitted, probas, rows = {}, {}, []
        for fam in GRIDS:
            hp = best[fam][0]
            t = time.time()
            m = make(fam, **hp).fit(trva["x"], trva["y"])
            fit_s = time.time() - t
            t = time.time()
            p = m.predict_proba(te["x"])[:, 1]
            pred_ms = (time.time() - t) / len(te) * 1000
            one = te["x"].iloc[:1]
            t = time.time()
            for _ in range(20):
                m.predict_proba(one)
            single_ms = (time.time() - t) / 20 * 1000
            path = MODELS / f"_tmp_{fam}.joblib"
            joblib.dump(m, path, compress=3)
            size_mb = path.stat().st_size / 1e6
            path.unlink()
            met = metrics(te["y"].values, p)
            ci = bootstrap_ci(te["y"].values, p)
            fitted[fam], probas[fam] = m, p
            rows.append({"family": fam, "model": LABELS[fam], **met, "ci": ci, "fit_s": fit_s, "predict_ms_batch": pred_ms, "predict_ms_single": single_ms,
                         "size_mb": size_mb, "val_f1": best[fam][1], "params": best[fam][0]})
            print(f"TEST {fam:14s} f1={met['f1']:.4f} prec={met['precision']:.4f} rec={met['recall']:.4f} roc={met['roc_auc']:.4f} pr={met['pr_auc']:.4f}", flush=True)

        joblib.dump({"fitted": fitted, "probas": probas, "rows": rows}, STATE_DIR / "s2.joblib")
    if stage in ("all", "cv"):
        S = joblib.load(STATE_DIR / "s1.joblib"); best = S["best"]
        S2 = joblib.load(STATE_DIR / "s2.joblib"); rows = S2["rows"]
        # ---------- 3. grouped 5-fold CV on train+val (spread across folds) ----------
        gkf = GroupKFold(n_splits=5)
        cv = {}
        for fam in GRIDS:
            scores = []
            for a, b in gkf.split(trva, trva["y"], trva["group"]):
                m = make(fam, **best[fam][0]).fit(trva["x"].iloc[a], trva["y"].iloc[a])
                p = m.predict_proba(trva["x"].iloc[b])[:, 1]
                scores.append(metrics(trva["y"].iloc[b].values, p))
            cv[fam] = {k: [s[k] for s in scores] for k in scores[0]}
            print(f"CV {fam:14s} f1 {np.mean(cv[fam]['f1']):.4f} ± {np.std(cv[fam]['f1']):.4f}", flush=True)
        for r in rows:
            r["cv_f1_mean"], r["cv_f1_std"] = float(np.mean(cv[r["family"]]["f1"])), float(np.std(cv[r["family"]]["f1"]))
            r["cv_f1_folds"] = cv[r["family"]]["f1"]


        joblib.dump({"cv": cv, "rows": rows}, STATE_DIR / "s3.joblib")
    if stage in ("all", "plots"):
        S = joblib.load(STATE_DIR / "s1.joblib"); search, best, out = S["search"], S["best"], S["out"]
        S2 = joblib.load(STATE_DIR / "s2.joblib"); fitted, probas = S2["fitted"], S2["probas"]
        S3 = joblib.load(STATE_DIR / "s3.joblib"); cv, rows = S3["cv"], S3["rows"]
        prod = max((f for f in GRIDS if f != "baseline"), key=lambda f: (best[f][1], best[f][2]))
        out["production_family"] = prod; out["models"] = rows; out["cv"] = cv
        # ---------- plots ----------
        fams = list(GRIDS)
        # 1 EDA: class balance + length distribution
        fig, ax = plt.subplots(1, 2, figsize=(10, 3.8))
        for lab, c in (("REAL", "#2a6fdb"), ("FAKE", "#d6453d")):
            ax[0].hist(np.log10(trva[trva.label == lab].text.str.len()), bins=40, alpha=.6, label=lab, color=c)
        ax[0].set(xlabel="log10(кількість символів)", ylabel="Статей", title="Довжина текстів за класами"); ax[0].legend()
        cnt = pd.DataFrame({n: d[n].label.value_counts() for n in d}).T[["REAL", "FAKE"]]
        cnt.plot.bar(ax=ax[1], color=["#2a6fdb", "#d6453d"], rot=0); ax[1].set(title="Розбиття за вибірками", ylabel="Статей")
        save(fig, "01_dataset_overview.png")

        # 2 learning curve vs training-set size (LR) with 3 subsample seeds
        fr = [0.1, 0.2, 0.4, 0.6, 0.8, 1.0]
        lc = {"train": [], "val": []}
        for f in fr:
            a, b = [], []
            for s in range(3):
                idx = np.random.default_rng(SEED + s).choice(len(tr), int(f * len(tr)), replace=False)
                m = make("logreg", **best["logreg"][0]).fit(tr["x"].iloc[idx], tr["y"].iloc[idx])
                a.append(f1_score(tr["y"].iloc[idx], m.predict(tr["x"].iloc[idx]))); b.append(f1_score(va["y"], m.predict(va["x"])))
            lc["train"].append(a); lc["val"].append(b)
        fig, ax = plt.subplots(figsize=(6.2, 4))
        for k, c in (("train", "#8a8a8a"), ("val", "#2a6fdb")):
            mu, sd = np.mean(lc[k], 1), np.std(lc[k], 1)
            ax.plot([int(f * len(tr)) for f in fr], mu, "o-", color=c, label={"train": "навчальна", "val": "валідаційна"}[k]); ax.fill_between([int(f * len(tr)) for f in fr], mu - sd, mu + sd, color=c, alpha=.2)
        ax.set(xlabel="Розмір навчальної вибірки", ylabel="F1", title="Крива навчання: логістична регресія"); ax.legend()
        save(fig, "02_learning_curve_logreg.png")
        out["learning_curve"] = {"sizes": [int(f * len(tr)) for f in fr], "train": [float(np.mean(x)) for x in lc["train"]], "val": [float(np.mean(x)) for x in lc["val"]]}

        # 3 MLP loss per epoch
        mlp = fitted["mlp"].named_steps["clf"]
        fig, ax = plt.subplots(figsize=(6.2, 4))
        ax.plot(range(1, len(mlp.loss_curve_) + 1), mlp.loss_curve_, "o-", color=COLORS["mlp"], label="втрати на навчанні")
        ax2 = ax.twinx(); ax2.grid(False)
        ax2.plot(range(1, len(mlp.validation_scores_) + 1), mlp.validation_scores_, "s--", color="#444", label="точність на внутр. валідації")
        ax.set(xlabel="Епоха", ylabel="Log-loss", title="Крива навчання MLP по епохах"); ax2.set_ylabel("Accuracy")
        h1, l1 = ax.get_legend_handles_labels(); h2, l2 = ax2.get_legend_handles_labels(); ax.legend(h1 + h2, l1 + l2, loc="center right")
        save(fig, "03_learning_curve_mlp_epochs.png")
        out["mlp_epochs"] = len(mlp.loss_curve_)

        # 4 confusion matrices (all models, test)
        fig, ax = plt.subplots(1, 4, figsize=(15, 3.6))
        for a, f in zip(ax, fams):
            cm = confusion_matrix(te["y"], probas[f] >= .5)
            a.imshow(cm, cmap="Blues"); a.grid(False)
            for (i, j), v in np.ndenumerate(cm):
                a.text(j, i, v, ha="center", va="center", color="white" if v > cm.max() / 2 else "black", fontsize=13)
            a.set(xticks=[0, 1], yticks=[0, 1], xticklabels=["REAL", "FAKE"], yticklabels=["REAL", "FAKE"], xlabel="Прогноз", ylabel="Факт", title=LABELS[f].split(" (")[0])
        save(fig, "04_confusion_matrices.png")

        # 5 ROC, 6 PR
        for name, fn, xl, yl, t in (("05_roc_curves.png", roc_curve, "FPR", "TPR", "ROC-криві на тестовій вибірці"),
                                    ("06_pr_curves.png", precision_recall_curve, "Recall", "Precision", "PR-криві на тестовій вибірці")):
            fig, ax = plt.subplots(figsize=(5.6, 4.4))
            for f in fams:
                if fn is roc_curve:
                    x, y, _ = fn(te["y"], probas[f]); lab = f"{LABELS[f].split(' (')[0]} (AUC={roc_auc_score(te['y'], probas[f]):.3f})"
                else:
                    y, x, _ = fn(te["y"], probas[f]); lab = f"{LABELS[f].split(' (')[0]} (AP={average_precision_score(te['y'], probas[f]):.3f})"
                ax.plot(x, y, color=COLORS[f], label=lab)
            if fn is roc_curve: ax.plot([0, 1], [0, 1], "k:", alpha=.5)
            ax.set(xlabel=xl, ylabel=yl, title=t); ax.legend(fontsize=7, loc="lower right" if fn is roc_curve else "lower left")
            save(fig, name)

        # 7 feature importance: top LR coefficients (+ RF impurity importance)
        lr = fitted["logreg"]; vocab = np.array(lr.named_steps["tfidf"].get_feature_names_out()); coef = lr.named_steps["clf"].coef_[0]
        order = np.argsort(coef); top_real, top_fake = order[:15], order[::-1][:15]
        fig, ax = plt.subplots(1, 2, figsize=(11, 4.8))
        ax[0].barh(vocab[top_fake][::-1], coef[top_fake][::-1], color="#d6453d"); ax[0].set(title="Ознаки, що підвищують P(FAKE)", xlabel="Коефіцієнт LR")
        ax[1].barh(vocab[top_real][::-1], coef[top_real][::-1], color="#2a6fdb"); ax[1].set(title="Ознаки, що знижують P(FAKE)", xlabel="Коефіцієнт LR")
        save(fig, "07_feature_importance_logreg.png")
        out["top_fake_terms"] = vocab[top_fake].tolist(); out["top_real_terms"] = vocab[top_real].tolist()
        rf = fitted["random_forest"]; imp = rf.named_steps["clf"].feature_importances_; rv = np.array(rf.named_steps["tfidf"].get_feature_names_out()); oi = np.argsort(imp)[::-1][:15]
        fig, ax = plt.subplots(figsize=(6, 4.8)); ax.barh(rv[oi][::-1], imp[oi][::-1], color=COLORS["random_forest"]); ax.set(title="Випадковий ліс: важливість ознак", xlabel="Зменшення домішки")
        save(fig, "07b_feature_importance_rf.png")

        # 8 model comparison with spread (CV folds as error bars + bootstrap CI)
        fig, ax = plt.subplots(1, 2, figsize=(12, 4.2))
        ax[0].bar([LABELS[f].split(" (")[0] for f in fams], [np.mean(cv[f]["f1"]) for f in fams], yerr=[np.std(cv[f]["f1"]) for f in fams], capsize=5, color=[COLORS[f] for f in fams])
        for i, f in enumerate(fams): ax[0].text(i, np.mean(cv[f]["f1"]) + np.std(cv[f]["f1"]) + .005, f"{np.mean(cv[f]['f1']):.3f}", ha="center", fontsize=9)
        ax[0].set(ylim=(0.5, 1.02), ylabel="F1", title="F1: середнє ± σ по 5 групових фолдах"); ax[0].tick_params(axis="x", labelsize=7, rotation=12)
        lo = [r["f1"] - r["ci"]["f1"][0] for r in rows]; hi = [r["ci"]["f1"][1] - r["f1"] for r in rows]
        ax[1].bar([LABELS[f].split(" (")[0] for f in fams], [r["f1"] for r in rows], yerr=[lo, hi], capsize=5, color=[COLORS[f] for f in fams])
        ax[1].set(ylim=(0.5, 1.02), ylabel="F1", title="F1 на тесті з 95 % bootstrap-ДІ"); ax[1].tick_params(axis="x", labelsize=7, rotation=12)
        save(fig, "08_model_comparison.png")

        # 9 hyper-parameter effect (LR C) + RF/MLP
        s = search[search.family == "logreg"].copy(); s["C"] = s.params.map(lambda x: json.loads(x)["C"])
        fig, ax = plt.subplots(1, 2, figsize=(11, 4))
        ax[0].semilogx(s["C"], s["val_f1"], "o-", color=COLORS["logreg"], label="F1"); ax[0].semilogx(s["C"], s["val_pr_auc"], "s--", color="#555", label="PR-AUC")
        ax[0].set(xlabel="C (сила регуляризації⁻¹)", ylabel="Метрика на валідації", title="Вплив C на якість логістичної регресії"); ax[0].legend()
        m = search[search.family == "mlp"].copy(); m["h"] = m.params.map(lambda x: json.loads(x)["hidden_layer_sizes"][0]); m["a"] = m.params.map(lambda x: json.loads(x)["alpha"])
        for a_, g in m.groupby("a"): ax[1].plot(g["h"], g["val_f1"], "o-", label=f"alpha={a_:g}")
        ax[1].set(xlabel="Нейронів у прихованому шарі", ylabel="F1 на валідації", title="Вплив архітектури MLP"); ax[1].legend()
        save(fig, "09_hyperparameter_effect.png")

        # 10-11 error analysis on the production model
        pm = fitted[prod]; pp = probas[prod]; pred = (pp >= .5).astype(int); err = pred != te["y"].values
        fig, ax = plt.subplots(figsize=(6.4, 4))
        ax.hist(pp[~err], bins=25, alpha=.6, label=f"правильні ({(~err).sum()})", color="#2a9d5c"); ax.hist(pp[err], bins=25, alpha=.8, label=f"помилки ({err.sum()})", color="#d6453d")
        ax.set(xlabel="P(FAKE)", ylabel="Статей", title="Упевненість моделі: правильні відповіді та помилки"); ax.legend()
        save(fig, "10_error_confidence.png")
        te = te.assign(p=pp, err=err, n=te["text"].str.len())
        te["bin"] = pd.qcut(te["n"], 5, duplicates="drop")
        g = te.groupby("bin", observed=True).agg(err_rate=("err", "mean"), n=("err", "size"))
        fig, ax = plt.subplots(1, 2, figsize=(11, 4))
        ax[0].bar([f"{int(i.left)}–{int(i.right)}" for i in g.index], g["err_rate"], color="#d9822b"); ax[0].set(xlabel="Довжина тексту, символів (квінтилі)", ylabel="Частка помилок", title="Помилки за довжиною тексту"); ax[0].tick_params(axis="x", labelsize=7)
        fn = ((pred == 0) & (te["y"] == 1)).sum(); fp = ((pred == 1) & (te["y"] == 0)).sum()
        ax[1].bar(["Пропущений фейк (FN)", "Хибна тривога (FP)"], [fn, fp], color=["#d6453d", "#2a6fdb"]); ax[1].set(ylabel="Статей", title="Структура помилок")
        save(fig, "11_error_by_length_and_type.png")
        worst = te[te.err].assign(conf=lambda x: (x.p - .5).abs()).sort_values("conf", ascending=False).head(10)
        out["error_analysis"] = {"n_errors": int(err.sum()), "fn": int(fn), "fp": int(fp), "error_rate_by_length_bin": {str(k): float(v) for k, v in g["err_rate"].items()},
                                 "worst": [{"title": r.title[:110], "label": r.label, "p_fake": round(float(r.p), 3), "chars": int(r.n)} for r in worst.itertuples()]}

        # 12 baseline vs best: delta on test (answers defence question 3)
        # (numbers go to the table; the chart is the grouped bar of all metrics)
        fig, ax = plt.subplots(figsize=(9, 4)); w = .2; mk = ["precision", "recall", "f1", "pr_auc"]
        for i, f in enumerate(fams): ax.bar(np.arange(len(mk)) + i * w, [metrics(te["y"].values, probas[f])[k] for k in mk], w, label=LABELS[f].split(" (")[0], color=COLORS[f])
        ax.set(xticks=np.arange(len(mk)) + 1.5 * w, xticklabels=["Precision", "Recall", "F1", "PR-AUC"], ylim=(0.5, 1.02), title="Усі метрики на тестовій вибірці"); ax.legend(fontsize=8, ncol=2)
        save(fig, "12_metrics_by_model.png")

            # 14 cross-domain generalisation on LIAR (short political statements): the model never saw this domain
        out["liar"] = evaluate_liar(fitted, LABELS, COLORS, save, REPORTS)

        # ---------- artifact, hash, card ----------
        MODELS.mkdir(exist_ok=True)
        path = MODELS / f"model_v{VERSION}.joblib"
        joblib.dump(pm, path, compress=3)
        out["artifact"] = {"file": path.name, "sha256": sha256_file(path), "size_bytes": path.stat().st_size, "version": VERSION, "family": prod,
                           "sklearn": sklearn.__version__, "python": platform.python_version()}
        out["train_total_s"] = time.time() - t0
        (REPORTS / "metrics.json").write_text(json.dumps(out, indent=2, ensure_ascii=False, default=float))
        (MODELS / f"model_v{VERSION}.sha256").write_text(out["artifact"]["sha256"] + "\n")
        print("production:", prod, out["artifact"]["sha256"], f"total {out['train_total_s']:.0f}s")



if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else "all")
