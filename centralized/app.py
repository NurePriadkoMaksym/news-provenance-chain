"""ЛР 4, крок 5: спрощений централізований варіант того самого головного сценарію — без блокчейну.

Звичайний сервер (FastAPI) і база даних (SQLite у режимі WAL). Сервер сам зберігає текст, рахує хеш,
викликає ту саму модель (model_v1) синхронно і веде ринок перевірки як рядки в таблицях.
Довіра повністю до оператора: журнал аудиту — звичайна таблиця, яку адміністратор може переписати.

    uvicorn centralized.app:app --port 8100        # env: CENTRAL_DB (default centralized/central.db)
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from backend.validation import validate_text
from ml.common import normalize
from ml.predict import predict

DB = Path(os.environ.get("CENTRAL_DB", Path(__file__).resolve().parent / "central.db"))
SLASH = 0.5
_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS publishers (api_key TEXT PRIMARY KEY, name TEXT, reputation INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS articles (id INTEGER PRIMARY KEY AUTOINCREMENT, content_hash TEXT UNIQUE, publisher TEXT, text TEXT,
    source_url TEXT, published_at REAL, status TEXT, fake_probability INTEGER, model_sha TEXT, explanation TEXT);
CREATE TABLE IF NOT EXISTS stakes (article_id INTEGER, verifier TEXT, side INTEGER, amount INTEGER, claimed INTEGER DEFAULT 0,
    PRIMARY KEY (article_id, verifier));
CREATE TABLE IF NOT EXISTS rounds (article_id INTEGER PRIMARY KEY, deadline REAL, outcome INTEGER, finalized INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, action TEXT, payload TEXT);
"""


def db() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        c = sqlite3.connect(DB, timeout=30, isolation_level=None)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.executescript(SCHEMA)
        _local.c = c
    return c


def audit(c, actor, action, payload):
    c.execute("INSERT INTO audit (ts, actor, action, payload) VALUES (?,?,?,?)", (time.time(), actor, action, json.dumps(payload)))


app = FastAPI(title="Centralized news provenance (lab 4 baseline)")


class PublisherIn(BaseModel):
    name: str


class ArticleIn(BaseModel):
    text: str
    sourceUrl: str = ""


class StakeIn(BaseModel):
    side: int  # 1 agree with the model, 2 disagree
    amount: int


@app.post("/c/publishers")
def register_publisher(body: PublisherIn, x_api_key: str = Header(...)):
    c = db()
    c.execute("INSERT OR IGNORE INTO publishers (api_key, name) VALUES (?,?)", (x_api_key, body.name))
    return {"ok": True}


@app.post("/c/articles")
def register_article(body: ArticleIn, x_api_key: str = Header(...)):
    issues = validate_text(body.text)
    if issues:
        raise HTTPException(422, issues)
    c = db()
    if not c.execute("SELECT 1 FROM publishers WHERE api_key=?", (x_api_key,)).fetchone():
        raise HTTPException(403, "publisher not registered")
    h = hashlib.sha3_256(normalize(body.text).encode()).hexdigest()
    pred = predict(body.text)  # same model, called synchronously: no oracle, no event, no second transaction
    try:
        c.execute("BEGIN IMMEDIATE")
        cur = c.execute("INSERT INTO articles (content_hash, publisher, text, source_url, published_at, status, fake_probability, model_sha, explanation) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (h, x_api_key, body.text, body.sourceUrl, time.time(), "Scored", pred["fakeProbability"], pred["modelSha256"],
                                                      json.dumps(pred["features"])))
        audit(c, x_api_key, "registerArticle+score", {"id": cur.lastrowid, "hash": h, "score": pred["fakeProbability"]})
        c.execute("COMMIT")
    except sqlite3.IntegrityError:
        c.execute("ROLLBACK")
        raise HTTPException(409, "article already exists")
    return {"id": cur.lastrowid, "contentHash": h, "fakeProbability": pred["fakeProbability"]}


@app.get("/c/articles/{aid}")
def get_article(aid: int):
    r = db().execute("SELECT id, content_hash, publisher, published_at, status, fake_probability, model_sha FROM articles WHERE id=?", (aid,)).fetchone()
    if not r:
        raise HTTPException(404, "not found")
    return dict(zip(["id", "contentHash", "publisher", "publishedAt", "status", "fakeProbability", "modelSha256"], r))


@app.post("/c/articles/{aid}/round")
def open_round(aid: int, period: float = 60):
    c = db()
    c.execute("BEGIN IMMEDIATE")
    c.execute("INSERT OR REPLACE INTO rounds (article_id, deadline, outcome, finalized) VALUES (?,?,0,0)", (aid, time.time() + period))
    c.execute("UPDATE articles SET status='UnderReview' WHERE id=?", (aid,))
    audit(c, "anyone", "openRound", {"id": aid})
    c.execute("COMMIT")
    return {"ok": True}


@app.post("/c/articles/{aid}/stake")
def stake(aid: int, body: StakeIn, x_api_key: str = Header(...)):
    c = db()
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("INSERT INTO stakes (article_id, verifier, side, amount) VALUES (?,?,?,?)", (aid, x_api_key, body.side, body.amount))
    except sqlite3.IntegrityError:
        c.execute("ROLLBACK")
        raise HTTPException(409, "already staked")
    audit(c, x_api_key, "stake", {"id": aid, "side": body.side, "amount": body.amount})
    c.execute("COMMIT")
    return {"ok": True}


@app.post("/c/articles/{aid}/finalize")
def finalize(aid: int, force: bool = False):
    c = db()
    c.execute("BEGIN IMMEDIATE")
    rnd = c.execute("SELECT deadline, finalized FROM rounds WHERE article_id=?", (aid,)).fetchone()
    if not rnd or rnd[1] or (time.time() < rnd[0] and not force):
        c.execute("ROLLBACK")
        raise HTTPException(409, "round not finalizable")
    agree = c.execute("SELECT COALESCE(SUM(amount),0) FROM stakes WHERE article_id=? AND side=1", (aid,)).fetchone()[0]
    dis = c.execute("SELECT COALESCE(SUM(amount),0) FROM stakes WHERE article_id=? AND side=2", (aid,)).fetchone()[0]
    outcome = 0 if agree == dis or 0 in (agree, dis) else (1 if agree > dis else 2)
    score = c.execute("SELECT fake_probability, publisher FROM articles WHERE id=?", (aid,)).fetchone()
    credible = (outcome == 1) == (score[0] < 50) if outcome else None
    status = "Unverified" if outcome == 0 else ("ConfirmedCredible" if credible else "ConfirmedFake")
    c.execute("UPDATE rounds SET outcome=?, finalized=1 WHERE article_id=?", (outcome, aid))
    c.execute("UPDATE articles SET status=? WHERE id=?", (status, aid))
    if outcome:
        c.execute("UPDATE publishers SET reputation = reputation + ? WHERE api_key=?", (10 if credible else -20, score[1]))
    audit(c, "anyone", "finalize", {"id": aid, "status": status})
    c.execute("COMMIT")
    return {"status": status}


@app.get("/c/audit")
def audit_log(limit: int = 100):
    rows = db().execute("SELECT id, ts, actor, action, payload FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(zip(["id", "ts", "actor", "action", "payload"], r)) for r in rows]
