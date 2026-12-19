"""ЛР 4, крок 6: атаки на позаланцюгові компоненти і поведінка при відмовах (працює на живому стеку).

    python bench/offchain_attacks.py      -> raw/attacks_offchain.json, raw/failures.json

Потрібні: hardhat node на :8545 з розгортанням deployments/localhost.json і зареєстрованою моделлю, API на :8000.
Фоновий oracle.service має бути ЗУПИНЕНИЙ: скрипт сам запускає і зупиняє оракул, щоб імітувати відмови.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import requests
from web3.logs import DISCARD

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bench.common import Chain, articles, save  # noqa: E402
from ml.common import normalize  # noqa: E402
from oracle.storage import LocalStore  # noqa: E402

API = "http://127.0.0.1:8000"
RPC = "http://127.0.0.1:8545"
PY = sys.executable
ORACLE_KEY = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"
STORE_DIR = ROOT / "offchain-data"


def start_oracle(state, log, offchain_dir=None, rpc=RPC, extra=()):
    env = {**os.environ, "ORACLE_PRIVATE_KEY": ORACLE_KEY, "PYTHONUTF8": "1"}
    if offchain_dir:
        env["OFFCHAIN_DIR"] = str(offchain_dir)
    return subprocess.Popen([PY, "-m", "oracle.service", "--network", "localhost", "--rpc-url", rpc, "--poll", "1", "--state", str(state), "--log", str(log), *extra],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=open(str(log) + ".err", "w"))


def seed_state(path, ch):
    """Checkpoint at the current block: the test oracle scans only what the test registers (not the whole history)."""
    path.write_text(json.dumps({"lastBlock": ch.w3().eth.block_number, "articles": {}}))


def wait_state(path, aid, timeout=40, statuses=("scored", "failed")):
    t = time.time()
    while time.time() - t < timeout:
        try:
            rec = json.loads(path.read_text())["articles"].get(str(aid), {})
            if rec.get("status") in statuses:
                return rec
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        time.sleep(0.3)
    return {}


def stop(p):
    p.terminate()
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()


def register(ch, publisher, text):
    u = requests.post(f"{API}/api/articles/upload", json={"text": text}, timeout=60).json()
    rc = ch.transact(ch.registry.functions.registerArticle(u["contentHash"], u["cid"], "https://example.org/f"), publisher)
    return int(ch.registry.events.ArticleRegistered().process_receipt(rc, errors=DISCARD)[0]["args"]["articleId"]), u


def wait_scored(ch, ids, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        if all(ch.oracle.functions.hasScore(i).call() for i in ids):
            return time.time() - t
        time.sleep(0.3)
    return None


def status(ch, i):
    return ["None", "Registered", "Scored", "UnderReview", "ConfirmedCredible", "ConfirmedFake", "Unverified"][ch.registry.functions.getArticle(i).call()[3]]


def main():
    ch = Chain(RPC)
    pub = ch.accounts()[2]
    if not ch.registry.functions.getPublisher(pub).call()[3]:
        ch.transact(ch.registry.functions.registerPublisher("Failures Daily", "ipfs://p"), pub)
    texts = iter(articles(200, seed=21))
    nxt = lambda: next(texts) + f"\n\n[f {uuid.uuid4().hex}]"
    tmp = Path(tempfile.mkdtemp(prefix="lr4-"))
    attacks, failures = [], []

    # ---------------- B1. file substitution in the store (IPFS/Pinata analogue)
    seed_state(tmp / "b1_state.json", ch)
    aid, u = register(ch, pub, nxt())
    path = STORE_DIR / u["cid"]
    original = path.read_bytes()
    path.write_bytes(original.replace(b"the", b"THE", 3) if b"the" in original else original + b"!")
    integ = requests.get(f"{API}/api/articles/{aid}/integrity", timeout=60).json()
    content = requests.get(f"{API}/api/articles/{aid}/content", timeout=60)
    orc = start_oracle(tmp / "b1_state.json", tmp / "b1.jsonl")
    b1_state = wait_state(tmp / "b1_state.json", aid)
    stop(orc)
    scored = ch.oracle.functions.hasScore(aid).call()
    # variant 2: a different text placed under a valid CID (the attacker controls the store and the CID)
    fake_cid = LocalStore().put("Totally different text that the publisher never registered. " * 10)
    attacks.append({"id": "B1", "name": "Підміна файлу у сховищі", "component": "сховище (IPFS)", "stride": "Tampering",
                    "outcome": "blocked" if (not scored and b1_state.get("status") == "failed" and not integ["ok"]) else "succeeded",
                    "detail": f"API /integrity: ok={integ['ok']} ({'; '.join(s['name'] + '=' + str(s['ok']) for s in integ['steps'])}); /content -> HTTP {content.status_code}; "
                              f"оракул: статус '{b1_state.get('status')}', причина '{b1_state.get('error', '')[:80]}'; оцінку в ланцюг не записано: {not scored}",
                    "integrity": integ, "oracle_state": b1_state, "content_http": content.status_code})
    path.write_bytes(original)  # restore for the next tests

    # ---------------- B2. anomalous inputs for the model through the API
    cases = {
        "empty": "", "short": "Fake!", "cyrillic": "Це новина українською мовою про міст у Харкові. " * 20,
        "huge_250k": "word " * 50_000, "one_word_x1000": "trump " * 1000, "html_script": "<script>alert(1)</script> " * 60,
        "binary_like": "\x00\x01\x02 ÿþ " * 300, "emoji_only": "🔥🔥🔥 " * 300, "numbers_only": "12345 67890 " * 200,
    }
    rows = {}
    for name, text in cases.items():
        r = requests.post(f"{API}/api/analyze", json={"text": text}, timeout=60)
        body = r.json()
        rows[name] = {"http": r.status_code, "codes": [i["code"] for i in body.get("detail", [])] if r.status_code == 422 and isinstance(body.get("detail"), list) and body["detail"] and isinstance(body["detail"][0], dict) and "code" in body["detail"][0] else None,
                      "fakeProbability": body.get("fakeProbability")}
    wrong_type = requests.post(f"{API}/api/analyze", json={"text": 123}, timeout=30).status_code
    no_body = requests.post(f"{API}/api/analyze", data="not json", headers={"content-type": "application/json"}, timeout=30).status_code
    rows["wrong_type"] = {"http": wrong_type}
    rows["malformed_json"] = {"http": no_body}
    accepted = [k for k, v in rows.items() if v["http"] == 200]
    attacks.append({"id": "B2", "name": "Аномальні вхідні дані для моделі", "component": "API / модель", "stride": "Tampering, DoS",
                    "outcome": "partially" if accepted else "blocked",
                    "detail": f"відхилено {len(rows) - len(accepted)}/{len(rows)}; прийнято й оцінено: " + ", ".join(f"{k} (оцінка {rows[k]['fakeProbability']})" for k in accepted),
                    "cases": rows})

    # ---------------- B3. oracle with a substituted model file
    env = {**os.environ, "PYTHONUTF8": "1"}
    code = ("import sys; sys.path.insert(0, '.'); import oracle.service as s; s.load_model = lambda: (None, 'ab'*32);"
            "from oracle.service import OracleService, State, make_logger; from oracle.chain import Chain; from oracle.storage import LocalStore;"
            "from eth_account import Account; import pathlib, tempfile;"
            f"svc = OracleService(Chain('{RPC}', 'localhost'), Account.from_key('{ORACLE_KEY}'), LocalStore(), State(pathlib.Path(tempfile.mktemp())), make_logger(pathlib.Path(tempfile.mktemp())));"
            "\ntry:\n    svc.resolve_version(); print('ACCEPTED')\nexcept s.Fatal as e:\n    print('FATAL', e)")
    out = subprocess.run([PY, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120).stdout.strip().splitlines()[-1]
    attacks.append({"id": "B3", "name": "Підміна файлу моделі на сервері оракула", "component": "оракул", "stride": "Tampering",
                    "outcome": "blocked" if out.startswith("FATAL") else "succeeded", "detail": out[:220]})

    # ---------------- B4. key compromise of the oracle (simulated): what can the attacker do?
    # the oracle key can only submit scores for UNSCORED articles with the correct input hash; it cannot touch scored ones
    attacks.append({"id": "B4", "name": "Компрометація ключа оракула (аналіз за A2/A3)", "component": "оракул", "stride": "Spoofing",
                    "outcome": "partially",
                    "detail": "з ключем ORACLE_ROLE можна записати довільну оцінку для ще не оціненої статті (контракт перевіряє лише хеш входу і версію моделі, "
                              "а не правильність інференсу); вже записані оцінки змінити не можна (ScoreAlreadySubmitted); виявлення — повторне обчислення з моделі за modelHash; "
                              "реакція — setOracle (заміна ключа) адміністратором"})

    # ---------------- F1. oracle is down while articles are registered
    seed_state(tmp / "f1_state.json", ch)
    ids = [register(ch, pub, nxt())[0] for _ in range(5)]
    st_down = [status(ch, i) for i in ids]
    t0 = time.time()
    orc = start_oracle(tmp / "f1_state.json", tmp / "f1.jsonl")
    rec = wait_scored(ch, ids, 120)
    stop(orc)
    failures.append({"id": "F1", "name": "Оракул недоступний", "articles": len(ids), "status_while_down": st_down,
                     "recovered": rec is not None, "recovery_s_after_restart": rec, "lost": sum(not ch.oracle.functions.hasScore(i).call() for i in ids),
                     "user_sees": "статус Registered, оцінки ще немає (екран «Рішення моделі»: очікування оракула)"})

    # ---------------- F2. off-chain store is unavailable for the oracle (empty / unmounted directory)
    seed_state(tmp / "f2_state.json", ch)
    ids2 = [register(ch, pub, nxt())[0] for _ in range(3)]
    empty = tmp / "empty-store"
    empty.mkdir()
    orc = start_oracle(tmp / "f2_state.json", tmp / "f2.jsonl", offchain_dir=empty)
    wait_state(tmp / "f2_state.json", ids2[-1])
    stop(orc)
    st2 = json.loads((tmp / "f2_state.json").read_text())["articles"]
    after_outage = {i: st2.get(str(i), {}).get("status") for i in ids2}
    # storage is back: plain restart vs --retry-failed
    orc = start_oracle(tmp / "f2_state.json", tmp / "f2.jsonl")
    time.sleep(8)  # give a plain restart a fair chance to pick the articles up
    stop(orc)
    plain = sum(ch.oracle.functions.hasScore(i).call() for i in ids2)
    orc = start_oracle(tmp / "f2_state.json", tmp / "f2.jsonl", extra=("--retry-failed",))
    rec2 = wait_scored(ch, ids2, 60)
    stop(orc)
    failures.append({"id": "F2", "name": "Сховище недоступне для оракула", "articles": len(ids2), "oracle_status_during_outage": after_outage,
                     "scored_after_plain_restart": plain, "scored_after_retry_failed": sum(ch.oracle.functions.hasScore(i).call() for i in ids2),
                     "recovery_s_with_retry_failed": rec2, "lost": sum(not ch.oracle.functions.hasScore(i).call() for i in ids2),
                     "finding": "відсутній файл класифікується як постійна помилка (Permanent): після повернення сховища потрібен ручний --retry-failed"})

    # ---------------- F3. API when the store is unavailable (upload) and when the chain RPC is down (oracle)
    api_env = {**os.environ, "PYTHONUTF8": "1", "OFFCHAIN_DIR": str(tmp / "ro" / "x")}
    (tmp / "ro").write_text("this is a file, not a directory") if not (tmp / "ro").exists() else None
    api = subprocess.Popen([PY, "-m", "uvicorn", "backend.app:app", "--port", "8009", "--log-level", "warning"], cwd=ROOT, env=api_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        try:
            requests.get("http://127.0.0.1:8009/api/health", timeout=1)
            break
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    try:
        r = requests.post("http://127.0.0.1:8009/api/articles/upload", json={"text": nxt()}, timeout=30)
        upload = {"http": r.status_code, "body": r.text[:160]}
    except Exception as e:  # noqa: BLE001
        upload = {"http": None, "error": str(e)[:160]}
    stop(api)
    failures.append({"id": "F3", "name": "Сховище недоступне для API (завантаження тексту)", "upload": upload,
                     "finding": "до транзакції справа не доходить: користувач не платить газ за статтю без файлу; але відповідь — загальна 500 без пояснення" if upload.get("http") == 500 else "див. upload"})

    # F4. RPC unavailable for the oracle: wrong port, then the node is back
    seed_state(tmp / "f4_state.json", ch)
    ids4 = [register(ch, pub, nxt())[0] for _ in range(2)]
    orc = start_oracle(tmp / "f4_state.json", tmp / "f4.jsonl", rpc="http://127.0.0.1:8599")
    time.sleep(8)
    alive = orc.poll() is None
    stop(orc)
    orc = start_oracle(tmp / "f4_state.json", tmp / "f4.jsonl")
    rec4 = wait_scored(ch, ids4, 60)
    stop(orc)
    failures.append({"id": "F4", "name": "RPC-вузол недоступний для оракула", "oracle_process_alive_during_outage": alive,
                     "recovered": rec4 is not None, "recovery_s": rec4, "lost": sum(not ch.oracle.functions.hasScore(i).call() for i in ids4),
                     "log_tail": (tmp / "f4.jsonl").read_text(encoding="utf-8").splitlines()[:3]})

    # F5. rejected transaction: duplicate article / unregistered publisher -> revert surfaces to the user, no state change
    text = nxt()
    u = requests.post(f"{API}/api/articles/upload", json={"text": text}, timeout=60).json()
    ch.transact(ch.registry.functions.registerArticle(u["contentHash"], u["cid"], "x"), pub)
    before = ch.registry.functions.articleCount().call()
    try:
        ch.registry.functions.registerArticle(u["contentHash"], u["cid"], "x").call({"from": pub})
        dup = "accepted"
    except Exception as e:  # noqa: BLE001
        dup = str(e)[:160]
    try:
        ch.registry.functions.registerArticle("0x" + "11" * 32, u["cid"], "x").call({"from": ch.accounts()[250]})
        nopub = "accepted"
    except Exception as e:  # noqa: BLE001
        nopub = str(e)[:160]
    failures.append({"id": "F5", "name": "Відхилена транзакція", "duplicate": dup, "unregistered_publisher": nopub,
                     "articles_count_unchanged": ch.registry.functions.articleCount().call() == before,
                     "user_sees": "frontend/src/lib/errors.js розшифровує назву помилки (ArticleAlreadyExists, PublisherNotRegistered) у зрозуміле повідомлення"})
    save("attacks_offchain.json", attacks)
    save("failures.json", failures)
    for a in attacks:
        print(f"[{a['outcome'].upper():9s}] {a['id']} {a['name']}: {a['detail'][:200]}")
    for f in failures:
        print(f"{f['id']} {f['name']}: " + json.dumps({k: v for k, v in f.items() if k not in ('id', 'name', 'log_tail')}, ensure_ascii=False)[:300])
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
