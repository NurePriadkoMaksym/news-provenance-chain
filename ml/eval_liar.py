"""Cross-domain check from lab 1 (sources 1 and 3): models trained on long articles are scored on LIAR,
12.8k short fact-checked statements. LIAR is NEVER used for training or model selection.

LIAR 6-class scale -> binary: pants-fire, false, barely-true => FAKE (1); half-true, mostly-true, true => REAL (0).
Expected: a clear drop (short text, different style); the size of the drop is the finding.
"""
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score, roc_auc_score

from .common import ROOT, model_input

LIAR_DIR = ROOT / "data" / "raw" / "liar"
FAKE_LABELS = {"pants-fire", "false", "barely-true"}
COLS = ["id", "jsonid", "label", "statement", "subject", "speaker", "job", "state", "party", "c1", "c2", "c3", "c4", "c5", "context", "justification"]


def load_liar():
    parts = [pd.read_csv(LIAR_DIR / f"{n}2.tsv", sep="\t", header=None, names=COLS, quoting=3, dtype=str) for n in ("train", "val", "test")]
    df = pd.concat(parts, ignore_index=True).dropna(subset=["statement", "label"])
    df["y"] = df["label"].isin(FAKE_LABELS).astype(int)
    df["x"] = df["statement"].map(model_input)
    return df


def evaluate_liar(fitted, labels, colors, save, reports):
    if not (LIAR_DIR / "test2.tsv").exists():
        print("LIAR not found - skipping cross-domain evaluation")
        return None
    import matplotlib.pyplot as plt
    df = load_liar()
    res = {"n": int(len(df)), "share_fake": float(df.y.mean()), "median_words": float(df.x.str.split().str.len().median()), "models": {}}
    for fam, m in fitted.items():
        p = m.predict_proba(df["x"])[:, 1]
        pred = (p >= .5).astype(int)
        res["models"][fam] = {"precision": float(precision_score(df.y, pred, zero_division=0)), "recall": float(recall_score(df.y, pred)),
                              "f1": float(f1_score(df.y, pred)), "roc_auc": float(roc_auc_score(df.y, p)), "pr_auc": float(average_precision_score(df.y, p)),
                              "share_predicted_fake": float(pred.mean())}
        print(f"LIAR {fam:14s} f1={res['models'][fam]['f1']:.3f} auc={res['models'][fam]['roc_auc']:.3f} predicted_fake={pred.mean():.2f}", flush=True)
    fams = list(fitted)
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    ax[0].bar([labels[f].split(" (")[0] for f in fams], [res["models"][f]["roc_auc"] for f in fams], color=[colors[f] for f in fams])
    ax[0].axhline(0.5, ls="--", color="k"); ax[0].set(ylim=(0.4, 1), ylabel="ROC-AUC", title="LIAR (чужий домен): ROC-AUC, 0.5 = випадково"); ax[0].tick_params(axis="x", labelsize=7, rotation=12)
    ax[1].bar([labels[f].split(" (")[0] for f in fams], [res["models"][f]["share_predicted_fake"] for f in fams], color=[colors[f] for f in fams])
    ax[1].axhline(res["share_fake"], ls="--", color="k"); ax[1].text(0, res["share_fake"] + .02, f"справжня частка фейків {res['share_fake']:.2f}", fontsize=8)
    ax[1].set(ylim=(0, 1), ylabel="Частка статей, названих фейком", title="LIAR: зсув порога"); ax[1].tick_params(axis="x", labelsize=7, rotation=12)
    save(fig, "14_liar_generalisation.png")
    return res


def evaluate_lab1_protocol(model):
    """Protocol fixed in lab 1: LIAR test split only, true/mostly-true = REAL, false/pants-fire = FAKE, intermediate labels dropped."""
    df = pd.read_csv(LIAR_DIR / "test2.tsv", sep="\t", header=None, names=COLS, quoting=3, dtype=str).dropna(subset=["statement", "label"])
    df = df[df.label.isin({"true", "mostly-true", "false", "pants-fire"})].copy()
    df["y"] = df.label.isin({"false", "pants-fire"}).astype(int)
    p = model.predict_proba(df["statement"].map(model_input))[:, 1]
    pred = (p >= .5).astype(int)
    return {"n": int(len(df)), "share_fake": float(df.y.mean()), "precision": float(precision_score(df.y, pred, zero_division=0)), "recall": float(recall_score(df.y, pred)),
            "f1": float(f1_score(df.y, pred)), "roc_auc": float(roc_auc_score(df.y, p)), "pr_auc": float(average_precision_score(df.y, p)), "share_predicted_fake": float(pred.mean())}


if __name__ == "__main__":
    import json
    from .common import REPORTS
    from .predict import load
    res = evaluate_lab1_protocol(load()[0])
    (REPORTS / "liar_lab1_protocol.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))
