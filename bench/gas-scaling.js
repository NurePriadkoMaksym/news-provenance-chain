// ЛР 4, експеримент E2: залежність газу від розміру вхідних даних і від кількості записів у контракті.
//   HH_ACCOUNTS=80 npx hardhat run bench/gas-scaling.js
// Газ у EVM детермінований: повтори з різними даними показують, чи є розкид (через холодні/теплі слоти,
// нульові байти calldata тощо). Результат: reports/lr4/raw/gas_scaling.json
const fs = require("fs");
const path = require("path");
const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-network-helpers");
const { contentHash } = require("../offchain/hash");

const REPS = 5;
const CID = "bafkreieene4zrxm6x6lbvuhilbpzb5bmz767y3za3g2nafzvp5g4tuu4e4"; // 59 chars, real CIDv1 length
const gasOf = async p => Number((await (await p).wait()).gasUsed);
let uniq = 0;
const freshHash = () => contentHash(`bench article ${++uniq} ${Math.random()}`);
const str = n => "x".repeat(n);

async function deploy(votingPeriod = 3600) {
  const s = await ethers.getSigners();
  const [admin, oracleSigner, publisher] = s;
  const registry = await ethers.deployContract("ProvenanceRegistry", [admin.address]);
  const oracle = await ethers.deployContract("CredibilityOracle", [admin.address, await registry.getAddress(), oracleSigner.address, admin.address]);
  const market = await ethers.deployContract("VerificationMarket", [admin.address, await registry.getAddress(), await oracle.getAddress(), ethers.parseEther("0.001"), votingPeriod]);
  await registry.grantRole(await registry.STATUS_ROLE(), await oracle.getAddress());
  await registry.grantRole(await registry.STATUS_ROLE(), await market.getAddress());
  await registry.grantRole(await registry.MARKET_ROLE(), await market.getAddress());
  await oracle.registerModelVersion(ethers.id("model"), "ipfs://card");
  await registry.connect(publisher).registerPublisher("Kharkiv Daily", "ipfs://p");
  return { s, admin, oracleSigner, publisher, registry, oracle, market };
}

const stats = xs => {
  const m = xs.reduce((a, b) => a + b, 0) / xs.length;
  const sd = Math.sqrt(xs.reduce((a, b) => a + (b - m) ** 2, 0) / Math.max(1, xs.length - 1));
  return { mean: m, sd, min: Math.min(...xs), max: Math.max(...xs), values: xs };
};

