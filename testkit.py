"""Shared test kit: Hardhat node, fresh deployment per test, helpers to register articles. Used by tests_oracle and tests_backend."""
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
import pytest
from eth_account import Account
from web3 import Web3

from ml.common import DATA_PROCESSED, normalize
from oracle.chain import Chain
from oracle.register_model import main as register_model
from oracle.service import OracleService, State, make_logger
from oracle.storage import LocalStore

ROOT = Path(__file__).resolve().parent
KEYS = {  # public Hardhat development accounts #0, #1, #2
    "admin": "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    "oracle": "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d",
    "publisher": "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a"}
RPC = "http://127.0.0.1:8545"
ENV = {**os.environ, "SOLC_LOCAL": "1"}
# On Windows npx is npx.cmd: CreateProcess cannot start it by the bare name "npx" (WinError 2), so resolve the full path.
NPX = shutil.which("npx") or "npx"


def _port_open():
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", 8545)) == 0


@pytest.fixture(scope="session")
def node():
    proc = None
    if not _port_open():
        subprocess.run([NPX, "hardhat", "compile"], cwd=ROOT, env=ENV, check=True, capture_output=True)  # the first compile can exceed the node start-up wait
        proc = subprocess.Popen([NPX, "hardhat", "node"], cwd=ROOT, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            if _port_open():
                break
            time.sleep(0.5)
        else:
            pytest.fail("hardhat node did not start")
    yield
    if proc:
        if sys.platform == "win32":  # npx.cmd starts node as a child: kill the whole tree or the node keeps port 8545
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            proc.terminate()


@pytest.fixture
def system(node, tmp_path, monkeypatch):
    monkeypatch.setenv("OFFCHAIN_DIR", str(tmp_path / "store"))
    subprocess.run([NPX, "hardhat", "run", "scripts/deploy.js", "--network", "localhost"], cwd=ROOT, env=ENV, check=True, capture_output=True)
    chain = Chain(RPC, "localhost")
    monkeypatch.setenv("ADMIN_PRIVATE_KEY", KEYS["admin"])
    assert register_model(["--network", "localhost"]) == 0
    store = LocalStore(tmp_path / "store")
    acc = {k: Account.from_key(v) for k, v in KEYS.items()}
    chain.send(chain.registry.functions.registerPublisher("Test Daily", "ipfs://profile"), acc["publisher"])
    sleeps = []
    svc = OracleService(chain, acc["oracle"], store, State(tmp_path / "state.json"), make_logger(tmp_path / "oracle.jsonl"), sleep=sleeps.append)
    return type("Sys", (), {"chain": chain, "store": store, "acc": acc, "svc": svc, "sleeps": sleeps, "tmp": tmp_path})


TEST = pd.read_csv(DATA_PROCESSED / "test.csv.gz")
REAL_TEXT = TEST[TEST.label == "REAL"].text.iloc[0]
FAKE_TEXT = TEST[TEST.label == "FAKE"].text.iloc[0]


def register_article(s, text, stored_text=None):
    """Publisher registers hash(text); the bytes uploaded to the store are `stored_text` (differs when simulating substitution)."""
    cid = s.store.put(stored_text if stored_text is not None else text)
    fn = s.chain.registry.functions.registerArticle(bytes(Web3.keccak(text=normalize(text))), cid, "https://example.org/a")
    _, rc = s.chain.send(fn, s.acc["publisher"])
    return int(s.chain.registry.events.ArticleRegistered().process_receipt(rc)[0]["args"]["articleId"])


def score_events(s):
    return s.chain.oracle.events.ScoreSubmitted().get_logs(from_block=0)
