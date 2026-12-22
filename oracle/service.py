"""Oracle service (lab 1 design): listens to ArticleRegistered, scores the text with the registered model
version and calls CredibilityOracle.submitScore with ORACLE_ROLE.

    export ORACLE_PRIVATE_KEY=0x...  RPC_URL=http://127.0.0.1:8545
    python -m oracle.service --network localhost --once        # process the backlog and exit
    python -m oracle.service --network localhost --poll 5      # keep running

Guarantees
  * integrity: CID digest and keccak256(normalize(text)) are checked against the registry before the text reaches the model;
  * model audit: the service refuses to run unless the SHA-256 of the local model file equals an ACTIVE on-chain model hash;
  * idempotence: hasScore() is checked before every submit and the explanation CID is deterministic, so a restart never double-submits;
  * failures: transient errors (RPC, timeouts, nonce races) are retried with exponential back-off and a persistent attempt counter;
    permanent ones (tampered text, wrong CID, revert) are recorded as `failed` and never retried silently;
  * every decision is one JSON line in oracle/logs/oracle.jsonl.
"""
import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from eth_account import Account
from requests.exceptions import ConnectionError as HttpConnectionError, Timeout
from web3 import Web3
from web3.exceptions import ContractLogicError, TimeExhausted, Web3RPCError

from ml.common import normalize
from ml.predict import load as load_model
from ml.predict import predict

from .chain import Chain
from .storage import LocalStore

ROOT = Path(__file__).resolve().parent
MAX_ATTEMPTS = 5
BLOCK_CHUNK = 2000
TRANSIENT = (HttpConnectionError, Timeout, TimeExhausted, ConnectionError, TimeoutError)
TRANSIENT_RPC_HINTS = ("nonce too low", "replacement transaction underpriced", "already known", "timeout", "temporarily", "rate limit", "429", "503")


class Permanent(Exception):
    """The article cannot be scored: retrying would give the same result."""


class Fatal(Exception):
    """The service itself must stop (model not registered/deactivated, bad configuration)."""


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + "Z", "level": record.levelname, "event": record.getMessage()}
        payload.update(getattr(record, "ctx", {}))
        return json.dumps(payload, ensure_ascii=False, default=str)


def make_logger(path: Path) -> logging.Logger:
    logger = logging.getLogger(f"oracle.{path}")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    path.parent.mkdir(parents=True, exist_ok=True)
    for h in (logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(JsonFormatter())
        logger.addHandler(h)
    logger.propagate = False
    return logger


class State:
    """Checkpoint: last scanned block and the status of every article (atomic file replace)."""

    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"lastBlock": None, "articles": {}}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)

    def article(self, article_id):
        return self.data["articles"].setdefault(str(article_id), {"status": "pending", "attempts": 0})