async function main() {
  const out = { reps: REPS, generatedAt: new Date().toISOString() };

  // A. registerArticle vs sourceUrl length (calldata + event data, not stored in state)
  {
    const c = await deploy();
    out.registerArticle_vs_url = [];
    for (const n of [0, 32, 64, 128, 256, 512, 1024, 2048, 4096]) {
      const g = [];
      for (let r = 0; r < REPS; r++) g.push(await gasOf(c.registry.connect(c.publisher).registerArticle(freshHash(), CID, str(n))));
      out.registerArticle_vs_url.push({ bytes: n, ...stats(g) });
      console.log(`registerArticle url=${n}B gas=${g.join(",")}`);
    }
  }
  // B. registerArticle vs CID length (stored as digest only -> calldata/event grow, state does not)
  {
    const c = await deploy();
    out.registerArticle_vs_cid = [];
    for (const n of [16, 59, 128, 256, 512, 1024]) {
      const g = [];
      for (let r = 0; r < REPS; r++) g.push(await gasOf(c.registry.connect(c.publisher).registerArticle(freshHash(), str(n), "https://example.org/a")));
      out.registerArticle_vs_cid.push({ bytes: n, ...stats(g) });
      console.log(`registerArticle cid=${n}B gas=${g.join(",")}`);
    }
  }
  // C. registerArticle / verifyProvenance vs number of records already in the contract
  {
    const c = await deploy();
    out.registerArticle_vs_records = [];
    const checkpoints = [0, 10, 100, 500, 1000, 2000, 5000];
    let have = 0;
    let lastHash;
    for (const target of checkpoints) {
      while (have < target) { await c.registry.connect(c.publisher).registerArticle(freshHash(), CID, "u"); have++; }
      const g = [], v = [];
      for (let r = 0; r < REPS; r++) {
        lastHash = freshHash();
        g.push(await gasOf(c.registry.connect(c.publisher).registerArticle(lastHash, CID, "https://example.org/a")));
        have++;
        v.push(Number(await c.registry.verifyProvenance.estimateGas(lastHash)));
      }
      out.registerArticle_vs_records.push({ records: target, ...stats(g), verifyProvenanceGas: stats(v) });
      console.log(`records=${target} registerArticle gas=${g.join(",")} verifyProvenance(view)=${v[0]}`);
    }
    // a bounded page read: the only place where work grows with data, capped by MAX_PAGE = 50
    out.getArticles_vs_page = [];
    for (const n of [1, 5, 10, 25, 50, 100]) {
      out.getArticles_vs_page.push({ limit: n, gas: Number(await c.registry.getArticles.estimateGas(0, n)) });
    }
  }
  // D. submitScore vs explanation CID length
  {
    const c = await deploy();
    out.submitScore_vs_cid = [];
    let id = 0;
    for (const n of [16, 59, 128, 256, 512, 1024]) {
      const g = [];
      for (let r = 0; r < REPS; r++) {
        const h = freshHash();
        await c.registry.connect(c.publisher).registerArticle(h, CID, "u");
        g.push(await gasOf(c.oracle.connect(c.oracleSigner).submitScore(id++, 77, 1, h, str(n))));
      }
      out.submitScore_vs_cid.push({ bytes: n, ...stats(g) });
      console.log(`submitScore cid=${n}B gas=${g.join(",")}`);
    }
  }
  // E. market: stake / finalize / claimReward vs number of stakers already in the round
  {
    const sizes = [2, 5, 10, 20, 40, 70];
    out.market_vs_stakers = [];
    for (const n of sizes) {
      const rows = { stakeLast: [], finalize: [], claimWinner: [], claimLoser: [] };
      for (let r = 0; r < REPS; r++) {
        const c = await deploy();
        const verifiers = c.s.slice(5, 5 + n);
        if (verifiers.length < n) throw new Error(`need HH_ACCOUNTS >= ${n + 5}`);
        const h = freshHash();
        await c.registry.connect(c.publisher).registerArticle(h, CID, "u");
        await c.oracle.connect(c.oracleSigner).submitScore(0, 80, 1, h, CID);
        await c.market.openRound(0);
        // alternate sides, agree gets slightly more weight
        for (let i = 0; i < n; i++) {
          const side = i % 2 === 0 ? 1 : 2;
          const value = ethers.parseEther(side === 1 ? "0.002" : "0.001");
          const g = await gasOf(c.market.connect(verifiers[i]).stake(0, side, { value }));
          if (i === n - 1) rows.stakeLast.push(g);
        }
        await time.increase(3601);
        rows.finalize.push(await gasOf(c.market.finalize(0)));
        rows.claimWinner.push(await gasOf(c.market.connect(verifiers[0]).claimReward(0, 1)));
        rows.claimLoser.push(await gasOf(c.market.connect(verifiers[1]).claimReward(0, 1)));
      }
      const row = { stakers: n };
      for (const k of Object.keys(rows)) row[k] = stats(rows[k]);
      out.market_vs_stakers.push(row);
      console.log(`stakers=${n} stake=${row.stakeLast.mean} finalize=${row.finalize.mean} claimW=${row.claimWinner.mean}`);
    }
  }
  const file = path.join(__dirname, "..", "reports", "lr4", "raw", "gas_scaling.json");
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(out, null, 2));
  console.log(`saved ${file}`);
}

main().catch(e => { console.error(e); process.exitCode = 1; });
