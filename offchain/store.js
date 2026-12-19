// Off-chain storage for article texts, model explanations and model cards.
//
// LocalStore: content-addressed folder (offchain-data/<cid>), CIDs are real IPFS CIDv1 (raw, sha2-256),
//             so the same bytes added to any IPFS node get the same CID.
// PinataStore: uploads to IPFS through Pinata (pinFileToIPFS) and reads through the gateway.
//             Enabled when PINATA_JWT is set; the local copy is written as well.
const fs = require("fs");
const path = require("path");
const { cidV1Raw } = require("./cid");

class LocalStore {
  constructor(dir = process.env.OFFCHAIN_DIR || path.join(__dirname, "..", "offchain-data")) {
    this.dir = dir;
    fs.mkdirSync(dir, { recursive: true });
  }

  async put(content) {
    const bytes = Buffer.isBuffer(content) ? content : Buffer.from(String(content), "utf8");
    const cid = cidV1Raw(bytes);
    fs.writeFileSync(path.join(this.dir, cid), bytes);
    return cid;
  }

  async get(cid) {
    const file = path.join(this.dir, path.basename(cid));
    if (!fs.existsSync(file)) throw new Error(`CID ${cid} not found in ${this.dir}`);
    return fs.readFileSync(file);
  }

  pathOf(cid) {
    return path.join(this.dir, path.basename(cid));
  }
}

class PinataStore extends LocalStore {
  constructor(jwt, gateway = process.env.PINATA_GATEWAY || "https://gateway.pinata.cloud") {
    super();
    this.jwt = jwt;
    this.gateway = gateway.replace(/\/$/, "");
  }

  async put(content) {
    const bytes = Buffer.isBuffer(content) ? content : Buffer.from(String(content), "utf8");
    const localCid = await super.put(bytes);
    const form = new FormData();
    form.append("file", new Blob([bytes]), localCid);
    form.append("pinataOptions", JSON.stringify({ cidVersion: 1 }));
    const res = await fetch("https://api.pinata.cloud/pinning/pinFileToIPFS", {
      method: "POST",
      headers: { Authorization: `Bearer ${this.jwt}` },
      body: form
    });
    if (!res.ok) throw new Error(`Pinata upload failed: ${res.status} ${await res.text()}`);
    const { IpfsHash } = await res.json();
    return IpfsHash;
  }

  async get(cid) {
    try {
      return await super.get(cid);
    } catch {
      const res = await fetch(`${this.gateway}/ipfs/${cid}`);
      if (!res.ok) throw new Error(`Gateway returned ${res.status} for ${cid}`);
      return Buffer.from(await res.arrayBuffer());
    }
  }
}

function createStore() {
  return process.env.PINATA_JWT ? new PinataStore(process.env.PINATA_JWT) : new LocalStore();
}

module.exports = { LocalStore, PinataStore, createStore };
