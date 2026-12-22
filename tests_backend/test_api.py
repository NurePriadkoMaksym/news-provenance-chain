import pytest
from fastapi.testclient import TestClient
from web3 import Web3

import backend.app as api
from ml.common import normalize
from ml.predict import predict
from testkit import FAKE_TEXT, REAL_TEXT, register_article


@pytest.fixture
def client(system, monkeypatch):
    api.app.dependency_overrides[api.get_chain] = lambda: system.chain
    monkeypatch.setattr(api, "ORACLE_STATE", system.tmp / "state.json")
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def scored_article(system, text=REAL_TEXT):
    a = register_article(system, text)
    system.svc.run(once=True)
    return a


def test_health_reports_chain_and_registered_model(client):
    r = client.get("/api/health").json()
    assert r["ok"] and r["chainId"] == 31337 and r["localModelRegistered"] is True and len(r["localModelSha256"]) == 64


def test_upload_returns_cid_and_hash_that_match_the_contract_inputs(client, system):
    r = client.post("/api/articles/upload", json={"text": REAL_TEXT})
    assert r.status_code == 200
    body = r.json()
    assert body["contentHash"] == "0x" + bytes(Web3.keccak(text=normalize(REAL_TEXT))).hex()
    assert system.store.get(body["cid"]).decode() == REAL_TEXT
    assert client.post("/api/articles/upload", json={"text": REAL_TEXT}).json()["alreadyStored"] is True


@pytest.mark.parametrize("text,code", [("Too short.", "too_short"), ("Привіт, світе! " * 60, "not_english"), ("   \n  ", "too_short"), ("1234 " * 100, "no_letters")])
def test_upload_rejects_input_the_model_cannot_score(client, text, code):
    r = client.post("/api/articles/upload", json={"text": text})
    assert r.status_code == 422
    assert code in [i["code"] for i in r.json()["detail"]["issues"]]


def test_upload_rejects_oversized_payload(client):
    assert client.post("/api/articles/upload", json={"text": "word " * 90_000}).status_code == 413


def test_analyze_matches_model_and_validates(client):
    r = client.post("/api/analyze", json={"text": FAKE_TEXT}).json()
    assert r["fakeProbability"] == predict(FAKE_TEXT)["fakeProbability"] and len(r["features"]) == 8
    assert client.post("/api/analyze", json={"text": "short"}).status_code == 422
    assert client.post("/api/analyze", json={}).status_code == 422


def test_article_list_and_detail_show_score_version_and_transactions(client, system):
    a = scored_article(system)
    detail = client.get(f"/api/articles/{a}").json()
    assert detail["status"] == "Scored" and detail["scored"] and detail["versionId"] == 1
    assert detail["fakeProbability"] == predict(REAL_TEXT)["fakeProbability"]
    assert detail["registerTx"].startswith("0x") and detail["scoreTx"].startswith("0x") and detail["contentCID"]
    assert [x["id"] for x in client.get("/api/articles").json()] == [a]


def test_unknown_article_is_404_for_every_article_endpoint(client):
    for path in ("", "/content", "/explanation", "/integrity"):
        assert client.get(f"/api/articles/99{path}").status_code == 404
    assert client.get("/api/articles/-1").status_code == 404


def test_content_endpoint_returns_the_registered_text(client, system):
    a = register_article(system, REAL_TEXT)
    assert client.get(f"/api/articles/{a}/content").json()["text"] == REAL_TEXT


def test_explanation_available_only_after_scoring_and_checked_against_digest(client, system):
    a = register_article(system, REAL_TEXT)
    assert client.get(f"/api/articles/{a}/explanation").status_code == 404
    system.svc.run(once=True)
    exp = client.get(f"/api/articles/{a}/explanation").json()
    assert exp["articleId"] == a and exp["inputHash"] == client.get(f"/api/articles/{a}").json()["contentHash"] and exp["features"]


def test_integrity_passes_for_a_clean_scored_article(client, system):
    a = scored_article(system)
    r = client.get(f"/api/articles/{a}/integrity").json()
    assert r["ok"] and [s["name"] for s in r["steps"]] == ["cid_digest", "store_bytes", "text_hash", "score_input", "explanation", "model_hash"]
    assert all(s["ok"] is True for s in r["steps"])


