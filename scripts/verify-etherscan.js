// Verifies the source code of the deployed contracts on Etherscan.
//   npx hardhat run scripts/verify-etherscan.js --network sepolia   (needs ETHERSCAN_API_KEY)
const hre = require("hardhat");
const { loadDeployment } = require("./lib");

async function main() {
  const { contracts } = loadDeployment();
  for (const [name, { address, args }] of Object.entries(contracts)) {
    console.log(`Verifying ${name} at ${address}`);
    try {
      await hre.run("verify:verify", { address, constructorArguments: args });
      console.log(`  https://sepolia.etherscan.io/address/${address}#code`);
    } catch (error) {
      console.log(`  ${error.message.split("\n")[0]}`);
    }
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
