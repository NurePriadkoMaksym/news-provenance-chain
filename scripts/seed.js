// Fills the system with demo data: a model version, a publisher and three articles stored off-chain.
//   npx hardhat run scripts/seed.js --network localhost
const hre = require("hardhat");
const { ethers } = hre;
const { contracts, roles } = require("./lib");
const { createStore } = require("../offchain/store");
const { contentHash } = require("../offchain/hash");

const ARTICLES = [
  {
    url: "https://example.org/kharkiv-bridge",
    text: "Kharkiv city council published the inspection report of the new bridge.\nAccording to the report, the bridge opened on schedule, officials said."
  },
  {
    url: "https://example.org/miracle-cure",
    text: "SHOCKING!!! Doctors hide a miracle cure that they don't want you to know about.\nShare before it is deleted, it is 100% true."
  },
  {
    url: "https://example.org/energy-prices",
    text: "Energy prices in the region rose by 4 percent in October, according to the statistics office.\nAnalysts said the growth was expected."
  }
];

async function main() {
  const { registry, oracle } = await contracts();
  const { admin, publisher } = await roles();
  const store = createStore();

  if ((await oracle.modelVersionCount()) === 0n) {
    const card = JSON.stringify({ name: "logreg-tfidf", version: 1, trainedOn: "ISOT (cleaned)", f1: 0.988, note: "artifact hash registered on-chain" });
    const cardCid = await store.put(card);
    const modelHash = ethers.keccak256(ethers.toUtf8Bytes(card));
    await (await oracle.connect(admin).registerModelVersion(modelHash, `ipfs://${cardCid}`)).wait();
    console.log(`Model version 1 registered, card ipfs://${cardCid}`);
  }

  if (!(await registry.getPublisher(publisher.address)).registered) {
    const profileCid = await store.put(JSON.stringify({ name: "Kharkiv Daily", site: "https://example.org" }));
    await (await registry.connect(publisher).registerPublisher("Kharkiv Daily", `ipfs://${profileCid}`)).wait();
    console.log(`Publisher ${publisher.address} registered`);
  }

  for (const a of ARTICLES) {
    const hash = contentHash(a.text);
    const [exists, , , id] = await registry.verifyProvenance(hash);
    if (exists) {
      console.log(`Article already registered as #${id}`);
      continue;
    }
    const cid = await store.put(a.text);
    const receipt = await (await registry.connect(publisher).registerArticle(hash, cid, a.url)).wait();
    const event = receipt.logs.map(l => registry.interface.parseLog(l)).find(e => e?.name === "ArticleRegistered");
    console.log(`Article #${event.args.articleId}: ${cid} hash ${hash.slice(0, 12)}… gas ${receipt.gasUsed}`);
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
