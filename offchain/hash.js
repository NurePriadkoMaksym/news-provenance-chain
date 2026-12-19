// Text normalization and content hash H = keccak256(T) from the ЛР1 design (formula 1.2).
const { keccak256, toUtf8Bytes } = require("ethers");

// Unicode NFC, unified line endings, collapsed spaces and tabs, trimmed lines and text.
function normalize(text) {
  return String(text)
    .normalize("NFC")
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map(line => line.replace(/[ \t]+/g, " ").trim())
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function contentHash(text) {
  return keccak256(toUtf8Bytes(normalize(text)));
}

// Digest that the contracts keep for CIDs: keccak256(bytes(cid)).
function cidDigest(cid) {
  return keccak256(toUtf8Bytes(cid));
}

module.exports = { normalize, contentHash, cidDigest };
