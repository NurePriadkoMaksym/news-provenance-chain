"""Shared helpers: paths, seed, text normalization identical to offchain/hash.js, hashing."""
import hashlib
import re
import unicodedata
from pathlib import Path

SEED = 42
ROOT = Path(__file__).resolve().parent
DATA_RAW = ROOT / "data" / "raw" / "fake_or_real_news.csv.zip"
DATA_PROCESSED = ROOT / "data" / "processed"
MODELS = ROOT / "models"
REPORTS = ROOT.parent / "reports" / "ml"
POSITIVE = "FAKE"  # positive class: the cost of a missed fake is the highest
MAX_CHARS = 20000  # the model reads at most this many characters; the hash covers the full text


# Exactly the characters String.prototype.trim() removes in JavaScript (differs from Python's str.strip(),
# e.g. U+FEFF is trimmed by JS only, U+0085 / U+001C-1F by Python only).
JS_WHITESPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def js_trim(s: str) -> str:
    return s.strip(JS_WHITESPACE)


def normalize(text: str) -> str:
    """Python port of normalize() from offchain/hash.js (NFC, LF, collapsed blanks, trimmed)."""
    text = unicodedata.normalize("NFC", str(text))
    text = re.sub(r"\r\n?", "\n", text)
    lines = [js_trim(re.sub(r"[ \t]+", " ", line)) for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return js_trim(text)


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def model_input(text: str) -> str:
    """Exact string the model sees for a given article text (normalized, clipped)."""
    return normalize(text)[:MAX_CHARS]
