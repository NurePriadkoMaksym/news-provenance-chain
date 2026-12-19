// ЛР 4, експеримент E1: затримка підтвердження операцій (від надсилання транзакції до квитанції з 1 підтвердженням).
//   npx hardhat node                                   (automine)          -> LABEL=local-automine
//   HH_INTERVAL=12000 npx hardhat node                 (слот 12 с, як PoS)  -> LABEL=local-12s
//   REPS=30 LABEL=local-automine npx hardhat run bench/latency.js --network localhost
//   REPS=10 LABEL=sepolia        npx hardhat run bench/latency.js --network sepolia   (потрібні ключі в .env)
// Контракти розгортаються заново (або береться deployments/<network>.json, якщо REUSE=1).
// Результат: reports/lr4/raw/latency_<LABEL>.json
const fs = require("fs");
const path = require("path");
const hre = require("hardhat");
const { ethers, network } = hre;
const { contentHash } = require("../offchain/hash");

const REPS = Number(process.env.REPS || 30);
const LABEL = process.env.LABEL || network.name;
const CID = "bafkreieene4zrxm6x6lbvuhilbpzb5bmz767y3za3g2nafzvp5g4tuu4e4";
// JITTER_MS: random pause before each transaction. Without it a sequential bench always sends right after a block
// and on a 12 s chain measures exactly one full slot; real users arrive at random moments within the slot.
const JITTER_MS = Number(process.env.JITTER_MS || 0);

async function system() {
  const s = await ethers.getSigners();
  const pick = i => s[i] || s[0];
  const [admin, oracleSigner, publisher, verA, verB] = [0, 1, 2, 3, 4].map(pick);
  let registry, oracle, market;
  if (process.env.REUSE === "1") {
    const d = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "deployments", `${network.name}.json`), "utf8"));
    registry = await ethers.getContractAt("ProvenanceRegistry", d.contracts.ProvenanceRegistry.address);
    oracle = await ethers.getContractAt("CredibilityOracle", d.contracts.CredibilityOracle.address);
    market = await ethers.getContractAt("VerificationMarket", d.contracts.VerificationMarket.address);
  } else {
    registry = await (await ethers.deployContract("ProvenanceRegistry", [admin.address])).waitForDeployment();
    oracle = await (await ethers.deployContract("CredibilityOracle", [admin.address, await registry.getAddress(), oracleSigner.address, admin.address])).waitForDeployment();
    market = await (await ethers.deployContract("VerificationMarket", [admin.address, await registry.getAddress(), await oracle.getAddress(), ethers.parseEther("0.0001"), 60])).waitForDeployment();
    for (const [role, who] of [[await registry.STATUS_ROLE(), await oracle.getAddress()], [await registry.STATUS_ROLE(), await market.getAddress()], [await registry.MARKET_ROLE(), await market.getAddress()]]) {
      await (await registry.grantRole(role, who)).wait();
    }
  }
  if ((await oracle.modelVersionCount()) === 0n) await (await oracle.connect(admin).registerModelVersion(ethers.id("bench-model"), "ipfs://card")).wait();
  if (!(await registry.getPublisher(publisher.address)).registered) await (await registry.connect(publisher).registerPublisher("Bench Daily", "ipfs://p")).wait();
  return { admin, oracleSigner, publisher, verA, verB, registry, oracle, market };
}

async function timed(name, sendFn, rows) {
  if (JITTER_MS > 0) await new Promise(r => setTimeout(r, Math.random() * JITTER_MS));
  const t0 = performance.now();
  const tx = await sendFn();
  const tSent = performance.now();
  const sentBlock = await ethers.provider.getBlockNumber();
  const receipt = await tx.wait(1);
  const t1 = performance.now();
  rows.push({ op: name, ms: t1 - t0, sendMs: tSent - t0, gas: Number(receipt.gasUsed), blocksWaited: receipt.blockNumber - sentBlock, status: receipt.status });
  return receipt;
}

async function main() {
  const c = await system();
  const rows = [];
  const minStake = await c.market.minStake();
  const nextId = async () => Number(await c.registry.articleCount());
  console.log(`network=${network.name} label=${LABEL} reps=${REPS}`);
  for (let r = 0; r < REPS; r++) {
    const h = contentHash(`latency ${LABEL} ${r} ${Date.now()} ${Math.random()}`);
    const id = await nextId();
    await timed("registerArticle", () => c.registry.connect(c.publisher).registerArticle(h, CID, "https://example.org/bench"), rows);
    await timed("submitScore", () => c.oracle.connect(c.oracleSigner).submitScore(id, 80, 1, h, CID), rows);
    await timed("openRound", () => c.market.connect(c.verA).openRound(id), rows);
    await timed("stake", () => c.market.connect(c.verA).stake(id, 1, { value: minStake }), rows);
    await timed("verifyProvenance(view)", async () => {
      // view call: no transaction; wrapped to keep one code path
      const t = performance.now(); await c.registry.verifyProvenance(h);
      return { wait: async () => ({ gasUsed: 0n, blockNumber: await ethers.provider.getBlockNumber(), status: 1 }) , _t: t };
    }, rows);
    const last = rows.slice(-5).map(x => `${x.op}=${x.ms.toFixed(0)}ms`).join(" ");
    console.log(`#${r + 1} ${last}`);
  }
  const file = path.join(__dirname, "..", "reports", "lr4", "raw", `latency_${LABEL}.json`);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify({ network: network.name, label: LABEL, reps: REPS, generatedAt: new Date().toISOString(), rows }, null, 2));
  console.log(`saved ${file}`);
}

main().catch(e => { console.error(e); process.exitCode = 1; });
