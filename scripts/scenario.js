// Main scenario of the topic, end to end, without UI and with the oracle stub instead of the model:
// publisher registers an article -> oracle scores it -> verifiers stake on opposite sides ->
// round is finalized -> verifiers claim -> reader checks provenance and file integrity.
//   npx hardhat run scripts/scenario.js --network localhost   (time is fast-forwarded)
//   npx hardhat run scripts/scenario.js --network sepolia     (waits for the real deadline)
const fs = require("fs");
const path = require("path");
const hre = require("hardhat");
const { ethers, network } = hre;
const { contracts, roles, waitUntil, explorer } = require("./lib");
const { createStore } = require("../offchain/store");
const { contentHash, cidDigest } = require("../offchain/hash");
const { scoreArticle } = require("./oracle-stub");

const SIDE = { Agree: 1, Disagree: 2 };
const STATUS = ["None", "Registered", "Scored", "UnderReview", "ConfirmedCredible", "ConfirmedFake", "Unverified"];

async function main() {
  const c = await contracts();
  const { registry, oracle, market } = c;
  const { admin, oracle: oracleSigner, publisher, verifierA, verifierB } = await roles();
  const store = createStore();
  const log = [];
  const step = async (name, txPromise) => {
    const tx = await txPromise;
    const receipt = await tx.wait();
    log.push({ step: name, tx: tx.hash, block: receipt.blockNumber, gas: Number(receipt.gasUsed) });
    console.log(`${String(log.length).padStart(2)}. ${name.padEnd(42)} gas ${String(receipt.gasUsed).padStart(7)}  ${explorer(tx.hash)}`);
    return receipt;
  };

  if ((await oracle.modelVersionCount()) === 0n) {
    await step("ML admin: registerModelVersion", oracle.connect(admin).registerModelVersion(ethers.keccak256(ethers.toUtf8Bytes("logreg-tfidf-v1")), "ipfs://model-card"));
  }
  if (!(await registry.getPublisher(publisher.address)).registered) {
    await step("Publisher: registerPublisher", registry.connect(publisher).registerPublisher("Kharkiv Daily", "ipfs://publisher-profile"));
  }

  // 1. publisher
  const text = `URGENT!!! Secret document proves the city will switch off all water tomorrow.\nNo official confirmation. (${new Date().toISOString()})`;
  const cid = await store.put(text);
  const hash = contentHash(text);
  const reg = await step("Publisher: registerArticle", registry.connect(publisher).registerArticle(hash, cid, "https://example.org/water"));
  const articleId = Number(reg.logs.map(l => { try { return registry.interface.parseLog(l); } catch { return null; } }).find(e => e?.name === "ArticleRegistered").args.articleId);
  console.log(`    article #${articleId}, CID ${cid}`);

  // 2. oracle stub
  const scored = await scoreArticle(c, store, oracleSigner, admin, articleId, cid, false);
  log.push({ step: "Oracle: submitScore", tx: scored.tx, gas: scored.gas });
  console.log(`${String(log.length).padStart(2)}. ${"Oracle: submitScore".padEnd(42)} gas ${String(scored.gas).padStart(7)}  ${explorer(scored.tx)}`);

  // 3. market
  await step("Verifier A: openRound", market.connect(verifierA).openRound(articleId));
  const roundId = Number(await market.roundCount(articleId));
  const minStake = await market.minStake();
  await step("Verifier A: stake Agree (2 x min)", market.connect(verifierA).stake(articleId, SIDE.Agree, { value: minStake * 2n }));
  if (verifierB.address !== verifierA.address) {
    await step("Verifier B: stake Disagree (1 x min)", market.connect(verifierB).stake(articleId, SIDE.Disagree, { value: minStake }));
  } else {
    console.log("    only one verifier key is configured: the round will be one-sided and end as Unverified");
  }
  const round = await market.getRound(articleId, roundId);
  await waitUntil(round.deadline);
  await step("Anyone: finalize", market.connect(admin).finalize(articleId));
  await step("Verifier A: claimReward", market.connect(verifierA).claimReward(articleId, roundId));
  if (verifierB.address !== verifierA.address) await step("Verifier B: claimReward", market.connect(verifierB).claimReward(articleId, roundId));

  // 4. reader
  const [exists, who, at] = await registry.verifyProvenance(hash);
  const article = await registry.getArticle(articleId);
  const score = await oracle.getScore(articleId);
  const fetched = (await store.get(cid)).toString("utf8");
  console.log("\nReader (view calls, no gas):");
  console.log(`  provenance: exists=${exists}, publisher=${who}, publishedAt=${new Date(Number(at) * 1000).toISOString()}`);
  console.log(`  model score: ${score.fakeProbability} (version ${score.versionId}), status: ${STATUS[Number(article.status)]}`);
  console.log(`  publisher reputation: ${(await registry.getPublisher(publisher.address)).reputation}`);
  console.log(`  integrity: CID digest ${cidDigest(cid) === article.cidDigest ? "OK" : "MISMATCH"}, content hash ${contentHash(fetched) === article.contentHash ? "OK" : "MISMATCH"}`);

  const total = log.reduce((s, x) => s + x.gas, 0);
  console.log(`\nTotal gas of the main scenario: ${total}`);
  const out = path.join(__dirname, "..", "reports", `scenario-${network.name}.json`);
  fs.mkdirSync(path.dirname(out), { recursive: true });
  fs.writeFileSync(out, JSON.stringify({ network: network.name, articleId, cid, steps: log, totalGas: total }, null, 2));
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
