// IPFS CIDv1 for raw content (codec raw 0x55, multihash sha2-256), multibase base32 lower-case.
// For files up to the default chunk size (256 KiB) this is the same CID that
// `ipfs add --cid-version 1 --raw-leaves` produces.
const crypto = require("crypto");

const ALPHABET = "abcdefghijklmnopqrstuvwxyz234567";

function base32(bytes) {
  let bits = 0;
  let value = 0;
  let out = "";
  for (const byte of bytes) {
    value = (value << 8) | byte;
    bits += 8;
    while (bits >= 5) {
      out += ALPHABET[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) out += ALPHABET[(value << (5 - bits)) & 31];
  return out;
}

function cidV1Raw(content) {
  const digest = crypto.createHash("sha256").update(content).digest();
  const bytes = Buffer.concat([Buffer.from([0x01, 0x55, 0x12, 0x20]), digest]);
  return "b" + base32(bytes);
}

module.exports = { cidV1Raw, base32 };
