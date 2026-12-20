// Wallet connection, contracts and transaction tracking. Chain data for the audit screen is read directly through
// the JSON-RPC node (not through the backend), so the audit trail does not depend on our server.
import { BrowserProvider, Contract, Interface, JsonRpcProvider } from "ethers";
import registryAbi from "../abi/ProvenanceRegistry.json";
import oracleAbi from "../abi/CredibilityOracle.json";
import marketAbi from "../abi/VerificationMarket.json";
import { decodeError } from "./errors.js";

// One interface for decoding custom errors of all three contracts (registry first; duplicates by name are skipped).
const seenErrors = new Set(registryAbi.filter((x) => x.type === "error").map((x) => x.name));
const extraErrors = [...oracleAbi, ...marketAbi].filter((x) => x.type === "error" && !seenErrors.has(x.name) && seenErrors.add(x.name));
export const errorInterface = new Interface([...registryAbi, ...extraErrors]);

export function connectedChain(config) {
  const reader = new JsonRpcProvider(config.rpcUrl, config.chainId, { staticNetwork: true });
  return {
    config, reader,
    registry: new Contract(config.addresses.ProvenanceRegistry, registryAbi, reader),
    oracle: new Contract(config.addresses.CredibilityOracle, oracleAbi, reader),
    market: new Contract(config.addresses.VerificationMarket, marketAbi, reader),
  };
}

export async function connectWallet(config) {
  if (!window.ethereum) throw new Error("Гаманець не знайдено. Встановіть MetaMask і оновіть сторінку.");
  const provider = new BrowserProvider(window.ethereum);
  await provider.send("eth_requestAccounts", []);
  const network = await provider.getNetwork();
  if (Number(network.chainId) !== config.chainId) {
    try {
      await provider.send("wallet_switchEthereumChain", [{ chainId: "0x" + config.chainId.toString(16) }]);
    } catch {
      throw new Error(`Гаманець підключений до іншої мережі (chainId ${network.chainId}). Потрібна мережа з chainId ${config.chainId}.`);
    }
  }
  const signer = await new BrowserProvider(window.ethereum).getSigner();
  return { signer, address: await signer.getAddress() };
}

// Roles are read from the contracts, never kept in the UI: the same account sees different screens after the chain changes.
export async function readRoles(chain, address) {
  const { registry, oracle } = chain;
  const [publisher, modelAdmin, oracleRole, admin] = await Promise.all([
    registry.getPublisher(address).then((p) => Boolean(p.registered)),
    oracle.MODEL_ADMIN_ROLE().then((r) => oracle.hasRole(r, address)),
    oracle.ORACLE_ROLE().then((r) => oracle.hasRole(r, address)),
    oracle.DEFAULT_ADMIN_ROLE().then((r) => oracle.hasRole(r, address)),
  ]);
  return { publisher, modelAdmin, oracle: oracleRole, admin };
}

export const explorerTx = (config, hash) => (config.chainId === 11155111 ? `https://sepolia.etherscan.io/tx/${hash}` : null);

// Sends one transaction and reports its life cycle: waiting for the wallet -> pending -> confirmed / failed.
// `track(update)` is called with {id, label, status, hash, error}; the function returns the receipt or throws a decoded error.
export async function sendTx(track, label, send) {
  const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  track({ id, label, status: "wallet" });
  try {
    const tx = await send();
    track({ id, label, status: "pending", hash: tx.hash });
    const receipt = await tx.wait();
    if (receipt.status !== 1) throw new Error("Транзакцію відхилено мережею.");
    track({ id, label, status: "confirmed", hash: tx.hash, block: receipt.blockNumber, gas: receipt.gasUsed.toString() });
    return receipt;
  } catch (e) {
    const message = decodeError(e, errorInterface);
    track({ id, label, status: "failed", error: message });
    const err = new Error(message);
    err.decoded = true;
    throw err;
  }
}

// Everything the audit screen shows comes from these three event streams.
export async function readAudit(chain) {
  const from = chain.config.startBlock;
  const [scores, registered, deactivated] = await Promise.all([
    chain.oracle.queryFilter(chain.oracle.filters.ScoreSubmitted(), from),
    chain.oracle.queryFilter(chain.oracle.filters.ModelVersionRegistered(), from),
    chain.oracle.queryFilter(chain.oracle.filters.ModelVersionDeactivated(), from),
  ]);
  const versions = {};
  for (const e of registered) {
    const v = Number(e.args.versionId);
    const mv = await chain.oracle.getModelVersion(v);
    versions[v] = { versionId: v, modelHash: e.args.modelHash, active: mv.active, tx: e.transactionHash, block: e.blockNumber };
  }
  for (const e of deactivated) if (versions[Number(e.args.versionId)]) versions[Number(e.args.versionId)].deactivatedTx = e.transactionHash;
  const rows = [];
  for (const e of scores) {
    const block = await e.getBlock();
    rows.push({
      articleId: Number(e.args.articleId), fakeProbability: Number(e.args.fakeProbability), versionId: Number(e.args.versionId),
      oracle: e.args.oracle, inputHash: e.args.inputHash, explanationCID: e.args.explanationCID, tx: e.transactionHash,
      block: e.blockNumber, timestamp: block.timestamp,
    });
  }
  rows.sort((a, b) => b.block - a.block);
  return { rows, versions: Object.values(versions).sort((a, b) => a.versionId - b.versionId) };
}