class OracleService:
    def __init__(self, chain: Chain, account, store: LocalStore, state: State, logger, predictor=predict, confirmations=0, sleep=time.sleep):
        self.chain, self.account, self.store, self.state, self.log = chain, account, store, state, logger
        self.predictor, self.confirmations, self.sleep = predictor, confirmations, sleep
        self.version_id = None
        self.model_sha = None

    # ---------- model audit ----------
    def resolve_version(self) -> int:
        _, sha = load_model()
        self.model_sha = sha
        local = bytes.fromhex(sha)
        count = self.chain.oracle.functions.modelVersionCount().call()
        for v in range(count, 0, -1):
            model_hash, _, _, active = self.chain.oracle.functions.getModelVersion(v).call()
            if active and bytes(model_hash) == local:
                self.version_id = v
                self.log.info("model_version_resolved", extra={"ctx": {"versionId": v, "modelSha256": sha}})
                return v
        raise Fatal(f"model file sha256 {sha} is not an active on-chain model version ({count} versions registered); "
                    f"register it with `python -m oracle.register_model`")

    def check_role(self):
        role = self.chain.oracle.functions.ORACLE_ROLE().call()
        if not self.chain.oracle.functions.hasRole(role, self.account.address).call():
            raise Fatal(f"account {self.account.address} does not hold ORACLE_ROLE")

    # ---------- one article ----------
    def score_article(self, article_id: int, content_cid: str) -> dict:
        c = self.chain
        if c.oracle.functions.hasScore(article_id).call():
            return {"status": "scored", "note": "already_scored"}
        article = c.registry.functions.getArticle(article_id).call()
        content_hash, _, _, _, cid_digest = article
        if bytes(Web3.keccak(text=content_cid)) != bytes(cid_digest):
            raise Permanent("CID in the event does not match the on-chain digest")
        try:
            text = self.store.get(content_cid).decode("utf-8")
        except (FileNotFoundError, ValueError, UnicodeDecodeError, OSError) as e:
            raise Permanent(f"text unavailable or altered: {e}")
        input_hash = Web3.keccak(text=normalize(text))
        if bytes(input_hash) != bytes(content_hash):
            raise Permanent("text was substituted: hash mismatch with the registry")

        t = time.time()
        pred = self.predictor(text)
        infer_ms = (time.time() - t) * 1000
        explanation = {"articleId": article_id, "versionId": self.version_id, "modelSha256": self.model_sha, "inputHash": "0x" + input_hash.hex(),
                       "fakeProbability": pred["fakeProbability"], "probability": round(pred["probability"], 6), "unit": pred["unit"],
                       "features": pred["features"], "inputChars": pred["inputChars"], "truncated": pred["truncated"]}
        explanation.update({k: pred[k] for k in ("method", "baseValue") if k in pred})  # SHAP method and E[f(x)] in log-odds
        # no timestamps: the same input always yields the same CID, so a re-submit after a crash is harmless
        explanation_cid = self.store.put(json.dumps(explanation, indent=2, sort_keys=True, ensure_ascii=False))
        fn = c.oracle.functions.submitScore(article_id, pred["fakeProbability"], self.version_id, bytes(input_hash), explanation_cid)
        try:
            tx_hash, receipt = c.send(fn, self.account)
        except ContractLogicError as e:
            name = c.revert_name(e)
            if name == "ScoreAlreadySubmitted":
                return {"status": "scored", "note": "already_scored_race"}
            if name == "InactiveModelVersion":
                raise Fatal(f"model version {self.version_id} was deactivated on-chain")
            raise Permanent(f"revert: {name or e}")
        except Web3RPCError as e:
            if any(h in str(e).lower() for h in TRANSIENT_RPC_HINTS):
                raise
            name = c.revert_name(e)
            if name == "ScoreAlreadySubmitted":
                return {"status": "scored", "note": "already_scored_race"}
            raise Permanent(f"rpc error: {name or e}")
        if receipt["status"] != 1:
            raise Permanent(f"transaction {tx_hash.hex()} failed")
        return {"status": "scored", "fakeProbability": pred["fakeProbability"], "versionId": self.version_id, "tx": "0x" + tx_hash.hex().removeprefix("0x"),
                "gasUsed": receipt["gasUsed"], "explanationCID": explanation_cid, "inferMs": round(infer_ms, 1)}

    def handle(self, article_id: int, content_cid: str):
        rec = self.state.article(article_id)
        rec["contentCID"] = content_cid
        if rec["status"] in ("scored", "failed"):
            return
        t0 = time.time()
        try:
            result = self.score_article(article_id, content_cid)
            rec.update(result)
            self.log.info("article_scored", extra={"ctx": {"articleId": article_id, "latencyMs": round((time.time() - t0) * 1000), **result}})
        except Permanent as e:
            rec.update({"status": "failed", "error": str(e)})
            self.log.error("article_failed", extra={"ctx": {"articleId": article_id, "reason": str(e)}})
        except Fatal:
            raise
        except TRANSIENT + (Web3RPCError,) as e:
            rec["attempts"] += 1
            rec["error"] = str(e)[:200]
            if rec["attempts"] >= MAX_ATTEMPTS:
                rec["status"] = "failed"
                self.log.error("article_failed", extra={"ctx": {"articleId": article_id, "reason": f"gave up after {MAX_ATTEMPTS} attempts: {e}"}})
            else:
                delay = min(2 ** rec["attempts"], 30)
                self.log.warning("article_retry", extra={"ctx": {"articleId": article_id, "attempt": rec["attempts"], "backoffS": delay, "error": str(e)[:200]}})
                rec["status"] = "retry"
                self.sleep(delay)
        self.state.save()

    # ---------- scanning ----------
    def scan(self) -> int:
        c = self.chain
        latest = c.w3.eth.block_number - self.confirmations
        start = (self.state.data["lastBlock"] + 1) if self.state.data["lastBlock"] is not None else c.deployment.get("startBlock", 0)
        found = 0
        for frm in range(start, latest + 1, BLOCK_CHUNK):
            to = min(frm + BLOCK_CHUNK - 1, latest)
            for ev in c.registry.events.ArticleRegistered().get_logs(from_block=frm, to_block=to):
                found += 1
                self.handle(int(ev["args"]["articleId"]), ev["args"]["contentCID"])
        # articles whose earlier attempt hit a transient error are retried from the checkpoint, not from the chain
        for aid, rec in list(self.state.data["articles"].items()):
            if rec["status"] in ("retry", "pending") and rec.get("contentCID"):
                self.handle(int(aid), rec["contentCID"])
        pending = [a for a, r in self.state.data["articles"].items() if r["status"] in ("retry", "pending")]
        if not pending:  # never move the checkpoint past events that still need work
            self.state.data["lastBlock"] = max(latest, start - 1)
        self.state.save()
        return found

    def run(self, once=True, poll=5):
        self.check_role()
        self.resolve_version()
        while True:
            n = self.scan()
            self.log.info("scan_done", extra={"ctx": {"events": n, "lastBlock": self.state.data["lastBlock"]}})
            if once:
                return
            self.sleep(poll)


def build(args) -> OracleService:
    key = os.environ.get("ORACLE_PRIVATE_KEY")
    if not key:
        raise Fatal("ORACLE_PRIVATE_KEY is not set")
    chain = Chain(args.rpc_url, args.network)
    logger = make_logger(Path(args.log))
    return OracleService(chain, Account.from_key(key), LocalStore(), State(Path(args.state)), logger, confirmations=args.confirmations)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--network", default=os.environ.get("NETWORK", "localhost"))
    p.add_argument("--rpc-url", default=os.environ.get("RPC_URL", "http://127.0.0.1:8545"))
    p.add_argument("--state", default=str(ROOT / "state.json"))
    p.add_argument("--log", default=str(ROOT / "logs" / "oracle.jsonl"))
    p.add_argument("--confirmations", type=int, default=int(os.environ.get("CONFIRMATIONS", "0")))
    p.add_argument("--poll", type=int, default=5)
    p.add_argument("--once", action="store_true")
    p.add_argument("--retry-failed", action="store_true", help="reset articles marked failed and try them again")
    args = p.parse_args(argv)
    try:
        svc = build(args)
        if args.retry_failed:
            for rec in svc.state.data["articles"].values():
                if rec["status"] == "failed":
                    rec.update({"status": "pending", "attempts": 0})
        svc.run(once=args.once, poll=args.poll)
    except Fatal as e:
        print(json.dumps({"level": "FATAL", "event": str(e)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
