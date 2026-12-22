"""Server API (lab 3, step 7): everything the interface needs that is not in the chain: off-chain files, integrity
verification, model reference data and analytics. The API never holds keys and never sends transactions;
the browser signs them with the user's wallet. OpenAPI: /docs, /openapi.json.

    uvicorn backend.app:app --port 8000        # env: RPC_URL, NETWORK, OFFCHAIN_DIR, ORACLE_STATE
"""
import json
import os
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from web3 import Web3

from ml.common import REPORTS, normalize
from ml.predict import predict
from oracle.chain import Chain
from oracle.storage import LocalStore

from .validation import MAX_CHARS_UPLOAD, validate_text

STATUSES = ["None", "Registered", "Scored", "UnderReview", "ConfirmedCredible", "ConfirmedFake", "Unverified"]
ORACLE_STATE = Path(os.environ.get("ORACLE_STATE", Path(__file__).resolve().parent.parent / "oracle" / "state.json"))

app = FastAPI(title="News Provenance API", version="1.0.0",
              description="Off-chain files, integrity verification, model reference data and analytics for the news provenance system. "
                          "Chain data is read-only here; the interface reads the audit trail directly from the blockchain.")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(","), allow_methods=["GET", "POST"], allow_headers=["*"])


# ---------- dependencies (overridden in tests) ----------
@lru_cache
def get_chain() -> Chain:
    return Chain(os.environ.get("RPC_URL", "http://127.0.0.1:8545"), os.environ.get("NETWORK", "localhost"))


def get_store() -> LocalStore:
    return LocalStore()  # reads OFFCHAIN_DIR at call time


# ---------- schemas ----------
class TextIn(BaseModel):
    text: str = Field(..., description="Article text (UTF-8).")


class UploadOut(BaseModel):
    cid: str = Field(..., description="CIDv1 of the stored text; goes to registerArticle as contentCID.")
    contentHash: str = Field(..., description="keccak256(normalize(text)); goes to registerArticle as contentHash.")
    chars: int
    alreadyStored: bool


class Feature(BaseModel):
    token: str
    contribution: float
    direction: Literal["fake", "real"]
    inText: bool | None = Field(None, description="False for a word whose absence moved the score (SHAP covers absent features too).")


class AnalyzeOut(BaseModel):
    fakeProbability: int = Field(..., ge=0, le=100)
    probability: float
    unit: str
    method: str | None = Field(None, description="Explanation method, e.g. exact linear SHAP.")
    baseValue: float | None = Field(None, description="SHAP base value E[f(x)] in log-odds; baseValue + sum of all contributions = log-odds of the score.")
    features: list[Feature]
    modelSha256: str
    truncated: bool
    note: str = "Preview only: nothing is written to the chain. The official score comes from the oracle after registration."


class ArticleOut(BaseModel):
    id: int
    contentHash: str
    publisher: str
    publishedAt: int
    status: str
    contentCID: str | None
    sourceUrl: str | None
    scored: bool
    fakeProbability: int | None = None
    versionId: int | None = None
    scoreTx: str | None = None
    registerTx: str | None = None
    explanationCID: str | None = None


class Step(BaseModel):
    name: str
    ok: bool | None = Field(..., description="true / false, or null when the step does not apply yet (e.g. no score).")
    detail: str


class IntegrityOut(BaseModel):
    articleId: int
    ok: bool
    steps: list[Step]


class ModelVersionOut(BaseModel):
    versionId: int
    modelHash: str
    active: bool
    registeredAt: int
    metadataURI: str | None
    cardVerified: bool | None
    card: dict | None
    isLocalModel: bool


class SummaryOut(BaseModel):
    articles: int
    byStatus: dict[str, int]
    scoreHistogram: list[int] = Field(..., description="10 bins of width 10 over fakeProbability.")
    modelVersions: int
    oracle: dict


class DriftOut(BaseModel):
    status: Literal["ok", "alert", "insufficient"]
    alert: bool
    psi: float | None = Field(..., description="Population Stability Index of the on-chain scores against the held-out reference.")
    threshold: float
    n: int = Field(..., description="How many of the latest on-chain scores were compared.")
    minN: int
    meanReference: float
    meanCurrent: float | None


class ConfigOut(BaseModel):
    chainId: int
    rpcUrl: str = Field(..., description="Public RPC URL the browser uses for direct chain reads (audit screen).")
    startBlock: int
    addresses: dict[str, str]


