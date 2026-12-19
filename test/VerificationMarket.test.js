const { expect } = require("chai");
const { ethers } = require("hardhat");
const { loadFixture, time } = require("@nomicfoundation/hardhat-network-helpers");
const { deploySystem, withArticle, scoredFake, scoredCredible, openRound, contestedRound, Status, Side, MIN_STAKE } = require("./fixtures");
const { contentHash } = require("../offchain/hash");

const eth = ethers.parseEther;

describe("VerificationMarket", function () {
  it("validates constructor parameters", async function () {
    const { registry, oracle, admin } = await loadFixture(deploySystem);
    const F = await ethers.getContractFactory("VerificationMarket");
    const r = await registry.getAddress();
    const o = await oracle.getAddress();
    await expect(F.deploy(ethers.ZeroAddress, r, o, 1, 3600)).to.be.revertedWithCustomError(F, "InvalidParameters");
    await expect(F.deploy(admin.address, ethers.ZeroAddress, o, 1, 3600)).to.be.revertedWithCustomError(F, "InvalidParameters");
    await expect(F.deploy(admin.address, r, ethers.ZeroAddress, 1, 3600)).to.be.revertedWithCustomError(F, "InvalidParameters");
    await expect(F.deploy(admin.address, r, o, 0, 3600)).to.be.revertedWithCustomError(F, "InvalidParameters");
    await expect(F.deploy(admin.address, r, o, 1, 59)).to.be.revertedWithCustomError(F, "InvalidParameters");
  });

  describe("openRound", function () {
    it("requires a model score", async function () {
      const { market } = await loadFixture(withArticle);
      await expect(market.openRound(0)).to.be.revertedWithCustomError(market, "ScoreNotAvailable").withArgs(0);
    });

    it("opens round 1, emits RoundOpened and moves the article to UnderReview", async function () {
      const { market, registry, verifierA } = await loadFixture(scoredFake);
      const tx = market.connect(verifierA).openRound(0);
      await expect(tx).to.emit(market, "RoundOpened");
      await expect(tx).to.emit(registry, "ArticleStatusChanged").withArgs(0, Status.Scored, Status.UnderReview);
      expect(await market.roundCount(0)).to.equal(1n);
      await expect(market.openRound(0)).to.be.revertedWithCustomError(market, "RoundAlreadyOpen").withArgs(0);
    });
  });

  describe("stake", function () {
    it("records the stake with weight equal to the amount for a new verifier", async function () {
      const { market, verifierA } = await loadFixture(openRound);
      await expect(market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.02") }))
        .to.emit(market, "Staked").withArgs(0, 1, verifierA.address, Side.Agree, eth("0.02"), eth("0.02"));
      const r = await market.getRound(0, 1);
      expect(r.agreePool).to.equal(eth("0.02"));
      expect(r.agreeWeight).to.equal(eth("0.02"));
      expect(r.agreeCount).to.equal(1n);
      const s = await market.getStake(0, 1, verifierA.address);
      expect(s.side).to.equal(BigInt(Side.Agree));
    });

    it("rejects a stake below the minimum, side None and a second stake", async function () {
      const { market, verifierA } = await loadFixture(openRound);
      await expect(market.connect(verifierA).stake(0, Side.Agree, { value: MIN_STAKE - 1n }))
        .to.be.revertedWithCustomError(market, "StakeTooSmall").withArgs(MIN_STAKE - 1n, MIN_STAKE);
      await expect(market.connect(verifierA).stake(0, Side.None, { value: MIN_STAKE })).to.be.revertedWithCustomError(market, "InvalidSide");
      await market.connect(verifierA).stake(0, Side.Agree, { value: MIN_STAKE });
      await expect(market.connect(verifierA).stake(0, Side.Disagree, { value: MIN_STAKE }))
        .to.be.revertedWithCustomError(market, "AlreadyStaked").withArgs(verifierA.address);
    });

    it("accepts a stake in the last second and rejects it at the deadline", async function () {
      const { market, verifierA, verifierB, deadline } = await loadFixture(openRound);
      await time.setNextBlockTimestamp(deadline - 1);
      await expect(market.connect(verifierA).stake(0, Side.Agree, { value: MIN_STAKE })).to.emit(market, "Staked");
      await time.setNextBlockTimestamp(deadline);
      await expect(market.connect(verifierB).stake(0, Side.Disagree, { value: MIN_STAKE }))
        .to.be.revertedWithCustomError(market, "VotingClosed").withArgs(deadline);
    });

    it("rejects a stake when there is no open round", async function () {
      const { market, verifierA } = await loadFixture(scoredFake);
      await expect(market.connect(verifierA).stake(0, Side.Agree, { value: MIN_STAKE }))
        .to.be.revertedWithCustomError(market, "RoundNotOpen").withArgs(0);
    });

    it("gives no advantage to splitting one stake across several new accounts", async function () {
      const { market, verifierA, verifierB, verifierC } = await loadFixture(openRound);
      await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.02") });
      await market.connect(verifierB).stake(0, Side.Disagree, { value: eth("0.01") });
      await market.connect(verifierC).stake(0, Side.Disagree, { value: eth("0.01") });
      const r = await market.getRound(0, 1);
      expect(r.agreeWeight).to.equal(r.disagreeWeight);
    });
  });

  describe("withdrawStake", function () {
    it("returns the stake while nobody has staked on the opposite side", async function () {
      const { market, verifierA } = await loadFixture(openRound);
      await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.02") });
      const tx = market.connect(verifierA).withdrawStake(0);
      await expect(tx).to.emit(market, "StakeWithdrawn").withArgs(0, 1, verifierA.address, eth("0.02"));
      await expect(tx).to.changeEtherBalance(verifierA, eth("0.02"));
      expect((await market.getRound(0, 1)).agreeCount).to.equal(0n);
    });

    it("refuses after the opposite side has staked, without a stake, and after the deadline", async function () {
      const { market, verifierA, verifierB, outsider, deadline } = await loadFixture(openRound);
      await market.connect(verifierB).stake(0, Side.Disagree, { value: eth("0.01") });
      await expect(market.connect(outsider).withdrawStake(0)).to.be.revertedWithCustomError(market, "NothingToClaim");
      await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.01") });
      await expect(market.connect(verifierB).withdrawStake(0)).to.be.revertedWithCustomError(market, "OppositeSideHasStakes");
      await time.increaseTo(deadline);
      await expect(market.connect(verifierB).withdrawStake(0)).to.be.revertedWithCustomError(market, "VotingClosed");
    });

    it("lets the Disagree side withdraw too", async function () {
      const { market, verifierB } = await loadFixture(openRound);
      await market.connect(verifierB).stake(0, Side.Disagree, { value: eth("0.01") });
      await expect(market.connect(verifierB).withdrawStake(0)).to.changeEtherBalance(verifierB, eth("0.01"));
    });
  });

  describe("finalize", function () {
    it("cannot finalize before the deadline or without a round", async function () {
      const { market, deadline } = await loadFixture(openRound);
      await expect(market.finalize(0)).to.be.revertedWithCustomError(market, "VotingNotFinished").withArgs(deadline);
      await expect(market.finalize(5)).to.be.revertedWithCustomError(market, "RoundNotOpen");
    });

    it("Agree wins with a 'fake' model score: article ConfirmedFake, publisher reputation -20", async function () {
      const { market, registry, publisher } = await loadFixture(contestedRound);
      const tx = market.finalize(0);
      await expect(tx).to.emit(market, "RoundFinalized").withArgs(0, 1, Side.Agree, false, eth("0.03"), eth("0.01"));
      await expect(tx).to.emit(registry, "ArticleStatusChanged").withArgs(0, Status.UnderReview, Status.ConfirmedFake);
      await expect(tx).to.emit(registry, "ReputationUpdated").withArgs(publisher.address, -20, -20);
      expect((await market.getRound(0, 1)).slashedPool).to.equal(eth("0.005"));
      await expect(market.finalize(0)).to.be.revertedWithCustomError(market, "RoundNotOpen");
    });

    it("Disagree wins with a 'fake' model score: article ConfirmedCredible, reputation +10", async function () {
      const { market, registry, publisher, verifierA, verifierB, deadline } = await loadFixture(openRound);
      await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.01") });
      await market.connect(verifierB).stake(0, Side.Disagree, { value: eth("0.05") });
      await time.increaseTo(deadline);
      await expect(market.finalize(0)).to.emit(registry, "ReputationUpdated").withArgs(publisher.address, 10, 10);
      expect((await registry.getArticle(0)).status).to.equal(Status.ConfirmedCredible);
    });

    it("Agree wins with a 'credible' model score: article ConfirmedCredible", async function () {
      const ctx = await loadFixture(scoredCredible);
      await ctx.market.openRound(0);
      await ctx.market.connect(ctx.verifierA).stake(0, Side.Agree, { value: eth("0.02") });
      await ctx.market.connect(ctx.verifierB).stake(0, Side.Disagree, { value: eth("0.01") });
      await time.increase(3 * 24 * 3600);
      await ctx.market.finalize(0);
      expect((await ctx.registry.getArticle(0)).status).to.equal(Status.ConfirmedCredible);
    });

    it("one-sided round ends Unverified, every stake is returned in full, and a new round can be opened", async function () {
      const { market, registry, verifierA, deadline } = await loadFixture(openRound);
      await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.02") });
      await time.increaseTo(deadline);
      await expect(market.finalize(0)).to.emit(registry, "ArticleStatusChanged").withArgs(0, Status.UnderReview, Status.Unverified);
      await expect(market.connect(verifierA).claimReward(0, 1)).to.changeEtherBalance(verifierA, eth("0.02"));
      await expect(market.openRound(0)).to.emit(market, "RoundOpened");
      expect(await market.roundCount(0)).to.equal(2n);
      expect((await registry.getArticle(0)).status).to.equal(Status.UnderReview);
    });

    it("a tie ends Unverified without changing reputation", async function () {
      const { market, registry, publisher, verifierA, verifierB, deadline } = await loadFixture(openRound);
      await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.01") });
      await market.connect(verifierB).stake(0, Side.Disagree, { value: eth("0.01") });
      await time.increaseTo(deadline);
      await expect(market.finalize(0)).to.not.emit(registry, "ReputationUpdated");
      expect((await registry.getArticle(0)).status).to.equal(Status.Unverified);
      expect((await registry.getPublisher(publisher.address)).reputation).to.equal(0n);
    });
  });

  describe("claimReward", function () {
    it("pays the winner stake plus the slashed share and the loser half of the stake", async function () {
      const { market, verifierA, verifierB } = await loadFixture(contestedRound);
      await market.finalize(0);
      await expect(market.connect(verifierA).claimReward(0, 1)).to.changeEtherBalance(verifierA, eth("0.035"));
      const loser = market.connect(verifierB).claimReward(0, 1);
      await expect(loser).to.emit(market, "StakeSlashed").withArgs(0, 1, verifierB.address, eth("0.005"));
      await expect(loser).to.changeEtherBalance(verifierB, eth("0.005"));
      expect(await ethers.provider.getBalance(await market.getAddress())).to.equal(0n);
      expect((await market.getStats(verifierA.address)).correct).to.equal(1n);
      expect((await market.getStats(verifierB.address)).wrong).to.equal(1n);
    });

    it("rejects claiming twice, without a stake, before finalization and for an unknown round", async function () {
      const { market, verifierA, outsider } = await loadFixture(contestedRound);
      await expect(market.connect(verifierA).claimReward(0, 1)).to.be.revertedWithCustomError(market, "RoundNotFinalized").withArgs(0, 1);
      await expect(market.connect(verifierA).claimReward(0, 2)).to.be.revertedWithCustomError(market, "RoundNotFound").withArgs(0, 2);
      await expect(market.connect(verifierA).claimReward(0, 0)).to.be.revertedWithCustomError(market, "RoundNotFound");
      await market.finalize(0);
      await market.connect(verifierA).claimReward(0, 1);
      await expect(market.connect(verifierA).claimReward(0, 1)).to.be.revertedWithCustomError(market, "AlreadyClaimed");
      await expect(market.connect(outsider).claimReward(0, 1)).to.be.revertedWithCustomError(market, "NothingToClaim");
    });

    it("reverts with TransferFailed if the verifier refuses ETH and keeps the claim open", async function () {
      const { market, verifierA, deadline } = await loadFixture(openRound);
      const rejector = await ethers.deployContract("RejectingVerifier");
      const m = await market.getAddress();
      await rejector.stake(m, 0, Side.Disagree, { value: eth("0.01") });
      await market.connect(verifierA).stake(0, Side.Agree, { value: eth("0.01") });
      await time.increaseTo(deadline);
      await market.finalize(0);
      await expect(rejector.claim(m, 0, 1)).to.be.revertedWithCustomError(market, "TransferFailed");
      expect((await market.getStake(0, 1, await rejector.getAddress())).claimed).to.equal(false);
    });

    it("keeps the market solvent with rounding: several winners and losers with odd amounts", async function () {
      const { market, registry, oracle, oracleSigner, publisher } = await loadFixture(deploySystem);
      const signers = (await ethers.getSigners()).slice(10, 17);
      const h = contentHash("rounding");
      await registry.connect(publisher).registerArticle(h, "cid", "");
      await oracle.connect(oracleSigner).submitScore(0, 70, 1, h, "cid");
      await market.openRound(0);
      const amounts = ["0.0010007", "0.0030003", "0.0020011", "0.0011113", "0.0017777", "0.0013331", "0.0029999"].map(eth);
      for (let i = 0; i < signers.length; i++) await market.connect(signers[i]).stake(0, i < 4 ? Side.Agree : Side.Disagree, { value: amounts[i] });
      await time.increase(3 * 24 * 3600);
      await market.finalize(0);
      let paid = 0n;
      for (const s of signers) {
        const before = await ethers.provider.getBalance(s.address);
        const receipt = await (await market.connect(s).claimReward(0, 1)).wait();
        paid += (await ethers.provider.getBalance(s.address)) - before + receipt.gasUsed * receipt.gasPrice;
      }
      const deposited = amounts.reduce((a, b) => a + b, 0n);
      const left = await ethers.provider.getBalance(await market.getAddress());
      expect(paid + left).to.equal(deposited);
      expect(left).to.be.lessThan(10n); // only rounding dust, never a deficit
    });
  });

  describe("reputation factor", function () {
    it("grows by 0.05 per correct vote, is capped at 2.0 and falls to the 0.5 floor", async function () {
      const { market, registry, oracle, oracleSigner, publisher, verifierA, verifierB } = await loadFixture(deploySystem);
      expect(await market.reputationFactor(verifierA.address)).to.equal(10000n);
      for (let i = 0; i < 21; i++) {
        const h = contentHash(`article ${i}`);
        await registry.connect(publisher).registerArticle(h, `cid${i}`, "");
        await oracle.connect(oracleSigner).submitScore(i, 90, 1, h, "expl");
        await market.openRound(i);
        await market.connect(verifierA).stake(i, Side.Agree, { value: eth("0.01") });
        await market.connect(verifierB).stake(i, Side.Disagree, { value: MIN_STAKE });
        await time.increase(3 * 24 * 3600);
        await market.finalize(i);
        await market.connect(verifierA).claimReward(i, 1);
        await market.connect(verifierB).claimReward(i, 1);
        if (i === 0) {
          expect(await market.reputationFactor(verifierA.address)).to.equal(10500n);
          expect(await market.reputationFactor(verifierB.address)).to.equal(9500n);
        }
      }
      expect(await market.reputationFactor(verifierA.address)).to.equal(20000n);
      expect(await market.reputationFactor(verifierB.address)).to.equal(5000n);
      const r = await market.getRound(20, 1);
      expect(r.agreeWeight).to.equal(eth("0.02")); // stake 0.01 x k 2.0
    });
  });

  describe("pause", function () {
    it("blocks new rounds and stakes but keeps finalize and claims available", async function () {
      const { market, admin, verifierA, verifierB, outsider } = await loadFixture(contestedRound);
      await expect(market.connect(outsider).pause()).to.be.revertedWithCustomError(market, "AccessControlUnauthorizedAccount");
      await market.connect(admin).pause();
      await expect(market.openRound(0)).to.be.revertedWithCustomError(market, "EnforcedPause");
      await expect(market.connect(verifierA).stake(0, Side.Agree, { value: MIN_STAKE })).to.be.revertedWithCustomError(market, "EnforcedPause");
      await expect(market.finalize(0)).to.emit(market, "RoundFinalized");
      await expect(market.connect(verifierB).claimReward(0, 1)).to.emit(market, "RewardClaimed");
      await market.connect(admin).unpause();
    });
  });
});
