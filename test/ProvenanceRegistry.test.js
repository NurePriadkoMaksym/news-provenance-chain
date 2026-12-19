const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { deploySystem, withArticle, Status } = require("./fixtures");
const { contentHash, cidDigest } = require("../offchain/hash");

describe("ProvenanceRegistry", function () {
  describe("publishers", function () {
    it("registers a publisher, keeping only the metadata digest in storage", async function () {
      const { registry, publisher2 } = await loadFixture(deploySystem);
      await expect(registry.connect(publisher2).registerPublisher("Lviv Post", "ipfs://bafy-lviv"))
        .to.emit(registry, "PublisherRegistered")
        .withArgs(publisher2.address, "Lviv Post", "ipfs://bafy-lviv", cidDigest("ipfs://bafy-lviv"));
      const record = await registry.getPublisher(publisher2.address);
      expect(record.registered).to.equal(true);
      expect(record.reputation).to.equal(0n);
      expect(record.metadataDigest).to.equal(cidDigest("ipfs://bafy-lviv"));
    });

    it("rejects an empty or too long name and a second registration", async function () {
      const { registry, publisher, publisher2 } = await loadFixture(deploySystem);
      await expect(registry.connect(publisher2).registerPublisher("", "")).to.be.revertedWithCustomError(registry, "InvalidName");
      await expect(registry.connect(publisher2).registerPublisher("x".repeat(65), "")).to.be.revertedWithCustomError(registry, "InvalidName");
      await expect(registry.connect(publisher).registerPublisher("Again", ""))
        .to.be.revertedWithCustomError(registry, "PublisherAlreadyRegistered").withArgs(publisher.address);
    });
  });

  describe("articles", function () {
    it("registers an article: digests in storage, full CID and URL in the event, status Registered", async function () {
      const { registry, publisher } = await loadFixture(deploySystem);
      const hash = contentHash("Some text");
      const tx = registry.connect(publisher).registerArticle(hash, "bafkreitest", "https://example.org/a");
      await expect(tx).to.emit(registry, "ArticleRegistered").withArgs(0, publisher.address, hash, cidDigest("bafkreitest"), "bafkreitest", "https://example.org/a");
      await expect(tx).to.emit(registry, "ArticleStatusChanged").withArgs(0, Status.None, Status.Registered);
      const a = await registry.getArticle(0);
      expect(a.contentHash).to.equal(hash);
      expect(a.publisher).to.equal(publisher.address);
      expect(a.status).to.equal(Status.Registered);
      expect((await registry.getPublisher(publisher.address)).articles).to.equal(1n);
    });

    it("rejects articles from unregistered publishers", async function () {
      const { registry, outsider } = await loadFixture(deploySystem);
      await expect(registry.connect(outsider).registerArticle(contentHash("t"), "cid", ""))
        .to.be.revertedWithCustomError(registry, "PublisherNotRegistered").withArgs(outsider.address);
    });

    it("rejects a zero hash, an empty CID and a duplicate hash", async function () {
      const { registry, publisher, hash } = await loadFixture(withArticle);
      await expect(registry.connect(publisher).registerArticle(ethers.ZeroHash, "cid", "")).to.be.revertedWithCustomError(registry, "InvalidHash");
      await expect(registry.connect(publisher).registerArticle(contentHash("other"), "", "")).to.be.revertedWithCustomError(registry, "EmptyCID");
      await expect(registry.connect(publisher).registerArticle(hash, "cid2", ""))
        .to.be.revertedWithCustomError(registry, "ArticleAlreadyExists").withArgs(hash);
    });

    it("lets anyone check provenance for free by content hash", async function () {
      const { registry, publisher, hash, reader } = await loadFixture(withArticle);
      const [exists, who, at, id] = await registry.connect(reader).verifyProvenance(hash);
      expect(exists).to.equal(true);
      expect(who).to.equal(publisher.address);
      expect(at).to.be.greaterThan(0n);
      expect(id).to.equal(0n);
      const missing = await registry.verifyProvenance(contentHash("tampered text"));
      expect(missing[0]).to.equal(false);
    });

    it("reverts for an unknown article and reports existence", async function () {
      const { registry } = await loadFixture(withArticle);
      expect(await registry.articleExists(0)).to.equal(true);
      expect(await registry.articleExists(1)).to.equal(false);
      await expect(registry.getArticle(1)).to.be.revertedWithCustomError(registry, "ArticleNotFound").withArgs(1);
    });

    it("returns articles page by page with a capped page size", async function () {
      const { registry, publisher } = await loadFixture(deploySystem);
      for (let i = 0; i < 53; i++) await registry.connect(publisher).registerArticle(contentHash(`article ${i}`), `cid${i}`, "");
      expect(await registry.articleCount()).to.equal(53n);
      expect((await registry.getArticles(0, 5)).length).to.equal(5);
      expect((await registry.getArticles(50, 10)).length).to.equal(3);
      expect((await registry.getArticles(0, 500)).length).to.equal(50);
      expect((await registry.getArticles(53, 1)).length).to.equal(0);
    });
  });

  describe("state machine", function () {
    it("allows exactly the transitions of the article state machine", async function () {
      const { registry } = await loadFixture(deploySystem);
      const allowed = new Set(["1-2", "2-3", "3-4", "3-5", "3-6", "6-3"]);
      for (let from = 0; from <= 6; from++) {
        for (let to = 0; to <= 6; to++) {
          expect(await registry.isTransitionAllowed(from, to), `${from}->${to}`).to.equal(allowed.has(`${from}-${to}`));
        }
      }
    });

    it("rejects an invalid transition and a caller without STATUS_ROLE", async function () {
      const { registry, admin, outsider } = await loadFixture(withArticle);
      await expect(registry.connect(outsider).setStatus(0, Status.Scored)).to.be.revertedWithCustomError(registry, "AccessControlUnauthorizedAccount");
      await registry.connect(admin).grantRole(await registry.STATUS_ROLE(), admin.address);
      await expect(registry.connect(admin).setStatus(0, Status.ConfirmedFake))
        .to.be.revertedWithCustomError(registry, "InvalidTransition").withArgs(0, Status.Registered, Status.ConfirmedFake);
      await expect(registry.connect(admin).setStatus(5, Status.Scored)).to.be.revertedWithCustomError(registry, "ArticleNotFound");
      await expect(registry.connect(admin).setStatus(0, Status.Scored))
        .to.emit(registry, "ArticleStatusChanged").withArgs(0, Status.Registered, Status.Scored);
    });
  });

  describe("reputation and pause", function () {
    it("lets only the market change reputation of registered publishers", async function () {
      const { registry, admin, publisher, outsider } = await loadFixture(deploySystem);
      await expect(registry.connect(outsider).updateReputation(publisher.address, 10)).to.be.revertedWithCustomError(registry, "AccessControlUnauthorizedAccount");
      await registry.connect(admin).grantRole(await registry.MARKET_ROLE(), admin.address);
      await expect(registry.connect(admin).updateReputation(publisher.address, -20)).to.emit(registry, "ReputationUpdated").withArgs(publisher.address, -20, -20);
      await expect(registry.connect(admin).updateReputation(outsider.address, 10)).to.be.revertedWithCustomError(registry, "PublisherNotRegistered");
    });

    it("blocks new articles while paused; only the admin can pause", async function () {
      const { registry, admin, publisher, outsider } = await loadFixture(deploySystem);
      await expect(registry.connect(outsider).pause()).to.be.revertedWithCustomError(registry, "AccessControlUnauthorizedAccount");
      await registry.connect(admin).pause();
      await expect(registry.connect(publisher).registerArticle(contentHash("x"), "cid", "")).to.be.revertedWithCustomError(registry, "EnforcedPause");
      await registry.connect(admin).unpause();
      await expect(registry.connect(publisher).registerArticle(contentHash("x"), "cid", "")).to.emit(registry, "ArticleRegistered");
    });
  });
});