def test_integrity_before_scoring_marks_score_steps_as_not_applicable(client, system):
    a = register_article(system, REAL_TEXT)
    r = client.get(f"/api/articles/{a}/integrity").json()
    assert r["ok"] and {s["name"]: s["ok"] for s in r["steps"]}["explanation"] is None


def test_integrity_detects_altered_file_and_substituted_text(client, system):
    a = scored_article(system)
    path = system.store.dir / client.get(f"/api/articles/{a}").json()["contentCID"]
    path.write_bytes(b"tampered")
    r = client.get(f"/api/articles/{a}/integrity").json()
    assert not r["ok"] and {s["name"]: s["ok"] for s in r["steps"]}["store_bytes"] is False
    assert client.get(f"/api/articles/{a}/content").status_code == 409
    b = register_article(system, FAKE_TEXT, stored_text=REAL_TEXT)  # genuine CID, different text than the hash
    steps = {s["name"]: s["ok"] for s in client.get(f"/api/articles/{b}/integrity").json()["steps"]}
    assert steps["store_bytes"] is True and steps["text_hash"] is False


def test_model_versions_come_from_the_chain_with_verified_card(client):
    v = client.get("/api/model/versions").json()
    assert len(v) == 1 and v[0]["active"] and v[0]["isLocalModel"] and v[0]["cardVerified"] is True
    assert v[0]["card"]["artifact"]["sha256"] == v[0]["modelHash"][2:]


def test_model_metrics_reference_data_includes_liar(client):
    m = client.get("/api/model/metrics").json()
    assert m["production"] == "logreg" and {r["family"] for r in m["models"]} == {"baseline", "logreg", "random_forest", "mlp"} and m["liar"]["n"] > 10000


def test_summary_counts_and_oracle_state(client, system):
    scored_article(system, REAL_TEXT)
    register_article(system, FAKE_TEXT, stored_text=REAL_TEXT)
    system.svc.run(once=True)  # second article fails the hash check
    s = client.get("/api/analytics/summary").json()
    assert s["articles"] == 2 and s["byStatus"] == {"Scored": 1, "Registered": 1} and sum(s["scoreHistogram"]) == 1
    assert s["oracle"]["counts"] == {"scored": 1, "failed": 1} and "1" in s["oracle"]["failed"]


def test_openapi_document_describes_every_endpoint(client):
    spec = client.get("/openapi.json").json()
    assert {"/api/health", "/api/articles", "/api/articles/{article_id}", "/api/articles/upload", "/api/articles/{article_id}/integrity",
            "/api/model/versions", "/api/model/metrics", "/api/model/drift", "/api/analytics/summary", "/api/analyze"} <= set(spec["paths"])
    assert all(op.get("summary") for p in spec["paths"].values() for op in p.values())
    assert client.get("/docs").status_code == 200


def test_config_gives_the_interface_the_deployed_addresses(client, system):
    c = client.get("/api/config").json()
    assert c["chainId"] == 31337 and set(c["addresses"]) == {"ProvenanceRegistry", "CredibilityOracle", "VerificationMarket"}
    assert c["addresses"]["CredibilityOracle"] == system.chain.oracle.address


def test_drift_needs_enough_scores_then_compares_with_reference(client, system):
    scored_article(system)
    r = client.get("/api/model/drift").json()
    assert r["status"] == "insufficient" and r["alert"] is False and r["psi"] is None and r["n"] == 1


def test_drift_alert_fires_on_shifted_scores_and_not_on_reference_like_ones():
    import json
    from ml.drift import REFERENCE, live_check
    ref = json.loads(REFERENCE.read_text(encoding="utf-8"))["scores"]
    calm = live_check(ref[::3])  # a sample of the reference itself: no drift
    shifted = live_check([0.97] * 25 + [0.9] * 10)  # the model suddenly calls almost everything fake
    assert calm["status"] == "ok" and calm["psi"] < 0.25
    assert shifted["status"] == "alert" and shifted["alert"] and shifted["psi"] > 0.25


def test_analyze_returns_shap_explanation(client):
    r = client.post("/api/analyze", json={"text": FAKE_TEXT}).json()
    assert r["unit"] == "SHAP, log-odds" and r["method"].startswith("SHAP") and isinstance(r["baseValue"], float)
    assert all("inText" in f for f in r["features"])