class HealthOut(BaseModel):
    ok: bool
    chainId: int
    block: int
    localModelSha256: str | None
    localModelRegistered: bool


# ---------- helpers ----------
def _hex(b) -> str:
    return "0x" + bytes(b).hex()


def start_block(chain: Chain) -> int:
    return chain.deployment.get("startBlock", 0)


def read_article(chain: Chain, article_id: int) -> ArticleOut:
    if article_id < 0 or not chain.registry.functions.articleExists(article_id).call():
        raise HTTPException(404, f"Article {article_id} does not exist")
    sb = start_block(chain)
    content_hash, publisher, published_at, status, _ = chain.registry.functions.getArticle(article_id).call()
    reg = chain.registry.events.ArticleRegistered().get_logs(from_block=sb, argument_filters={"articleId": article_id})
    out = ArticleOut(id=article_id, contentHash=_hex(content_hash), publisher=publisher, publishedAt=published_at, status=STATUSES[status],
                     contentCID=reg[0]["args"]["contentCID"] if reg else None, sourceUrl=reg[0]["args"]["sourceUrl"] if reg else None,
                     registerTx=_hex(reg[0]["transactionHash"]) if reg else None, scored=False)
    if chain.oracle.functions.hasScore(article_id).call():
        score = chain.oracle.functions.getScore(article_id).call()
        ev = chain.oracle.events.ScoreSubmitted().get_logs(from_block=sb, argument_filters={"articleId": article_id})
        out.scored, out.fakeProbability, out.versionId = True, score[0], score[1]
        if ev:
            out.scoreTx, out.explanationCID = _hex(ev[0]["transactionHash"]), ev[0]["args"]["explanationCID"]
    return out


def oracle_state() -> dict:
    if not ORACLE_STATE.exists():
        return {"available": False}
    d = json.loads(ORACLE_STATE.read_text(encoding="utf-8"))
    counts = Counter(a["status"] for a in d["articles"].values())
    failed = {k: v.get("error") for k, v in d["articles"].items() if v["status"] == "failed"}
    return {"available": True, "lastBlock": d["lastBlock"], "counts": dict(counts), "failed": failed}


def local_model_sha() -> str | None:
    try:
        from ml.predict import load
        return load()[1]
    except Exception:
        return None


# ---------- endpoints ----------
@app.get("/api/config", response_model=ConfigOut, tags=["system"], summary="Contract addresses and RPC URL for the web interface")
def config(chain: Chain = Depends(get_chain)):
    d = chain.deployment
    return ConfigOut(chainId=d["chainId"], rpcUrl=os.environ.get("PUBLIC_RPC_URL", os.environ.get("RPC_URL", "http://127.0.0.1:8545")), startBlock=d.get("startBlock", 0),
                     addresses={k: v["address"] for k, v in d["contracts"].items()})



@app.get("/api/health", response_model=HealthOut, tags=["system"], summary="Chain connection and local model registration")
def health(chain: Chain = Depends(get_chain)):
    sha = local_model_sha()
    registered = False
    if sha:
        for v in range(1, chain.oracle.functions.modelVersionCount().call() + 1):
            h, _, _, active = chain.oracle.functions.getModelVersion(v).call()
            registered = registered or (active and bytes(h).hex() == sha)
    return HealthOut(ok=True, chainId=chain.w3.eth.chain_id, block=chain.w3.eth.block_number, localModelSha256=sha, localModelRegistered=registered)


@app.post("/api/articles/upload", response_model=UploadOut, tags=["files"], summary="Store an article text off-chain and get the values for registerArticle",
          responses={413: {"description": "Text too large"}, 422: {"description": "Input is not suitable for the model"}})
def upload(body: TextIn, store: LocalStore = Depends(get_store)):
    if len(body.text) > MAX_CHARS_UPLOAD * 2:
        raise HTTPException(413, "Text is too large")
    issues = validate_text(body.text)
    if issues:
        raise HTTPException(422, {"message": "The text is not suitable for the model", "issues": issues})
    from oracle.storage import cid_v1_raw
    already = (store.dir / cid_v1_raw(body.text.encode("utf-8"))).exists()
    cid = store.put(body.text)  # the exact bytes the publisher sent: the CID and the hash are computed from what is stored
    return UploadOut(cid=cid, contentHash=_hex(Web3.keccak(text=normalize(body.text))), chars=len(normalize(body.text)), alreadyStored=already)


