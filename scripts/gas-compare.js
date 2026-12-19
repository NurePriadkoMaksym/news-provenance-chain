// Gas of registerArticle, openRound and stake before and after the storage optimizations.
//   npx hardhat run scripts/gas-compare.js
const fs = require("fs");
const path = require("path");
const hre = require("hardhat");
const { ethers } = hre;
const { contentHash } = require("../offchain/hash");

const CID = "bafkreieene4zrxm6x6lbvuhilbpzb5bmz767y3za3g2nafzvp5g4tuu4e4";
const URL = "https://example.org/news/2026/11/kharkiv-bridge-opened-on-schedule";
const gasOf = async p => Number((await (await p).wait()).gasUsed);

async function system() {
  const [admin, oracleSigner, publisher] = await ethers.getSigners();
  const registry = await ethers.deployContract("ProvenanceRegistry", [admin.address]);
  const oracle = await ethers.deployContract("CredibilityOracle", [admin.address, await registry.getAddress(), oracleSigner.address, admin.address]);
  await registry.grantRole(await registry.STATUS_ROLE(), await oracle.getAddress());
  await oracle.registerModelVersion(ethers.id("model"), "");
  await registry.connect(publisher).registerPublisher("Kharkiv Daily", "ipfs://p");
  return { admin, oracleSigner, publisher, registry, oracle };
}

async function measureMarket(kind) {
  const s = await system();
  const [, , , vA, vB] = await ethers.getSigners();
  const market = kind === "before"
    ? await ethers.deployContract("MarketUnoptimized", [await s.registry.getAddress(), await s.oracle.getAddress(), ethers.parseEther("0.001"), 3600])
    : await ethers.deployContract("VerificationMarket", [s.admin.address, await s.registry.getAddress(), await s.oracle.getAddress(), ethers.parseEther("0.001"), 3600]);
  await s.registry.grantRole(await s.registry.STATUS_ROLE(), await market.getAddress());
  const results = { openRound: [], stake: [] };
  for (let i = 0; i < 2; i++) { // the second iteration is measured (warm, comparable)
    const h = contentHash(`article ${kind} ${i}`);
    await s.registry.connect(s.publisher).registerArticle(h, CID, URL);
    await s.oracle.connect(s.oracleSigner).submitScore(i, 80, 1, h, CID);
    results.openRound.push(await gasOf(market.openRound(i)));
    results.stake.push(await gasOf(market.connect(vA).stake(i, 1, { value: ethers.parseEther("0.002") })));
    await market.connect(vB).stake(i, 2, { value: ethers.parseEther("0.001") });
  }
  return { openRound: results.openRound[1], stake: results.stake[1] };
}

async function measureRegistry(kind) {
  const [admin, , publisher] = await ethers.getSigners();
  const registry = kind === "before"
    ? await ethers.deployContract("RegistryUnoptimized")
    : await ethers.deployContract("ProvenanceRegistry", [admin.address]);
  if (kind === "before") await registry.connect(publisher).registerPublisher("Kharkiv Daily");
  else await registry.connect(publisher).registerPublisher("Kharkiv Daily", "ipfs://p");
  await registry.connect(publisher).registerArticle(contentHash("warm-up"), CID, URL);
  return { registerArticle: await gasOf(registry.connect(publisher).registerArticle(contentHash(`measured ${kind}`), CID, URL)) };
}

async function main() {
  const before = { ...(await measureRegistry("before")), ...(await measureMarket("before")) };
  const after = { ...(await measureRegistry("after")), ...(await measureMarket("after")) };
  const rows = Object.keys(before).map(fn => ({
    function: fn,
    before: before[fn],
    after: after[fn],
    saved: before[fn] - after[fn],
    percent: (((before[fn] - after[fn]) / before[fn]) * 100).toFixed(1)
  }));
  console.table(rows);
  fs.mkdirSync(path.join(__dirname, "..", "reports"), { recursive: true });
  fs.writeFileSync(path.join(__dirname, "..", "reports", "gas-compare.json"), JSON.stringify(rows, null, 2));
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
