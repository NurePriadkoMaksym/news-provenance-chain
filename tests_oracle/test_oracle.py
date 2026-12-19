"""Integration tests of the Python oracle against a real local Hardhat chain.

    SOLC_LOCAL=1 npx hardhat compile && python -m pytest tests_oracle -q
The fixtures (testkit.py) start `npx hardhat node`, deploy the three contracts and register the model hash for each test.
"""
import json
import subprocess

import pytest
from requests.exceptions import ConnectionError as HttpConnectionError
from web3 import Web3

from ml.common import normalize
from ml.predict import predict
from oracle import service as svc_mod
from oracle.service import Fatal, OracleService, State, make_logger
from oracle.storage import cid_v1_raw
from testkit import FAKE_TEXT, REAL_TEXT, ROOT, register_article, score_events


def test_cid_matches_javascript_implementation():
    for data in (b"hello", "стаття".encode(), b"x" * 5000):
        js = subprocess.run(["node", "-e", "process.stdout.write(require('./offchain/cid').cidV1Raw(Buffer.from(process.argv[1],'latin1')))", data.decode("latin1")],
                            capture_output=True, text=True, cwd=ROOT).stdout
        assert cid_v1_raw(data) == js


def test_happy_path_scores_articles_with_model_version_and_explanation(system):
    s = system
    ids = [register_article(s, REAL_TEXT), register_article(s, FAKE_TEXT)]
    s.svc.run(once=True)
    for article_id, text in zip(ids, (REAL_TEXT, FAKE_TEXT)):
        score = s.chain.oracle.functions.getScore(article_id).call()
        expected = predict(text)
        assert score[0] == expected["fakeProbability"] and score[1] == s.svc.version_id == 1
        assert bytes(score[4]) == bytes(Web3.keccak(text=normalize(text)))
        rec = s.svc.state.data["articles"][str(article_id)]
        assert bytes(score[5]) == bytes(Web3.keccak(text=rec["explanationCID"]))
        explanation = json.loads(s.store.get(rec["explanationCID"]))
        assert explanation["modelSha256"] == expected["modelSha256"] and len(explanation["features"]) == 8
        assert s.chain.registry.functions.getArticle(article_id).call()[3] == 2  # status Scored
    assert predict(REAL_TEXT)["fakeProbability"] < 50 < predict(FAKE_TEXT)["fakeProbability"]


def test_second_run_and_lost_state_do_not_submit_twice(system):
    s = system
    register_article(s, REAL_TEXT)
    s.svc.run(once=True)
    assert len(score_events(s)) == 1
    s.svc.run(once=True)
    s.tmp.joinpath("state.json").unlink()  # the checkpoint is lost: the chain itself (hasScore) must prevent a duplicate
    fresh = OracleService(s.chain, s.acc["oracle"], s.store, State(s.tmp / "state.json"), make_logger(s.tmp / "o2.jsonl"), sleep=lambda _: None)
    fresh.run(once=True)
    assert len(score_events(s)) == 1
    assert fresh.state.data["articles"]["0"]["note"] == "already_scored"


def test_altered_store_content_is_rejected_and_nothing_is_submitted(system):
    s = system
    a = register_article(s, REAL_TEXT)
    cid = s.chain.registry.events.ArticleRegistered().get_logs(from_block=0)[0]["args"]["contentCID"]
    (s.store.dir / cid).write_bytes(b"completely different text")  # the bytes no longer hash to the CID
    s.svc.run(once=True)
    rec = s.svc.state.data["articles"][str(a)]
    assert rec["status"] == "failed" and "altered" in rec["error"]
    assert not s.chain.oracle.functions.hasScore(a).call() and not score_events(s)


def test_substituted_text_with_valid_cid_is_rejected(system):
    s = system
    a = register_article(s, REAL_TEXT, stored_text=FAKE_TEXT)  # CID is genuine, but the text is not the one that was hashed
    s.svc.run(once=True)
    rec = s.svc.state.data["articles"][str(a)]
    assert rec["status"] == "failed" and "hash mismatch" in rec["error"] and not score_events(s)


def test_failed_article_does_not_block_the_next_one(system):
    s = system
    register_article(s, REAL_TEXT, stored_text=FAKE_TEXT)
    ok = register_article(s, FAKE_TEXT)
    s.svc.run(once=True)
    assert s.svc.state.data["articles"]["0"]["status"] == "failed" and s.svc.state.data["articles"][str(ok)]["status"] == "scored"


def test_service_refuses_to_run_with_unregistered_model(system, monkeypatch):
    monkeypatch.setattr(svc_mod, "load_model", lambda: (None, "ab" * 32))
    with pytest.raises(Fatal, match="not an active on-chain model version"):
        system.svc.run(once=True)


def test_service_refuses_account_without_oracle_role(system):
    bad = OracleService(system.chain, system.acc["publisher"], system.store, State(system.tmp / "s2.json"), make_logger(system.tmp / "o3.jsonl"))
    with pytest.raises(Fatal, match="ORACLE_ROLE"):
        bad.run(once=True)


def test_deactivated_model_version_stops_the_service(system):
    s = system
    s.svc.resolve_version()
    s.chain.send(s.chain.oracle.functions.deactivateModelVersion(1), s.acc["admin"])
    with pytest.raises(Fatal, match="not an active"):
        s.svc.run(once=True)


def test_transient_rpc_error_is_retried_with_backoff(system):
    s = system
    a = register_article(s, REAL_TEXT)
    real_send, calls = s.chain.send, {"n": 0}

    def flaky(fn, account, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise HttpConnectionError("connection reset")
        return real_send(fn, account, **kw)

    s.chain.send = flaky
    s.svc.run(once=True)
    rec = s.svc.state.data["articles"][str(a)]
    assert rec["status"] == "scored" and rec["attempts"] == 1 and s.sleeps == [2]
    assert len(score_events(s)) == 1


def test_gives_up_after_max_attempts_and_records_the_reason(system):
    s = system
    a = register_article(s, REAL_TEXT)
    s.chain.send = lambda *args, **kw: (_ for _ in ()).throw(HttpConnectionError("node down"))
    s.svc.check_role(); s.svc.resolve_version()
    for _ in range(4):
        s.svc.scan()
    rec = s.svc.state.data["articles"][str(a)]
    assert rec["status"] == "failed" and rec["attempts"] == svc_mod.MAX_ATTEMPTS
    assert max(s.sleeps) <= 30 and not score_events(s)


def test_checkpoint_moves_forward_and_new_articles_are_picked_up(system):
    s = system
    register_article(s, REAL_TEXT)
    reg_block = s.chain.registry.events.ArticleRegistered().get_logs(from_block=0)[0]["blockNumber"]
    s.svc.run(once=True)
    # the oracle's own submitScore block may be mined after the scan took `latest`, so the checkpoint can trail by it
    assert reg_block <= s.svc.state.data["lastBlock"] <= s.chain.w3.eth.block_number
    assert s.svc.scan() == 0  # nothing new
    register_article(s, FAKE_TEXT)
    assert s.svc.scan() == 1
    assert len(score_events(s)) == 2


def test_log_is_json_lines_with_latency_and_gas(system):
    s = system
    register_article(s, REAL_TEXT)
    s.svc.run(once=True)
    lines = [json.loads(l) for l in (s.tmp / "oracle.jsonl").read_text().splitlines()]
    scored = next(l for l in lines if l["event"] == "article_scored")
    assert {"ts", "level", "articleId", "latencyMs", "gasUsed", "tx", "explanationCID", "versionId"} <= set(scored)