@app.post("/api/analyze", response_model=AnalyzeOut, tags=["model"], summary="Preview of the model decision without writing to the chain",
          responses={422: {"description": "Input is not suitable for the model"}})
def analyze(body: TextIn):
    issues = validate_text(body.text)
    if issues:
        raise HTTPException(422, {"message": "The text is not suitable for the model", "issues": issues})
    r = predict(body.text)
    return AnalyzeOut(**{k: r[k] for k in ("fakeProbability", "probability", "unit", "method", "baseValue", "features", "modelSha256", "truncated") if k in r})


@app.get("/api/articles", response_model=list[ArticleOut], tags=["articles"], summary="Articles known to the registry with their scores")
def list_articles(limit: int = 50, offset: int = 0, chain: Chain = Depends(get_chain)):
    total = len(chain.registry.events.ArticleRegistered().get_logs(from_block=start_block(chain)))
    ids = list(range(total))[::-1][offset: offset + min(limit, 200)]
    return [read_article(chain, i) for i in ids]


@app.get("/api/articles/{article_id}", response_model=ArticleOut, tags=["articles"], summary="One article: provenance, status, score")
def get_article(article_id: int, chain: Chain = Depends(get_chain)):
    return read_article(chain, article_id)


@app.get("/api/articles/{article_id}/content", tags=["files"], summary="Article text from the off-chain store (CID-verified)")
def content(article_id: int, chain: Chain = Depends(get_chain), store: LocalStore = Depends(get_store)):
    art = read_article(chain, article_id)
    if not art.contentCID:
        raise HTTPException(404, "No ArticleRegistered event for this article")
    try:
        text = store.get(art.contentCID).decode("utf-8")
    except FileNotFoundError:
        raise HTTPException(404, "Text is not available in the off-chain store")
    except ValueError:
        raise HTTPException(409, "Stored bytes do not match their CID: the off-chain file was altered")
    return {"articleId": article_id, "cid": art.contentCID, "text": text}


@app.get("/api/articles/{article_id}/explanation", tags=["files"], summary="Explanation JSON of the model decision, checked against the on-chain digest")
def explanation(article_id: int, chain: Chain = Depends(get_chain), store: LocalStore = Depends(get_store)):
    art = read_article(chain, article_id)
    if not art.scored or not art.explanationCID:
        raise HTTPException(404, "The article has not been scored yet")
    score = chain.oracle.functions.getScore(article_id).call()
    if bytes(Web3.keccak(text=art.explanationCID)) != bytes(score[5]):
        raise HTTPException(409, "Explanation CID does not match the on-chain digest")
    try:
        return json.loads(store.get(art.explanationCID))
    except (FileNotFoundError, ValueError):
        raise HTTPException(409, "Explanation file is missing or altered")


@app.get("/api/articles/{article_id}/integrity", response_model=IntegrityOut, tags=["verification"],
         summary="Re-derive every link of the chain: CID, text hash, score input, explanation, model hash")
def integrity(article_id: int, chain: Chain = Depends(get_chain), store: LocalStore = Depends(get_store)):
    art = read_article(chain, article_id)
    cid_digest = chain.registry.functions.getArticle(article_id).call()[4]
    steps: list[Step] = []
    add = lambda name, ok, detail: steps.append(Step(name=name, ok=ok, detail=detail))
    add("cid_digest", bool(art.contentCID) and bytes(Web3.keccak(text=art.contentCID)) == bytes(cid_digest), "keccak256(CID from the event) equals cidDigest in the registry")
    text = None
    try:
        text = store.get(art.contentCID).decode("utf-8")
        add("store_bytes", True, "stored bytes hash back to their CID")
    except FileNotFoundError:
        add("store_bytes", False, "text is missing from the off-chain store")
    except ValueError:
        add("store_bytes", False, "stored bytes do NOT hash to their CID: the file was altered")
    if text is None:
        add("text_hash", False, "cannot be checked without the text")
    else:
        ok = bytes(Web3.keccak(text=normalize(text))) == bytes.fromhex(art.contentHash[2:])
        add("text_hash", ok, "keccak256(normalize(text)) equals contentHash in the registry" if ok else "text does NOT match the registered hash: it was substituted")
    if not art.scored:
        for n in ("score_input", "explanation", "model_hash"):
            add(n, None, "article has no score yet")
    else:
        score = chain.oracle.functions.getScore(article_id).call()
        add("score_input", bytes(score[4]) == bytes.fromhex(art.contentHash[2:]), "the oracle scored exactly the registered hash")
        exp = None
        try:
            exp = json.loads(store.get(art.explanationCID))
            ok = bytes(Web3.keccak(text=art.explanationCID)) == bytes(score[5]) and exp.get("inputHash") == art.contentHash
            add("explanation", ok, "explanation CID matches the on-chain digest and refers to the same input hash")
        except (FileNotFoundError, ValueError, json.JSONDecodeError, TypeError):
            add("explanation", False, "explanation file is missing or altered")
        mv = chain.oracle.functions.getModelVersion(score[1]).call()
        ok = exp is not None and exp.get("modelSha256") == bytes(mv[0]).hex()
        add("model_hash", ok, f"model version {score[1]} on-chain hash equals the SHA-256 recorded with the decision" if ok else f"model version {score[1]} hash does not match the explanation")
    return IntegrityOut(articleId=article_id, ok=all(s.ok is not False for s in steps), steps=steps)


