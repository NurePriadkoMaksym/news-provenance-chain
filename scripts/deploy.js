// Deploys ProvenanceRegistry, CredibilityOracle and VerificationMarket, wires the roles and writes
// deployments/<network>.json. Parameters come from the environment, keys only from .env:
//   ORACLE_ADDRESS  oracle service account (default: account #1, or the deployer if there is only one key)
//   MODEL_ADMIN     ML team account (default: deployer)
//   MIN_STAKE       minimum stake in ETH (default 0.001)
//   VOTING_PERIOD   round duration in seconds (default 259200 = 3 days locally, 600 on Sepolia)
const fs = require("fs");
const path = require("path");
const hre = require("hardhat");
const { ethers, network } = hre;
const { DEPLOYMENTS, roles, isLocal } = require("./lib");

async function main() {
  const { admin, oracle: oracleSigner } = await roles();
  const oracleAddress = process.env.ORACLE_ADDRESS || oracleSigner.address;
  const modelAdmin = process.env.MODEL_ADMIN || admin.address;
  const minStake = ethers.parseEther(process.env.MIN_STAKE || "0.001");
  const votingPeriod = Number(process.env.VOTING_PERIOD || (isLocal() ? 3 * 24 * 3600 : 600));
  const startBlock = await ethers.provider.getBlockNumber();
  console.log(`Network ${network.name}, admin ${admin.address}, oracle ${oracleAddress}`);

  const gas = {};
  const deploy = async (name, args) => {
    const c = await ethers.deployContract(name, args);
    const receipt = await c.deploymentTransaction().wait();
    gas[name] = Number(receipt.gasUsed);
    console.log(`${name.padEnd(20)} ${await c.getAddress()}  (gas ${receipt.gasUsed})`);
    return c;
  };

  const registry = await deploy("ProvenanceRegistry", [admin.address]);
  const oracleArgs = [admin.address, await registry.getAddress(), oracleAddress, modelAdmin];
  const oracle = await deploy("CredibilityOracle", oracleArgs);
  const marketArgs = [admin.address, await registry.getAddress(), await oracle.getAddress(), minStake, votingPeriod];
  const market = await deploy("VerificationMarket", marketArgs);

  for (const [role, account] of [
    [await registry.STATUS_ROLE(), await oracle.getAddress()],
    [await registry.STATUS_ROLE(), await market.getAddress()],
    [await registry.MARKET_ROLE(), await market.getAddress()]
  ]) {
    const receipt = await (await registry.grantRole(role, account)).wait();
    gas.grantRole = (gas.grantRole || 0) + Number(receipt.gasUsed);
  }

  const deployment = {
    network: network.name,
    chainId: Number((await ethers.provider.getNetwork()).chainId),
    deployedAt: new Date().toISOString(),
    startBlock,
    parameters: { minStake: minStake.toString(), votingPeriod, oracle: oracleAddress, modelAdmin },
    gas,
    contracts: {
      ProvenanceRegistry: { address: await registry.getAddress(), args: [admin.address] },
      CredibilityOracle: { address: await oracle.getAddress(), args: oracleArgs },
      VerificationMarket: { address: await market.getAddress(), args: marketArgs.map(String) }
    }
  };
  fs.mkdirSync(DEPLOYMENTS, { recursive: true });
  fs.writeFileSync(path.join(DEPLOYMENTS, `${network.name}.json`), JSON.stringify(deployment, null, 2));
  console.log(`Saved deployments/${network.name}.json`);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
