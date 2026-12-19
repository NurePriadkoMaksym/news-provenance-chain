// Integrity check of an off-chain file against the chain:
// gets the CID from the ArticleRegistered event, downloads the file, recomputes the hash and compares.
//   ARTICLE_ID=0 npx hardhat run scripts/verify-integrity.js --network localhost
//   ARTICLE_ID=0 TAMPER=1 ...   simulates a substituted file (a copy with one changed word)
const fs = require("fs");
const hre = require("hardhat");
const { contracts } = require("./lib");
const { createStore } = require("../offchain/store");
const { contentHash, cidDigest } = require("../offchain/hash");
const { cidV1Raw } = require("../offchain/cid");

async function main() {
  const id = Number(process.env.ARTICLE_ID || 0);
  const { registry, deployment } = await contracts();
  const store = createStore();
  const article = await registry.getArticle(id);
  const [event] = await registry.queryFilter(registry.filters.ArticleRegistered(id), deployment.startBlock);
  const cid = event.args.contentCID;

  let bytes = await store.get(cid);
  if (process.env.TAMPER === "1") {
    const text = bytes.toString("utf8");
    const changed = text.replace(/\b(\w{5,})\b/, w => w.toUpperCase());
    bytes = Buffer.from(changed === text ? text + " " + "edited" : changed, "utf8");
    console.log("Simulating a substituted file: one word of the text was changed.");
  }
  const text = bytes.toString("utf8");

  const checks = [
    ["CID from the event matches the on-chain digest", cidDigest(cid) === article.cidDigest],
    ["Downloaded bytes match the CID (content addressing)", cidV1Raw(bytes) === cid],
    ["keccak256(normalized text) matches contentHash on-chain", contentHash(text) === article.contentHash]
  ];
  console.log(`Article #${id} on ${hre.network.name}`);
  console.log(`  CID:          ${cid}`);
  console.log(`  contentHash:  ${article.contentHash}`);
  console.log(`  file hash:    ${contentHash(text)}`);
  for (const [name, ok] of checks) console.log(`  ${ok ? "OK      " : "FAILED  "} ${name}`);
  const valid = checks.every(([, ok]) => ok);
  console.log(valid ? "RESULT: the file is genuine" : "RESULT: the file was substituted, do not trust it");
  if (!valid) process.exitCode = 2;
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
