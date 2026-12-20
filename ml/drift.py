"""Data drift detection (extra task): Population Stability Index of the score and of text length
against a held-out reference. PSI < 0.1 stable, 0.1-0.25 moderate, > 0.25 alert.

    python -m ml.drift           # demo: test split (no drift) vs. artificially shifted batch -> reports/ml/13_drift_demo.png
"""
import json

import numpy as np
import pandas as pd

from .common import DATA_PROCESSED, REPORTS
from .predict import load

ALERT = 0.25


def psi(reference, current, bins=10):
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    r = np.histogram(reference, edges)[0] / len(reference) + 1e-4
    c = np.histogram(current, edges)[0] / len(current) + 1e-4
    return float(np.sum((c - r) * np.log(c / r)))


def report(ref_df, cur_df, model):
    s = lambda d: model.predict_proba(d["text"].str.slice(0, 20000))[:, 1]
    res = {"psi_score": psi(s(ref_df), s(cur_df)), "psi_log_length": psi(np.log1p(ref_df.text.str.len()), np.log1p(cur_df.text.str.len())),
           "mean_score_ref": float(s(ref_df).mean()), "mean_score_cur": float(s(cur_df).mean()), "n_cur": int(len(cur_df))}
    res["alert"] = max(res["psi_score"], res["psi_log_length"]) > ALERT
    return res


def main():
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    model, _ = load()
    # The reference must be scored on data the model has NOT been trained on (train+val were), otherwise its scores
    # are over-confident and every new batch looks "drifted". Half of the held-out test split is the reference.
    held = pd.read_csv(DATA_PROCESSED / "test.csv.gz").sample(frac=1, random_state=42)
    ref, te = held.iloc[: len(held) // 2], held.iloc[len(held) // 2:]
    shifted = te[te.text.str.len() < 1800]  # simulated drift: only short breaking-news items arrive
    ok, bad = report(ref, te, model), report(ref, shifted, model)
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.9))
    sc = lambda d: model.predict_proba(d["text"].str.slice(0, 20000))[:, 1]
    for d, lab, c in ((ref, "референс (held-out)", "#8a8a8a"), (te, f"чиста партія, PSI={ok['psi_score']:.2f}", "#2a6fdb"), (shifted, f"зсунута партія, PSI={bad['psi_score']:.2f}", "#d6453d")):
        ax[0].hist(sc(d), bins=20, density=True, histtype="step", lw=2, color=c, label=lab)
    ax[0].set(xlabel="P(FAKE)", ylabel="Щільність", title="Розподіл оцінок моделі"); ax[0].legend(fontsize=8)
    ax[1].bar(["чиста", "зсунута"], [max(ok["psi_score"], ok["psi_log_length"]), max(bad["psi_score"], bad["psi_log_length"])], color=["#2a6fdb", "#d6453d"])
    ax[1].axhline(ALERT, ls="--", color="k"); ax[1].text(0.5, ALERT + .01, "поріг сповіщення 0.25", ha="center", fontsize=8)
    ax[1].set(ylabel="Макс. PSI (оцінка, довжина)", title="Сповіщення про дрейф")
    fig.tight_layout(); fig.savefig(REPORTS / "13_drift_demo.png", dpi=130)
    (REPORTS / "drift_demo.json").write_text(json.dumps({"test": ok, "shifted": bad}, indent=2), encoding="utf-8")
    print(json.dumps({"test": ok, "shifted": bad}, indent=2))


if __name__ == "__main__":
    main()
