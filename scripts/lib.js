// Shared helpers for the scripts: deployment file, contracts, role-based signers, waiting for the deadline.
const fs = require("fs");
const path = require("path");
const hre = require("hardhat");
const { ethers, network } = hre;

const DEPLOYMENTS = path.join(__dirname, "..", "deployments");

function loadDeployment() {
  const file = path.join(DEPLOYMENTS, `${network.name}.json`);
  if (!fs.existsSync(file)) throw new Error(`No deployment for ${network.name}. Run scripts/deploy.js first.`);
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

async function contracts() {
  const d = loadDeployment();
  return {
    deployment: d,
    registry: await ethers.getContractAt("ProvenanceRegistry", d.contracts.ProvenanceRegistry.address),
    oracle: await ethers.getContractAt("CredibilityOracle", d.contracts.CredibilityOracle.address),
    market: await ethers.getContractAt("VerificationMarket", d.contracts.VerificationMarket.address)
  };
}

// Account order (also in hardhat.config.js): 0 admin, 1 oracle, 2 publisher, 3 verifier A, 4 verifier B.
// With fewer keys (e.g. one Sepolia key) the missing roles fall back to the admin account.
async function roles() {
  const s = await ethers.getSigners();
  const pick = i => s[i] || s[0];
  return { admin: s[0], oracle: pick(1), publisher: pick(2), verifierA: pick(3), verifierB: pick(4), all: s };
}

const isLocal = () => ["hardhat", "localhost"].includes(network.name);

async function waitUntil(timestamp) {
  if (isLocal()) {
    const now = (await ethers.provider.getBlock("latest")).timestamp;
    if (now < timestamp) {
      await network.provider.send("evm_increaseTime", [Number(timestamp) - now]);
      await network.provider.send("evm_mine");
    }
    return;
  }
  for (;;) {
    const now = (await ethers.provider.getBlock("latest")).timestamp;
    if (now >= timestamp) return;
    const left = Number(timestamp) - now;
    console.log(`  waiting for the voting deadline: ${left} s left`);
    await new Promise(r => setTimeout(r, Math.min(left, 30) * 1000));
  }
}

const explorer = hash => (network.name === "sepolia" ? `https://sepolia.etherscan.io/tx/${hash}` : hash);

module.exports = { loadDeployment, contracts, roles, isLocal, waitUntil, explorer, DEPLOYMENTS };
