"""Off-chain store compatible with offchain/store.js: content-addressed folder, CIDv1 (raw, sha2-256)."""
import base64
import hashlib
import os
import urllib.request
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "offchain-data"


def cid_v1_raw(content: bytes) -> str:
    """Same bytes as offchain/cid.js: 0x01 0x55 0x12 0x20 + sha256, base32 lower-case, multibase prefix 'b'."""
    digest = hashlib.sha256(content).digest()
    return "b" + base64.b32encode(bytes([0x01, 0x55, 0x12, 0x20]) + digest).decode().lower().rstrip("=")


class LocalStore:
    def __init__(self, directory=None, gateway=None):
        # resolved at call time so OFFCHAIN_DIR / IPFS_GATEWAY set after import are honoured (same variable as offchain/store.js)
        directory = directory or os.environ.get("OFFCHAIN_DIR") or DEFAULT_DIR
        gateway = gateway or os.environ.get("IPFS_GATEWAY")
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.gateway = gateway.rstrip("/") if gateway else None

    def put(self, content) -> str:
        data = content if isinstance(content, bytes) else str(content).encode("utf-8")
        cid = cid_v1_raw(data)
        (self.dir / cid).write_bytes(data)
        return cid

    def get(self, cid: str) -> bytes:
        path = self.dir / Path(cid).name
        if path.exists():
            data = path.read_bytes()
        elif self.gateway:  # optional read-through to a public IPFS gateway
            with urllib.request.urlopen(f"{self.gateway}/ipfs/{cid}", timeout=30) as r:
                data = r.read()
        else:
            raise FileNotFoundError(f"CID {cid} not found in {self.dir}")
        # content addressing: bytes must hash back to the CID, otherwise the store was tampered with
        if cid_v1_raw(data) != cid:
            raise ValueError(f"content of {cid} does not match its CID")
        return data