@app.get("/api/model/versions", response_model=list[ModelVersionOut], tags=["model"], summary="Model versions from the chain with their cards")
def model_versions(chain: Chain = Depends(get_chain), store: LocalStore = Depends(get_store)):
    local = local_model_sha()
    uris = {int(e["args"]["versionId"]): e["args"]["metadataURI"] for e in chain.oracle.events.ModelVersionRegistered().get_logs(from_block=start_block(chain))}
    out = []
    for v in range(1, chain.oracle.functions.modelVersionCount().call() + 1):
        h, digest, at, active = chain.oracle.functions.getModelVersion(v).call()
        uri, card, verified = uris.get(v), None, None
        if uri:
            verified = bytes(Web3.keccak(text=uri)) == bytes(digest)
            try:
                card = json.loads(store.get(uri.removeprefix("ipfs://")))
            except (FileNotFoundError, ValueError, json.JSONDecodeError):
                verified = False
        out.append(ModelVersionOut(versionId=v, modelHash=_hex(h), active=active, registeredAt=at, metadataURI=uri, cardVerified=verified, card=card, isLocalModel=bytes(h).hex() == local))
    return out


@app.get("/api/model/metrics", tags=["model"], summary="Reference data: metrics of all compared models, LIAR generalisation and the hyper-parameters")
def model_metrics():
    path = REPORTS / "metrics.json"
    if not path.exists():
        raise HTTPException(404, "reports/ml/metrics.json not found: train the models first")
    m = json.loads(path.read_text(encoding="utf-8"))
    return {"production": m["production_family"], "artifact": m["artifact"], "sizes": m["sizes"],
            "models": [{k: r[k] for k in ("family", "model", "precision", "recall", "f1", "roc_auc", "pr_auc", "cv_f1_mean", "cv_f1_std", "params")} for r in m["models"]],
            "liar": m.get("liar")}


@app.get("/api/analytics/summary", response_model=SummaryOut, tags=["analytics"], summary="Counts by status, score histogram, oracle state")
def summary(chain: Chain = Depends(get_chain)):
    total = len(chain.registry.events.ArticleRegistered().get_logs(from_block=start_block(chain)))
    by, hist = Counter(), [0] * 10
    for i in range(total):
        by[STATUSES[chain.registry.functions.getArticle(i).call()[3]]] += 1
        if chain.oracle.functions.hasScore(i).call():
            hist[min(chain.oracle.functions.getScore(i).call()[0] // 10, 9)] += 1
    return SummaryOut(articles=total, byStatus=dict(by), scoreHistogram=hist, modelVersions=chain.oracle.functions.modelVersionCount().call(), oracle=oracle_state())


@app.get("/api/model/drift", response_model=DriftOut, tags=["model"],
         summary="Data drift alert: PSI of the latest on-chain scores against the reference distribution (extra task)")
def drift(window: int = 100, chain: Chain = Depends(get_chain)):
    from ml.drift import REFERENCE, live_check
    if not REFERENCE.exists():
        raise HTTPException(404, "reports/ml/drift_reference.json not found: run python -m ml.drift")
    total = len(chain.registry.events.ArticleRegistered().get_logs(from_block=start_block(chain)))
    scores = [chain.oracle.functions.getScore(i).call()[0] / 100 for i in range(total) if chain.oracle.functions.hasScore(i).call()]
    return DriftOut(**live_check(scores[-max(1, min(window, 1000)):]))
