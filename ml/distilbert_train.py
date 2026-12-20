"""Advanced model from lab 1 (DistilBERT). NOT run in the development sandbox: it has no GPU and no access
to Hugging Face. Run on Colab / a GPU machine:

    pip install transformers torch accelerate
    python -m ml.prepare_data && python -m ml.distilbert_train

Same split files as the classical models (ml/data/processed), same metrics, same LIAR check, so the comparison table is fair.
Training: 2 epochs, lr 2e-5, batch 16, max_len 256, seed 42. Output: ml/models/distilbert_v1/ + reports/ml/distilbert_metrics.json
"""
import json

import numpy as np
import pandas as pd

from .common import DATA_PROCESSED, MODELS, REPORTS, SEED, model_input
from .eval_liar import load_liar


def main():
    import torch
    from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score, roc_auc_score
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, Trainer, TrainingArguments

    torch.manual_seed(SEED)
    name = "distilbert-base-uncased"
    tok = AutoTokenizer.from_pretrained(name)
    model = AutoModelForSequenceClassification.from_pretrained(name, num_labels=2)
    parts = {n: pd.read_csv(DATA_PROCESSED / f"{n}.csv.gz") for n in ("train", "val", "test")}

    class DS(torch.utils.data.Dataset):
        def __init__(self, texts, y):
            self.enc = tok([model_input(t) for t in texts], truncation=True, max_length=256, padding=True)
            self.y = list(y)
        def __len__(self): return len(self.y)
        def __getitem__(self, i): return {**{k: torch.tensor(v[i]) for k, v in self.enc.items()}, "labels": torch.tensor(self.y[i])}

    ds = {n: DS(p["text"], (p["label"] == "FAKE").astype(int)) for n, p in parts.items()}
    args = TrainingArguments(output_dir=str(MODELS / "distilbert_v1"), num_train_epochs=2, learning_rate=2e-5, per_device_train_batch_size=16,
                             per_device_eval_batch_size=64, eval_strategy="epoch", save_strategy="no", seed=SEED, report_to=[])
    trainer = Trainer(model=model, args=args, train_dataset=ds["train"], eval_dataset=ds["val"])
    trainer.train()
    trainer.save_model(str(MODELS / "distilbert_v1"))

    def proba(texts, y):
        out = trainer.predict(DS(texts, y)).predictions
        e = np.exp(out - out.max(1, keepdims=True))
        return (e / e.sum(1, keepdims=True))[:, 1]

    def metrics(y, p):
        pred = (p >= .5).astype(int)
        return {"precision": precision_score(y, pred), "recall": recall_score(y, pred), "f1": f1_score(y, pred),
                "roc_auc": roc_auc_score(y, p), "pr_auc": average_precision_score(y, p), "share_predicted_fake": float(pred.mean())}

    te = parts["test"]; yte = (te["label"] == "FAKE").astype(int).values
    liar = load_liar().sample(3000, random_state=SEED)  # a 3000-statement sample keeps the GPU run short
    res = {"test": metrics(yte, proba(te["text"], yte)), "liar": metrics(liar["y"].values, proba(liar["statement"], liar["y"]))}
    (REPORTS / "distilbert_metrics.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
