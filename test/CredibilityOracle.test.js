const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const { deploySystem, withArticle, scoredFake, Status, MODEL_HASH } = require("./fixtures");
const { contentHash, cidDigest } = require("../offchain/hash");

async function signScore(oracle, signer, s) {
  const domain = { name: "CredibilityOracle", version: "1", chainId: (await ethers.provider.getNetwork()).chainId, verifyingContract: await oracle.getAddress() };
  const types = {
    ScoreSubmission: [
      { name: "articleId", type: "uint256" }, { name: "fakeProbability", type: "uint8" }, { name: "versionId", type: "uint32" },
      { name: "inputHash", type: "bytes32" }, { name: "explanationDigest", type: "bytes32" }, { name: "deadline", type: "uint256" }
    ]
  };
  return signer.signTypedData(domain, types, { ...s, explanationDigest: cidDigest(s.explanationCID) });
}

describe("CredibilityOracle", function () {
  it("rejects zero addresses in the constructor", async function () {
    const { registry, admin } = await loadFixture(deploySystem);
    const F = await ethers.getContractFactory("CredibilityOracle");
    const r = await registry.getAddress();
    await expect(F.deploy(ethers.ZeroAddress, r, admin.address, admin.address)).to.be.revertedWithCustomError(F, "ZeroAddress");
    await expect(F.deploy(admin.address, ethers.ZeroAddress, admin.address, admin.address)).to.be.revertedWithCustomError(F, "ZeroAddress");
    await expect(F.deploy(admin.address, r, ethers.ZeroAddress, admin.address)).to.be.revertedWithCustomError(F, "ZeroAddress");
    await expect(F.deploy(admin.address, r, admin.address, ethers.ZeroAddress)).to.be.revertedWithCustomError(F, "ZeroAddress");
  });

  describe("model versions", function () {
    it("registers versions only by MODEL_ADMIN_ROLE and rejects a zero hash", async function () {
      const { oracle, admin, outsider } = await loadFixture(deploySystem);
      await expect(oracle.connect(outsider).registerModelVersion(MODEL_HASH, "")).to.be.revertedWithCustomError(oracle, "AccessControlUnauthorizedAccount");
      await expect(oracle.connect(admin).registerModelVersion(ethers.ZeroHash, "")).to.be.revertedWithCustomError(oracle, "InvalidModelHash");
      const h2 = ethers.keccak256(ethers.toUtf8Bytes("distilbert-v2"));
      await expect(oracle.connect(admin).registerModelVersion(h2, "ipfs://card-v2")).to.emit(oracle, "ModelVersionRegistered").withArgs(2, h2, "ipfs://card-v2");
      expect(await oracle.modelVersionCount()).to.equal(2n);
      const v = await oracle.getModelVersion(2);
      expect(v.modelHash).to.equal(h2);
      expect(v.metadataDigest).to.equal(cidDigest("ipfs://card-v2"));
      expect(v.active).to.equal(true);
    });

    it("rejects scores from a deactivated or unknown version", async function () {
      const { oracle, admin, oracleSigner, hash } = await loadFixture(withArticle);
      await expect(oracle.connect(admin).deactivateModelVersion(1)).to.emit(oracle, "ModelVersionDeactivated").withArgs(1);
      await expect(oracle.connect(oracleSigner).submitScore(0, 50, 1, hash, "cid")).to.be.revertedWithCustomError(oracle, "InactiveModelVersion").withArgs(1);
      await expect(oracle.connect(oracleSigner).submitScore(0, 50, 7, hash, "cid")).to.be.revertedWithCustomError(oracle, "InactiveModelVersion").withArgs(7);
      await expect(oracle.connect(admin).deactivateModelVersion(1)).to.be.revertedWithCustomError(oracle, "InactiveModelVersion");
      await expect(oracle.getModelVersion(0)).to.be.revertedWithCustomError(oracle, "InactiveModelVersion");
    });
  });

  describe("submitScore", function () {
    it("stores the result, model version and input hash, emits the event and moves the article to Scored", async function () {
      const { oracle, registry, oracleSigner, hash } = await loadFixture(withArticle);
      const tx = oracle.connect(oracleSigner).submitScore(0, 87, 1, hash, "bafkreiexpl");
      await expect(tx).to.emit(oracle, "ScoreSubmitted").withArgs(0, 87, 1, oracleSigner.address, hash, cidDigest("bafkreiexpl"), "bafkreiexpl");
      await expect(tx).to.emit(registry, "ArticleStatusChanged").withArgs(0, Status.Registered, Status.Scored);
      const s = await oracle.getScore(0);
      expect(s.fakeProbability).to.equal(87n);
      expect(s.versionId).to.equal(1n);
      expect(s.inputHash).to.equal(hash);
      expect(s.oracle).to.equal(oracleSigner.address);
      expect(s.explanationDigest).to.equal(cidDigest("bafkreiexpl"));
      expect(await oracle.hasScore(0)).to.equal(true);
    });

    it("accepts only the oracle role", async function () {
      const { oracle, outsider, hash } = await loadFixture(withArticle);
      await expect(oracle.connect(outsider).submitScore(0, 50, 1, hash, "cid"))
        .to.be.revertedWithCustomError(oracle, "AccessControlUnauthorizedAccount").withArgs(outsider.address, await oracle.ORACLE_ROLE());
    });

    it("checks the boundaries of the score: 0 and 100 pass, 101 fails", async function () {
      const { oracle, registry, publisher, oracleSigner, hash } = await loadFixture(withArticle);
      await expect(oracle.connect(oracleSigner).submitScore(0, 101, 1, hash, "cid")).to.be.revertedWithCustomError(oracle, "ScoreOutOfRange").withArgs(101);
      await expect(oracle.connect(oracleSigner).submitScore(0, 100, 1, hash, "cid")).to.emit(oracle, "ScoreSubmitted");
      const h2 = contentHash("second");
      await registry.connect(publisher).registerArticle(h2, "cid2", "");
      await expect(oracle.connect(oracleSigner).submitScore(1, 0, 1, h2, "cid")).to.emit(oracle, "ScoreSubmitted");
    });

    it("rejects an input hash that differs from the registered content hash", async function () {
      const { oracle, oracleSigner, hash } = await loadFixture(withArticle);
      const wrong = contentHash("text the model saw after substitution");
      await expect(oracle.connect(oracleSigner).submitScore(0, 50, 1, wrong, "cid"))
        .to.be.revertedWithCustomError(oracle, "InputHashMismatch").withArgs(hash, wrong);
    });

    it("rejects an unknown article, an empty explanation CID and a repeated call", async function () {
      const { oracle, oracleSigner, hash } = await loadFixture(withArticle);
      await expect(oracle.connect(oracleSigner).submitScore(3, 50, 1, hash, "cid")).to.be.revertedWithCustomError(oracle, "ArticleNotFound").withArgs(3);
      await expect(oracle.connect(oracleSigner).submitScore(0, 50, 1, hash, "")).to.be.revertedWithCustomError(oracle, "EmptyCID");
      await oracle.connect(oracleSigner).submitScore(0, 50, 1, hash, "cid");
      await expect(oracle.connect(oracleSigner).submitScore(0, 10, 1, hash, "cid")).to.be.revertedWithCustomError(oracle, "ScoreAlreadySubmitted").withArgs(0);
    });

    it("keeps old scores unchanged when a new model version is released", async function () {
      const { oracle, admin } = await loadFixture(scoredFake);
      await oracle.connect(admin).registerModelVersion(ethers.keccak256(ethers.toUtf8Bytes("v2")), "");
      await oracle.connect(admin).deactivateModelVersion(1);
      const s = await oracle.getScore(0);
      expect(s.versionId).to.equal(1n);
      expect(s.fakeProbability).to.equal(80n);
    });

    it("reverts getScore for an unscored article", async function () {
      const { oracle } = await loadFixture(withArticle);
      expect(await oracle.hasScore(0)).to.equal(false);
      await expect(oracle.getScore(0)).to.be.revertedWithCustomError(oracle, "ScoreNotFound").withArgs(0);
    });
  });

  describe("emergency procedures", function () {
    it("blocks scores while paused", async function () {
      const { oracle, admin, oracleSigner, hash, outsider } = await loadFixture(withArticle);
      await expect(oracle.connect(outsider).pause()).to.be.revertedWithCustomError(oracle, "AccessControlUnauthorizedAccount");
      await oracle.connect(admin).pause();
      await expect(oracle.connect(oracleSigner).submitScore(0, 50, 1, hash, "cid")).to.be.revertedWithCustomError(oracle, "EnforcedPause");
      await oracle.connect(admin).unpause();
      await expect(oracle.connect(oracleSigner).submitScore(0, 50, 1, hash, "cid")).to.emit(oracle, "ScoreSubmitted");
    });

    it("replaces the oracle key: the old key loses access, the new one gets it", async function () {
      const { oracle, admin, oracleSigner, outsider, hash } = await loadFixture(withArticle);
      await expect(oracle.connect(outsider).setOracle(outsider.address)).to.be.revertedWithCustomError(oracle, "AccessControlUnauthorizedAccount");
      await expect(oracle.connect(admin).setOracle(ethers.ZeroAddress)).to.be.revertedWithCustomError(oracle, "ZeroAddress");
      await expect(oracle.connect(admin).setOracle(outsider.address)).to.emit(oracle, "OracleReplaced").withArgs(oracleSigner.address, outsider.address);
      expect(await oracle.oracle()).to.equal(outsider.address);
      await expect(oracle.connect(oracleSigner).submitScore(0, 50, 1, hash, "cid")).to.be.revertedWithCustomError(oracle, "AccessControlUnauthorizedAccount");
      await expect(oracle.connect(outsider).submitScore(0, 50, 1, hash, "cid")).to.emit(oracle, "ScoreSubmitted");
    });
  });

  describe("signed scores (EIP-712)", function () {
    it("accepts a score signed by the oracle and relayed by anyone", async function () {
      const { oracle, oracleSigner, outsider, hash } = await loadFixture(withArticle);
      const s = { articleId: 0, fakeProbability: 64, versionId: 1, inputHash: hash, explanationCID: "bafkreisigned", deadline: (await time.latest()) + 600 };
      const sig = await signScore(oracle, oracleSigner, s);
      await expect(oracle.connect(outsider).submitScoreSigned(s.articleId, s.fakeProbability, s.versionId, s.inputHash, s.explanationCID, s.deadline, sig))
        .to.emit(oracle, "ScoreSubmitted").withArgs(0, 64, 1, oracleSigner.address, hash, cidDigest("bafkreisigned"), "bafkreisigned");
      expect((await oracle.getScore(0)).oracle).to.equal(oracleSigner.address);
    });

    it("rejects an expired signature, a signer without the role and a tampered score", async function () {
      const { oracle, oracleSigner, outsider, hash } = await loadFixture(withArticle);
      const base = { articleId: 0, fakeProbability: 64, versionId: 1, inputHash: hash, explanationCID: "cid" };
      const past = (await time.latest()) - 1;
      const expired = await signScore(oracle, oracleSigner, { ...base, deadline: past });
      await expect(oracle.submitScoreSigned(0, 64, 1, hash, "cid", past, expired)).to.be.revertedWithCustomError(oracle, "SignatureExpired");

      const deadline = (await time.latest()) + 600;
      const foreign = await signScore(oracle, outsider, { ...base, deadline });
      await expect(oracle.submitScoreSigned(0, 64, 1, hash, "cid", deadline, foreign))
        .to.be.revertedWithCustomError(oracle, "InvalidSigner").withArgs(outsider.address);

      const genuine = await signScore(oracle, oracleSigner, { ...base, deadline });
      // an attacker changes the probability: the recovered address is no longer the oracle
      await expect(oracle.submitScoreSigned(0, 5, 1, hash, "cid", deadline, genuine)).to.be.revertedWithCustomError(oracle, "InvalidSigner");
    });

    it("exposes the EIP-712 domain separator", async function () {
      const { oracle } = await loadFixture(deploySystem);
      const domain = { name: "CredibilityOracle", version: "1", chainId: (await ethers.provider.getNetwork()).chainId, verifyingContract: await oracle.getAddress() };
      expect(await oracle.domainSeparator()).to.equal(ethers.TypedDataEncoder.hashDomain(domain));
    });
  });
});

module.exports = { signScore };
