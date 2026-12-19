const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-network-helpers");
const { contentHash } = require("../offchain/hash");

const MIN_STAKE = ethers.parseEther("0.001");
const VOTING_PERIOD = 3 * 24 * 3600;
const Status = { None: 0n, Registered: 1n, Scored: 2n, UnderReview: 3n, ConfirmedCredible: 4n, ConfirmedFake: 5n, Unverified: 6n };
const Side = { None: 0, Agree: 1, Disagree: 2 };

const ARTICLE = "Scientists confirm the new bridge in Kharkiv opened on schedule.\nThe city council published the inspection report.";
const MODEL_HASH = ethers.keccak256(ethers.toUtf8Bytes("logreg-tfidf-v1.joblib"));

async function deploySystem() {
  const [admin, oracleSigner, publisher, verifierA, verifierB, publisher2, reader, outsider, verifierC] = await ethers.getSigners();
  const registry = await ethers.deployContract("ProvenanceRegistry", [admin.address]);
  const oracle = await ethers.deployContract("CredibilityOracle", [admin.address, await registry.getAddress(), oracleSigner.address, admin.address]);
  const market = await ethers.deployContract("VerificationMarket", [admin.address, await registry.getAddress(), await oracle.getAddress(), MIN_STAKE, VOTING_PERIOD]);

  await registry.grantRole(await registry.STATUS_ROLE(), await oracle.getAddress());
  await registry.grantRole(await registry.STATUS_ROLE(), await market.getAddress());
  await registry.grantRole(await registry.MARKET_ROLE(), await market.getAddress());
  await oracle.registerModelVersion(MODEL_HASH, "ipfs://bafy-model-card-v1");
  await registry.connect(publisher).registerPublisher("Kharkiv Daily", "ipfs://bafy-publisher");

  return { registry, oracle, market, admin, oracleSigner, publisher, verifierA, verifierB, verifierC, publisher2, reader, outsider };
}

async function withArticle() {
  const ctx = await deploySystem();
  const hash = contentHash(ARTICLE);
  await ctx.registry.connect(ctx.publisher).registerArticle(hash, "bafkreiarticle0", "https://example.org/bridge");
  return { ...ctx, hash, articleId: 0 };
}

async function scoredArticle(probability = 80) {
  const ctx = await withArticle();
  await ctx.oracle.connect(ctx.oracleSigner).submitScore(0, probability, 1, ctx.hash, "bafkreiexplanation0");
  return ctx;
}
const scoredFake = () => scoredArticle(80);
const scoredCredible = () => scoredArticle(20);

async function openRound() {
  const ctx = await scoredFake();
  await ctx.market.openRound(0);
  const round = await ctx.market.getRound(0, 1);
  return { ...ctx, deadline: Number(round.deadline) };
}

// Agree side: A stakes 0.03 ETH; Disagree side: B stakes 0.01 ETH. Model says fake (80).
async function contestedRound() {
  const ctx = await openRound();
  await ctx.market.connect(ctx.verifierA).stake(0, Side.Agree, { value: ethers.parseEther("0.03") });
  await ctx.market.connect(ctx.verifierB).stake(0, Side.Disagree, { value: ethers.parseEther("0.01") });
  await time.increaseTo(ctx.deadline);
  return ctx;
}

module.exports = { deploySystem, withArticle, scoredFake, scoredCredible, openRound, contestedRound, Status, Side, MIN_STAKE, VOTING_PERIOD, ARTICLE, MODEL_HASH };
