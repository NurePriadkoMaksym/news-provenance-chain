"""Contracts, ABI and revert-error decoding shared by the oracle service and the model registration CLI."""
import json
import re
from pathlib import Path

from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent


def load_abi(name: str) -> list:
    path = ROOT / "artifacts" / "contracts" / f"{name}.sol" / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: run `SOLC_LOCAL=1 npx hardhat compile` first")
    return json.loads(path.read_text(encoding="utf-8"))["abi"]


def load_deployment(network: str) -> dict:
    path = ROOT / "deployments" / f"{network}.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: run scripts/deploy.js for network {network}")
    return json.loads(path.read_text(encoding="utf-8"))


class Chain:
    def __init__(self, rpc_url: str, network: str):
        self.w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 30}))
        self.deployment = load_deployment(network)
        addr = lambda n: Web3.to_checksum_address(self.deployment["contracts"][n]["address"])
        self.registry = self.w3.eth.contract(address=addr("ProvenanceRegistry"), abi=load_abi("ProvenanceRegistry"))
        self.oracle = self.w3.eth.contract(address=addr("CredibilityOracle"), abi=load_abi("CredibilityOracle"))
        self.market = self.w3.eth.contract(address=addr("VerificationMarket"), abi=load_abi("VerificationMarket"))
        self.selectors = {}
        for c in (self.registry, self.oracle):
            for e in c.abi:
                if e.get("type") == "error":
                    sig = f"{e['name']}({','.join(i['type'] for i in e['inputs'])})"
                    self.selectors["0x" + Web3.keccak(text=sig)[:4].hex()] = e["name"]

    def revert_name(self, exc) -> str | None:
        """Name of the custom error that made a call revert (ScoreAlreadySubmitted, InputHashMismatch, ...)."""
        data = getattr(exc, "data", None)
        if isinstance(data, str) and re.fullmatch(r"0x[0-9a-fA-F]{8,}", data):
            return self.selectors.get(data[:10].lower())
        m = re.search(r"custom error '(\w+)", str(exc)) or re.search(r"reverted with custom error '(\w+)", str(exc))
        return m.group(1) if m else None

    def send(self, fn, account, gas_margin=1.25, timeout=120):
        """Estimate, sign and send one transaction; returns (tx_hash, receipt)."""
        addr = account.address
        gas = fn.estimate_gas({"from": addr})
        tx = fn.build_transaction({"from": addr, "nonce": self.w3.eth.get_transaction_count(addr, "pending"), "gas": int(gas * gas_margin)})
        signed = account.sign_transaction(tx)
        tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        return tx_hash, self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=timeout)
