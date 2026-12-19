# ML-частина (ЛР 3)

```bash
pip install -r ml/requirements.txt
# дані: за замовчуванням McIntire "Fake or Real News" (ml/data/raw). Для ISOT покладіть True.csv і Fake.csv у ml/data/raw/
python -m ml.prepare_data              # очищення, дедублікація, групове розбиття 70/15/15
python -m ml.train search && python -m ml.train final && python -m ml.train cv && python -m ml.train plots   # ~9 хв, 4 кроки
python -m ml.model_card && python -m ml.drift
python -m pytest ml/tests -q
python -m ml.distilbert_train          # лише на GPU / Colab (потрібен доступ до Hugging Face)
```
`python -m ml.train` без аргументу виконує всі етапи підряд (довше за 5 хв на слабкій машині).
Результати: `reports/ml/` (графіки, `metrics.json`, `hyperparameter_search.csv`), `ml/MODEL_CARD.md`, `ml/models/model_v1.{joblib,sha256}`.
