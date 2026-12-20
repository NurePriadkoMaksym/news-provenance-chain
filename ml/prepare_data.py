"""Step 1. Reproducible data preparation: python -m ml.prepare_data

cleaning -> deduplication -> group-aware 70/15/15 split -> ml/data/processed/{train,val,test}.csv.gz
Leakage controls (see report): exact duplicates removed, articles with the same title stay in one split.
"""
import json
import re
import zipfile

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupShuffleSplit

from .common import DATA_PROCESSED, DATA_RAW, SEED, normalize

MIN_CHARS = 200


ISOT_DIR = DATA_RAW.parent
# ISOT leaks the source: real texts start with "WASHINGTON (Reuters) - ". Without removing it any model scores ~99 % by spotting "Reuters".
DATELINE = re.compile(r"^\s*[A-Z][A-Za-z0-9 .,'/&-]{0,50}\((?:Reuters|REUTERS)\)\s*[-\u2013\u2014]*\s*")


def load_isot(directory=ISOT_DIR) -> pd.DataFrame:
    """ISOT: True.csv + Fake.csv (title,text,subject,date). `subject` and `date` are dropped: they separate the classes by themselves."""
    parts = []
    for name, label in (("True.csv", "REAL"), ("Fake.csv", "FAKE")):
        d = pd.read_csv(directory / name, usecols=["title", "text"]).assign(label=label)
        parts.append(d)
    df = pd.concat(parts, ignore_index=True)
    df["text"] = df["text"].fillna("").map(lambda t: re.sub(r"\(?\bReuters\b\)?", "", DATELINE.sub("", str(t))))
    df["src_id"] = range(len(df))
    return df


def load_raw() -> pd.DataFrame:
    if (ISOT_DIR / "True.csv").exists() and (ISOT_DIR / "Fake.csv").exists():
        print("using ISOT")
        return load_isot()
    print("ISOT not found - using the McIntire 'Fake or Real News' set")
    with zipfile.ZipFile(DATA_RAW) as z:  # the archive also holds a __MACOSX service folder
        with z.open("fake_or_real_news.csv") as f:
            df = pd.read_csv(f).rename(columns={"Unnamed: 0": "src_id"})
    df["label"] = df["label"].str.upper().str.strip()
    return df


def clean(df: pd.DataFrame):
    log = {"raw_rows": int(len(df))}
    df = df.dropna(subset=["text", "title", "label"]).copy()
    log["after_dropna"] = int(len(df))
    df["text"] = df["text"].map(normalize)
    df["title"] = df["title"].map(normalize)
    df = df[df["text"].str.len() >= MIN_CHARS]
    log["after_min_length"] = int(len(df))
    # exact duplicates by text: keep the first; conflicting labels for one text are dropped entirely
    conflict = df.groupby("text")["label"].nunique()
    conflict = set(conflict[conflict > 1].index)
    df = df[~df["text"].isin(conflict)]
    log["dropped_conflicting_labels"] = len(conflict)
    df = df.drop_duplicates("text")
    log["after_dedup_text"] = int(len(df))
    # outliers: extremely long texts are kept (hash covers them) but flagged; the model clips them
    cap = int(df["text"].str.len().quantile(0.995))
    df["is_long_outlier"] = df["text"].str.len() > cap
    log["length_p995"] = cap
    # group key: same normalized title => same story, must share a split
    df["group"] = df["title"].str.lower().str.replace(r"[^a-z0-9]+", " ", regex=True).str.strip()
    df = df.reset_index(drop=True)
    return df, log


def split(df: pd.DataFrame):
    groups = df["group"].values
    gss = GroupShuffleSplit(n_splits=1, test_size=0.30, random_state=SEED)
    train_idx, rest_idx = next(gss.split(df, df["label"], groups))
    rest = df.iloc[rest_idx]
    gss2 = GroupShuffleSplit(n_splits=1, test_size=0.50, random_state=SEED)
    val_i, test_i = next(gss2.split(rest, rest["label"], rest["group"].values))
    return df.iloc[train_idx], rest.iloc[val_i], rest.iloc[test_i]


def main():
    DATA_PROCESSED.mkdir(parents=True, exist_ok=True)
    df, log = clean(load_raw())
    tr, va, te = split(df)
    for name, part in (("train", tr), ("val", va), ("test", te)):
        part.to_csv(DATA_PROCESSED / f"{name}.csv.gz", index=False)
    # leakage checks that run on every build
    g = [set(p["group"]) for p in (tr, va, te)]
    t = [set(p["text"]) for p in (tr, va, te)]
    assert not (g[0] & g[1] or g[0] & g[2] or g[1] & g[2]), "group leakage between splits"
    assert not (t[0] & t[1] or t[0] & t[2] or t[1] & t[2]), "text leakage between splits"
    log["split_sizes"] = {"train": len(tr), "val": len(va), "test": len(te)}
    log["label_share_fake"] = {n: round(float((p.label == "FAKE").mean()), 4) for n, p in (("train", tr), ("val", va), ("test", te))}
    log["seed"] = SEED
    (DATA_PROCESSED / "prepare_log.json").write_text(json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(log, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
