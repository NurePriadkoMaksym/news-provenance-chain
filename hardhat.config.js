require("@nomicfoundation/hardhat-toolbox");
require("dotenv").config({ quiet: true });
const path = require("path");
const { subtask } = require("hardhat/config");
const { TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD } = require("hardhat/builtin-tasks/task-names");

const SOLC_VERSION = "0.8.28";

// Optional: compile with the solc-js package from node_modules instead of downloading the compiler.
// Useful on machines without access to binaries.soliditylang.org. Enable with SOLC_LOCAL=1.
if (process.env.SOLC_LOCAL === "1") {
  subtask(TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD, async (args, hre, runSuper) => {
    if (args.solcVersion !== SOLC_VERSION) return runSuper();
    const solc = require("solc");
    return {
      compilerPath: path.join(path.dirname(require.resolve("solc")), "soljson.js"),
      isSolcJs: true,
      version: SOLC_VERSION,
      longVersion: solc.version()
    };
  });
}

const { SEPOLIA_RPC_URL, ETHERSCAN_API_KEY } = process.env;
// Account order used by all scripts: 0 admin, 1 oracle, 2 publisher, 3 verifier A, 4 verifier B.
const sepoliaAccounts = ["PRIVATE_KEY", "ORACLE_PRIVATE_KEY", "PUBLISHER_PRIVATE_KEY", "VERIFIER1_PRIVATE_KEY", "VERIFIER2_PRIVATE_KEY"]
  .map(name => process.env[name])
  .filter(Boolean);

/** @type import('hardhat/config').HardhatUserConfig */
module.exports = {
  solidity: {
    version: SOLC_VERSION,
    settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: "cancun" }
  },
  networks: {
    // HH_ACCOUNTS: more funded accounts for the lab 4 load benches; HH_INTERVAL: block time in ms (0 = automine),
    // e.g. HH_INTERVAL=12000 imitates the 12 s slot of Ethereum PoS (Sepolia / mainnet).
    hardhat: {
      chainId: 31337,
      accounts: { count: Number(process.env.HH_ACCOUNTS || 20), accountsBalance: "100000000000000000000000" },
      ...(Number(process.env.HH_INTERVAL || 0) > 0
        ? { mining: { auto: false, interval: Number(process.env.HH_INTERVAL), mempool: { order: "fifo" } } }
        : {})
    },
    localhost: { url: process.env.LOCAL_RPC_URL || "http://127.0.0.1:8545", chainId: 31337 },
    // second local node with 12 s blocks (HH_INTERVAL=12000 npx hardhat node --port 8546), lab 4 benches
    local12: { url: "http://127.0.0.1:8546", chainId: 31337 },
    ...(SEPOLIA_RPC_URL
      ? { sepolia: { url: SEPOLIA_RPC_URL, accounts: sepoliaAccounts, chainId: 11155111 } }
      : {})
  },
  etherscan: { apiKey: ETHERSCAN_API_KEY || "" },
  sourcify: { enabled: false },
  gasReporter: {
    enabled: process.env.REPORT_GAS === "1",
    outputFile: process.env.GAS_REPORT_FILE || undefined,
    noColors: !!process.env.GAS_REPORT_FILE,
    excludeContracts: ["RegistryUnoptimized", "MarketUnoptimized", "RejectingVerifier"],
    showMethodSig: false
  },
  mocha: { timeout: 120000 }
};
