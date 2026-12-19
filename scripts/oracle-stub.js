// Oracle stub: stands in for the ML service until ЛР3.
// For every registered article without a score it reads the CID from the ArticleRegistered event,
// downloads the text from the off-chain store, checks the hash, computes a test score with a simple
// keyword rule, uploads a JSON explanation and calls submitScore with the model version and input hash.
//
//   npx hardhat run scripts/oracle-stub.js --network localhost
//   WATCH=1     keep polling for new articles every 5 s
//   SIGNED=1    sign the score with the oracle key (EIP-712) and relay it from another account
const hre = require("hardhat");
const { ethers } = hre;
const { contracts, roles } = require("./lib");
const { createStore } = require("../offchain/store");
const { contentHash, cidDigest } = require("../offchain/hash");

const FAKE_MARKERS = ["!!!", "shocking", "secret", "microchip", "miracle", "they don't want you to know", "urgent", "100%"];
const CREDIBLE_MARKERS = ["according to", "report", "said", "published", "official", "sources", "inspection"];

// Test rule instead of the model: 50 + 12 per fake marker - 8 per credible marker, clamped to 1..99.
function stubModel(text) {
  const lower = text.toLowerCase();
  const features = [];
  let score = 50;
  for (const m of FAKE_MARKERS) if (lower.includes(m)) { score += 12; features.push({ token: m, contribution: 0.12 }); }
  for (const m of CREDIBLE_MARKERS) if (lower.includes(m)) { score -= 8; features.push({ token: m, contribution: -0.08 }); }
  return { fakeProbability: Math.max(1, Math.min(99, score)), features };
}

async function scoreArticle({ registry, oracle }, store, oracleSigner, relayer, articleId, contentCID, signed) {
  const article = await registry.getArticle(articleId);
  if (cidDigest(contentCID) !== article.cidDigest) throw new Error(`CID of article ${articleId} does not match the on-chain digest`);
  const text = (await store.get(contentCID)).toString("utf8");
  const inputHash = contentHash(text);
  if (inputHash !== article.contentHash) throw new Error(`Text of article ${articleId} was substituted: hash mismatch`);

  const versionId = Number(await oracle.modelVersionCount());
  const { fakeProbability, features } = stubModel(text);
  const explanation = { articleId, model: "oracle-stub (keyword rule, replaced by logistic regression in ЛР3)", versionId, inputHash, fakeProbability, features };
  const explanationCID = await store.put(JSON.stringify(explanation, null, 2));

  let tx;
  if (signed) {
    const deadline = (await ethers.provider.getBlock("latest")).timestamp + 3600;
    const domain = { name: "CredibilityOracle", version: "1", chainId: (await ethers.provider.getNetwork()).chainId, verifyingContract: await oracle.getAddress() };
    const types = { ScoreSubmission: [
      { name: "articleId", type: "uint256" }, { name: "fakeProbability", type: "uint8" }, { name: "versionId", type: "uint32" },
      { name: "inputHash", type: "bytes32" }, { name: "explanationDigest", type: "bytes32" }, { name: "deadline", type: "uint256" }] };
    const signature = await oracleSigner.signTypedData(domain, types, { articleId, fakeProbability, versionId, inputHash, explanationDigest: cidDigest(explanationCID), deadline });
    tx = await oracle.connect(relayer).submitScoreSigned(articleId, fakeProbability, versionId, inputHash, explanationCID, deadline, signature);
  } else {
    tx = await oracle.connect(oracleSigner).submitScore(articleId, fakeProbability, versionId, inputHash, explanationCID);
  }
  const receipt = await tx.wait();
  console.log(`  article ${articleId}: score ${fakeProbability}, model v${versionId}, input ${inputHash.slice(0, 10)}…, explanation ${explanationCID.slice(0, 16)}… tx ${tx.hash.slice(0, 12)}… gas ${receipt.gasUsed}${signed ? " (signed, relayed)" : ""}`);
  return { articleId, fakeProbability, versionId, inputHash, explanationCID, tx: tx.hash, gas: Number(receipt.gasUsed) };
}

async function runOnce(signed = process.env.SIGNED === "1") {
  const c = await contracts();
  const { oracle: oracleSigner, admin } = await roles();
  const store = createStore();
  const events = await c.registry.queryFilter(c.registry.filters.ArticleRegistered(), c.deployment.startBlock);
  const results = [];
  for (const e of events) {
    const id = Number(e.args.articleId);
    if (await c.oracle.hasScore(id)) continue;
    try {
      results.push(await scoreArticle(c, store, oracleSigner, admin, id, e.args.contentCID, signed));
    } catch (error) {
      console.log(`  article ${id}: skipped – ${error.message}`);
    }
  }
  return results;
}

async function main() {
  console.log(`Oracle stub on ${hre.network.name}`);
  do {
    const done = await runOnce();
    if (!done.length) console.log("  no new articles");
    if (process.env.WATCH === "1") await new Promise(r => setTimeout(r, 5000));
  } while (process.env.WATCH === "1");
}

if (require.main === module) {
  main().catch(error => {
    console.error(error);
    process.exitCode = 1;
  });
}

module.exports = { stubModel, scoreArticle, runOnce };
