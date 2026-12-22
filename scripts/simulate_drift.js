// Demo for the drift monitor: registers a batch of articles from a JSON list of texts (a simulated influx).
//   DRIFT_TEXTS=path/to/texts.json npx hardhat run scripts/simulate_drift.js --network localhost
// The oracle scores them as usual; GET /api/model/drift then compares the on-chain scores with the reference.
const fs = require("fs");
const hre = require("hardhat");
const { contracts, roles } = require("./lib");
const { createStore } = require("../offchain/store");
const { contentHash } = require("../offchain/hash");

async function main() {
  const texts = JSON.parse(fs.readFileSync(process.env.DRIFT_TEXTS, "utf8"));
  const { registry } = await contracts();
  const { publisher } = await roles();
  const store = createStore();
  let n = 0;
  for (const [i, text] of texts.entries()) {
    const hash = contentHash(text);
    const [exists] = await registry.verifyProvenance(hash);
    if (exists) continue;
    const cid = await store.put(text);
    await (await registry.connect(publisher).registerArticle(hash, cid, `https://example.org/influx-${i}`)).wait();
    n++;
  }
  console.log(`Registered ${n} articles`);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
