const { expect } = require("chai");
const { ethers } = require("hardhat");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const { deploySystem, contestedRound, Status, Side } = require("./fixtures");
const { contentHash, cidDigest, normalize } = require("../offchain/hash");
const { LocalStore } = require("../offchain/store");
const { cidV1Raw } = require("../offchain/cid");

const eth = ethers.parseEther;
const TEXT = "Breaking: celebrity says vaccines contain microchips!!!\nNo sources were provided.";

describe("Integration: main scenario of the system", function () {
  it("publisher -> off-chain store -> oracle -> market -> verdict, reputation and payouts", async function () {
    const { registry, oracle, market, publisher, oracleSigner, verifierA, verifierB, reader } = await loadFixture(deploySystem);
    const store = new LocalStore(fs.mkdtempSync(path.join(os.tmpdir(), "offchain-")));

    // 1. publisher stores the text off-chain and registers the hash
    const cid = await store.put(TEXT);
    await registry.connect(publisher).registerArticle(contentHash(TEXT), cid, "https://example.org/microchips");

    // 2. the oracle reads the CID from the event, verifies the text and submits the score
    const [event] = await registry.queryFilter(registry.filters.ArticleRegistered());
    const fetched = (await store.get(event.args.contentCID)).toString("utf8");
    expect(contentHash(fetched)).to.equal(event.args.contentHash);
    const explanationCid = await store.put(JSON.stringify({ top: [["microchips", 0.31]] }));
    await oracle.connect(oracleSigner).submitScore(0, 93, 1, contentHash(fetched), explanationCid);

    // 3. verification market
    await market.connect(verifierA).openRound(0);
    await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.04") });
    await market.connect(verifierB).stake(0, Side.Disagree, { value: eth("0.02") });
    await time.increase(3 * 24 * 3600);
    await market.finalize(0);
    await market.connect(verifierA).claimReward(0, 1);
    await market.connect(verifierB).claimReward(0, 1);

    // 4. a reader checks provenance and the verdict without paying gas
    const [exists, who] = await registry.connect(reader).verifyProvenance(contentHash(TEXT));
    expect(exists).to.equal(true);
    expect(who).to.equal(publisher.address);
    expect((await registry.getArticle(0)).status).to.equal(Status.ConfirmedFake);
    expect((await registry.getPublisher(publisher.address)).reputation).to.equal(-20n);
    expect((await oracle.getScore(0)).inputHash).to.equal(contentHash(TEXT));
  });

  it("a confirmed article is final: the state machine rejects a new round through the market", async function () {
    const { market, registry, verifierA, verifierB, verifierC } = await loadFixture(contestedRound);
    await market.finalize(0);
    expect((await registry.getArticle(0)).status).to.equal(Status.ConfirmedFake);
    // a confirmed article is final: the registry rejects a new round
    await expect(market.connect(verifierC).openRound(0))
      .to.be.revertedWithCustomError(registry, "InvalidTransition").withArgs(0, Status.ConfirmedFake, Status.UnderReview);
    await market.connect(verifierA).claimReward(0, 1);
    await market.connect(verifierB).claimReward(0, 1);
  });

  it("oracle key compromise: admin pauses, replaces the key, existing scores stay untouched", async function () {
    const { registry, oracle, publisher, oracleSigner, admin, outsider } = await loadFixture(deploySystem);
    const h1 = contentHash("first");
    const h2 = contentHash("second");
    await registry.connect(publisher).registerArticle(h1, "c1", "");
    await registry.connect(publisher).registerArticle(h2, "c2", "");
    await oracle.connect(oracleSigner).submitScore(0, 40, 1, h1, "e1");
    await oracle.connect(admin).pause();
    await oracle.connect(admin).setOracle(outsider.address);
    await oracle.connect(admin).unpause();
    await expect(oracle.connect(oracleSigner).submitScore(1, 99, 1, h2, "e2")).to.be.revertedWithCustomError(oracle, "AccessControlUnauthorizedAccount");
    await oracle.connect(outsider).submitScore(1, 10, 1, h2, "e2");
    expect((await oracle.getScore(0)).fakeProbability).to.equal(40n);
  });

  it("integrity check: the genuine file passes, a substituted file fails", async function () {
    const { registry, publisher } = await loadFixture(deploySystem);
    const store = new LocalStore(fs.mkdtempSync(path.join(os.tmpdir(), "offchain-")));
    const cid = await store.put(TEXT);
    await registry.connect(publisher).registerArticle(contentHash(TEXT), cid, "");
    const onChain = await registry.getArticle(0);

    const genuine = await store.get(cid);
    expect(cidDigest(cid)).to.equal(onChain.cidDigest);
    expect(contentHash(genuine.toString("utf8"))).to.equal(onChain.contentHash);

    fs.writeFileSync(store.pathOf(cid), TEXT.replace("No sources", "Three sources"));
    const substituted = await store.get(cid);
    expect(contentHash(substituted.toString("utf8"))).to.not.equal(onChain.contentHash);
    expect(cidV1Raw(substituted)).to.not.equal(cid);
  });

  it("off-chain helpers: IPFS-compatible CID and stable normalization", async function () {
    expect(cidV1Raw(Buffer.alloc(0))).to.equal("bafkreihdwdcefgh4dqkjv67uzcmw7ojee6xedzdetojuzjevtenxquvyku");
    expect(normalize("  Hello \t world \r\n\r\n\r\n second line ")).to.equal("Hello world\n\nsecond line");
    expect(contentHash("Hello  world")).to.equal(contentHash("Hello world"));
    expect(contentHash("Hello world")).to.not.equal(contentHash("Hello world!"));
  });
});
