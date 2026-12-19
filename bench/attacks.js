// ЛР 4, крок 6: практична перевірка атак на контракти (мережа Hardhat у процесі).
//   npx hardhat run bench/attacks.js            -> reports/lr4/raw/attacks_chain.json
// Кожна атака: сценарій, очікування, фактичний результат (blocked / succeeded), причина відмови, сліди в подіях.
const fs = require("fs");
const path = require("path");
const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-network-helpers");
const { contentHash } = require("../offchain/hash");

const CID = "bafkreieene4zrxm6x6lbvuhilbpzb5bmz767y3za3g2nafzvp5g4tuu4e4";
const results = [];

async function deploy() {
  const s = await ethers.getSigners();
  const [admin, oracleSigner, publisher, vA, vB, outsider] = s;
  const registry = await ethers.deployContract("ProvenanceRegistry", [admin.address]);
  const oracle = await ethers.deployContract("CredibilityOracle", [admin.address, await registry.getAddress(), oracleSigner.address, admin.address]);
  const market = await ethers.deployContract("VerificationMarket", [admin.address, await registry.getAddress(), await oracle.getAddress(), ethers.parseEther("0.001"), 3600]);
  await registry.grantRole(await registry.STATUS_ROLE(), await oracle.getAddress());
  await registry.grantRole(await registry.STATUS_ROLE(), await market.getAddress());
  await registry.grantRole(await registry.MARKET_ROLE(), await market.getAddress());
  await oracle.registerModelVersion(ethers.id("model-v1"), "ipfs://card");
  await registry.connect(publisher).registerPublisher("Kharkiv Daily", "ipfs://p");
  return { s, admin, oracleSigner, publisher, vA, vB, outsider, registry, oracle, market };
}

async function article(c, text, score) {
  const h = contentHash(text);
  const id = Number(await c.registry.articleCount());
  await c.registry.connect(c.publisher).registerArticle(h, CID, "https://example.org/x");
  if (score !== undefined) await c.oracle.connect(c.oracleSigner).submitScore(id, score, 1, h, CID);
  return { id, h };
}

async function attempt(fn) {
  try {
    const tx = await fn();
    const rc = await tx.wait();
    return { ok: true, gas: Number(rc.gasUsed), logs: rc.logs.length };
  } catch (e) {
    const msg = String(e.message || e);
    const m = msg.match(/custom error '(\w+)\(([^)]*)\)/) || msg.match(/reverted with reason string '([^']+)'/);
    return { ok: false, error: e.revert?.name || (m ? m[1] : msg.slice(0, 120)), args: m && m[2] ? m[2] : undefined };
  }
}

function record(r) {
  results.push(r);
  console.log(`[${r.outcome.toUpperCase().padEnd(9)}] ${r.id} ${r.name}: ${r.detail}`);
}

async function signScore(oracle, signer, v) {
  const domain = { name: "CredibilityOracle", version: "1", chainId: (await ethers.provider.getNetwork()).chainId, verifyingContract: await oracle.getAddress() };
  const types = { ScoreSubmission: [
    { name: "articleId", type: "uint256" }, { name: "fakeProbability", type: "uint8" }, { name: "versionId", type: "uint32" },
    { name: "inputHash", type: "bytes32" }, { name: "explanationDigest", type: "bytes32" }, { name: "deadline", type: "uint256" }] };
  return signer.signTypedData(domain, types, { ...v, explanationDigest: ethers.keccak256(ethers.toUtf8Bytes(v.explanationCID)) });
}

async function main() {
  // A1. Calls without a role
  {
    const c = await deploy();
    const a = await article(c, "A1 article text");
    const tries = {
      "CredibilityOracle.submitScore": () => c.oracle.connect(c.outsider).submitScore(a.id, 1, 1, a.h, CID),
      "CredibilityOracle.registerModelVersion": () => c.oracle.connect(c.outsider).registerModelVersion(ethers.id("evil"), "x"),
      "CredibilityOracle.setOracle": () => c.oracle.connect(c.outsider).setOracle(c.outsider.address),
      "ProvenanceRegistry.setStatus": () => c.registry.connect(c.outsider).setStatus(a.id, 4),
      "ProvenanceRegistry.updateReputation": () => c.registry.connect(c.outsider).updateReputation(c.publisher.address, 1000),
      "ProvenanceRegistry.pause": () => c.registry.connect(c.outsider).pause(),
      "VerificationMarket.pause": () => c.market.connect(c.outsider).pause(),
      "ProvenanceRegistry.grantRole(ORACLE)": async () => c.registry.connect(c.outsider).grantRole(await c.registry.STATUS_ROLE(), c.outsider.address),
      "ProvenanceRegistry.registerArticle (unregistered publisher)": () => c.registry.connect(c.outsider).registerArticle(contentHash("x"), CID, "")
    };
    const rows = {};
    for (const [k, f] of Object.entries(tries)) rows[k] = await attempt(f);
    const passed = Object.values(rows).filter(r => r.ok).length;
    record({ id: "A1", name: "Виклик привілейованих функцій без ролі", component: "контракти", stride: "Elevation of privilege",
      outcome: passed === 0 ? "blocked" : "succeeded", detail: `${Object.keys(rows).length - passed}/${Object.keys(rows).length} викликів відхилено`, calls: rows });
  }
  // A2. Fake oracle: forged / foreign signatures for submitScoreSigned
  {
    const c = await deploy();
    const a = await article(c, "A2 article text");
    const deadline = (await time.latest()) + 600;
    const base = { articleId: a.id, fakeProbability: 90, versionId: 1, inputHash: a.h, explanationCID: "bafkreiexpl", deadline };
    const foreign = await signScore(c.oracle, c.outsider, base);
    const r1 = await attempt(() => c.oracle.connect(c.outsider).submitScoreSigned(a.id, 90, 1, a.h, "bafkreiexpl", deadline, foreign));
    const genuine = await signScore(c.oracle, c.oracleSigner, { ...base, fakeProbability: 20 });
    const r2 = await attempt(() => c.oracle.connect(c.outsider).submitScoreSigned(a.id, 95, 1, a.h, "bafkreiexpl", deadline, genuine)); // tampered score
    const r3 = await attempt(() => c.oracle.connect(c.oracleSigner).submitScore(a.id, 90, 1, contentHash("other text the oracle never saw"), "bafkreiexpl")); // wrong input
    const r4 = await attempt(() => c.oracle.connect(c.oracleSigner).submitScore(a.id, 90, 7, a.h, "bafkreiexpl")); // unknown model version
    const r5 = await attempt(() => c.oracle.connect(c.oracleSigner).submitScore(a.id, 150, 1, a.h, "bafkreiexpl")); // out of range
    const ok = [r1, r2, r3, r4, r5].filter(r => r.ok).length;
    record({ id: "A2", name: "Підроблений оракул і підроблені оцінки", component: "оракул/CredibilityOracle", stride: "Spoofing, Tampering",
      outcome: ok === 0 ? "blocked" : "succeeded", detail: `чужий підпис: ${r1.error}; змінена оцінка під справжнім підписом: ${r2.error}; інший хеш входу: ${r3.error}; невідома версія моделі: ${r4.error}; оцінка 150: ${r5.error}`,
      calls: { foreignSigner: r1, tamperedScore: r2, wrongInputHash: r3, unknownVersion: r4, outOfRange: r5 } });
  }
  // A3. Replay: resend a result / a signature
  {
    const c = await deploy();
    const a = await article(c, "A3 article text");
    const b = await article(c, "A3 second article");
    const deadline = (await time.latest()) + 600;
    const v = { articleId: a.id, fakeProbability: 30, versionId: 1, inputHash: a.h, explanationCID: "bafkreiexpl", deadline };
    const sig = await signScore(c.oracle, c.oracleSigner, v);
    const first = await attempt(() => c.oracle.connect(c.outsider).submitScoreSigned(a.id, 30, 1, a.h, "bafkreiexpl", deadline, sig));
    const replaySame = await attempt(() => c.oracle.connect(c.outsider).submitScoreSigned(a.id, 30, 1, a.h, "bafkreiexpl", deadline, sig));
    const replayDirect = await attempt(() => c.oracle.connect(c.oracleSigner).submitScore(a.id, 99, 1, a.h, "bafkreiexpl"));
    const replayOther = await attempt(() => c.oracle.connect(c.outsider).submitScoreSigned(b.id, 30, 1, a.h, "bafkreiexpl", deadline, sig));
    await time.increase(700);
    const sigB = await signScore(c.oracle, c.oracleSigner, { ...v, articleId: b.id, inputHash: b.h, deadline: deadline });
    const expired = await attempt(() => c.oracle.connect(c.outsider).submitScoreSigned(b.id, 30, 1, b.h, "bafkreiexpl", deadline, sigB));
    const dupArticle = await attempt(() => c.registry.connect(c.publisher).registerArticle(a.h, CID, "again"));
    const ok = [replaySame, replayDirect, replayOther, expired, dupArticle].filter(r => r.ok).length;
    record({ id: "A3", name: "Повторна відправка результату і підпису", component: "CredibilityOracle/ProvenanceRegistry", stride: "Tampering, Repudiation",
      outcome: first.ok && ok === 0 ? "blocked" : "succeeded",
      detail: `той самий підпис: ${replaySame.error}; повтор submitScore: ${replayDirect.error}; підпис на іншу статтю: ${replayOther.error}; прострочений: ${expired.error}; повторна реєстрація хешу: ${dupArticle.error}`,
      calls: { first, replaySame, replayDirect, replayOther, expired, dupArticle } });
  }
  // A4. Re-entrancy on claimReward / withdrawStake
  {
    const c = await deploy();
    const a = await article(c, "A4 article text", 80);
    const attacker = await ethers.deployContract("ReentrantVerifier", [await c.market.getAddress()]);
    await c.market.openRound(a.id);
    await attacker.stake(a.id, 1, { value: ethers.parseEther("0.002") });
    await c.market.connect(c.vB).stake(a.id, 2, { value: ethers.parseEther("0.001") });
    await time.increase(3601);
    await c.market.finalize(a.id);
    const balBefore = await ethers.provider.getBalance(await c.market.getAddress());
    const claim = await attempt(() => attacker.attackClaim(a.id, 1));
    const second = await attempt(() => attacker.attackClaim(a.id, 1));
    const balAfter = await ethers.provider.getBalance(await c.market.getAddress());
    const paid = balBefore - balAfter;
    const expected = ethers.parseEther("0.002") + ethers.parseEther("0.0005"); // own stake + slashed half of the loser pool
    // withdrawStake variant
    const b = await article(c, "A4 second", 80);
    await c.market.openRound(b.id);
    await attacker.stake(b.id, 1, { value: ethers.parseEther("0.001") });
    const w = await attempt(() => attacker.attackWithdraw(b.id));
    record({ id: "A4", name: "Повторне входження у виплату", component: "VerificationMarket", stride: "Tampering, Elevation of privilege",
      outcome: !(await attacker.reentrySucceeded()) && paid <= expected ? "blocked" : "succeeded",
      detail: `спроб повторного входу ${await attacker.reentryAttempts()}, успішних: ${await attacker.reentrySucceeded()}; виплачено ${ethers.formatEther(paid)} ETH (очікувано ${ethers.formatEther(expected)}); друга спроба: ${second.error}`,
      calls: { claim, second, withdraw: w, paidWei: paid.toString(), expectedWei: expected.toString() } });
  }
  // A5. Privileged insider (DEFAULT_ADMIN_ROLE) tries to change history
  {
    const c = await deploy();
    const a = await article(c, "A5 article text", 85);
    await c.market.openRound(a.id);
    const tries = {};
    // (1) overwrite the score: admin grants itself ORACLE_ROLE and resubmits
    await c.oracle.grantRole(await c.oracle.ORACLE_ROLE(), c.admin.address);
    tries.overwriteScore = await attempt(() => c.oracle.connect(c.admin).submitScore(a.id, 5, 1, a.h, CID));
    // (2) change the verdict bypassing the market: admin grants itself STATUS_ROLE
    await c.registry.grantRole(await c.registry.STATUS_ROLE(), c.admin.address);
    const rcGrant = await (await c.registry.grantRole(await c.registry.MARKET_ROLE(), c.admin.address)).wait();
    tries.forceVerdict = await attempt(() => c.registry.connect(c.admin).setStatus(a.id, 4)); // UnderReview -> ConfirmedCredible
    tries.reputation = await attempt(() => c.registry.connect(c.admin).updateReputation(c.publisher.address, 500));
    // (3) rewind the verdict: ConfirmedCredible -> UnderReview is not an allowed transition
    tries.rewindVerdict = await attempt(() => c.registry.connect(c.admin).setStatus(a.id, 3));
    // (4) change the content hash / publisher / time: there is no such function in the ABI
    const fnNames = c.registry.interface.fragments.filter(f => f.type === "function").map(f => f.name);
    tries.editArticleFunctionExists = { ok: fnNames.some(n => /edit|update(Article|Hash)|set(Hash|Publisher|Time)/.test(n)), functions: fnNames };
    const events = (await c.registry.queryFilter(c.registry.filters.RoleGranted())).map(e => ({ role: e.args.role, account: e.args.account }));
    const succeeded = ["forceVerdict", "reputation"].filter(k => tries[k].ok);
    record({ id: "A5", name: "Зловживання адміністратора (інсайдер)", component: "ProvenanceRegistry/ролі", stride: "Tampering, Repudiation",
      outcome: succeeded.length ? "partially" : "blocked",
      detail: `переписати оцінку: ${tries.overwriteScore.error}; відкотити вердикт: ${tries.rewindVerdict.error}; змінити хеш/автора/час: функції немає. ` +
        `АЛЕ: адміністратор видав собі STATUS_ROLE/MARKET_ROLE і встановив вердикт (${tries.forceVerdict.ok}) та репутацію (${tries.reputation.ok}) — це видно в подіях RoleGranted (${events.length}) і ArticleStatusChanged`,
      calls: tries, roleGrantedEvents: events.length });
  }
  // A6. Sybil: one stake split across 10 fresh accounts vs one account
  {
    const c = await deploy();
    const a = await article(c, "A6 article text", 70);
    await c.market.openRound(a.id);
    const sybils = c.s.slice(6, 16);
    for (const s of sybils) await c.market.connect(s).stake(a.id, 2, { value: ethers.parseEther("0.001") });
    await c.market.connect(c.vA).stake(a.id, 1, { value: ethers.parseEther("0.010") });
    const r = await c.market.getRound(a.id, 1);
    record({ id: "A6", name: "Атака Сивіли (10 акаунтів замість одного)", component: "VerificationMarket", stride: "Spoofing",
      outcome: r.agreeWeight >= r.disagreeWeight ? "blocked" : "succeeded",
      detail: `вага 10 акаунтів по 0,001 ETH = ${ethers.formatEther(r.disagreeWeight)}, одного акаунта 0,01 ETH = ${ethers.formatEther(r.agreeWeight)}: розбиття не дає переваги (лише витрати на газ: 10 ставок замість однієї)`,
      weights: { sybil: r.disagreeWeight.toString(), single: r.agreeWeight.toString() } });
  }
  // A7. Whale + front-running: stakes are public before the deadline
  {
    const c = await deploy();
    const a = await article(c, "A7 article text", 70);
    await c.market.openRound(a.id);
    for (const s of c.s.slice(6, 11)) await c.market.connect(s).stake(a.id, 1, { value: ethers.parseEther("0.004") }); // honest majority by count, 0.02 ETH
    const seen = await c.market.getRound(a.id, 1); // the attacker reads the pools (or the mempool)
    const need = seen.agreeWeight + 1n;
    const st = await attempt(() => c.market.connect(c.outsider).stake(a.id, 2, { value: need }));
    await time.increase(3601);
    await c.market.finalize(a.id);
    const r = await c.market.getRound(a.id, 1);
    record({ id: "A7", name: "Кит + випередження (ставка після перегляду пулів)", component: "VerificationMarket", stride: "Tampering (економічна)",
      outcome: Number(r.outcome) === 2 ? "succeeded" : "blocked",
      detail: `атакувальник побачив пул 0,02 ETH і поставив ${ethers.formatEther(need)} ETH проти 5 чесних учасників — вердикт визначила одна ставка (outcome=${r.outcome}). Прийнятий ризик прототипу; захист — commit-reveal, ліміт частки ставки`,
      calls: { stake: st } });
  }
  // A8. Near-duplicate: claim someone else's article by changing one character
  {
    const c = await deploy();
    const text = "Original reporting by Kharkiv Daily about the bridge inspection.";
    await article(c, text);
    await c.registry.connect(c.outsider).registerPublisher("Copycat", "ipfs://c");
    const same = await attempt(() => c.registry.connect(c.outsider).registerArticle(contentHash(text), CID, "copy"));
    const ws = await attempt(() => c.registry.connect(c.outsider).registerArticle(contentHash(text + "  \n"), CID, "copy")); // whitespace only
    const oneChar = await attempt(() => c.registry.connect(c.outsider).registerArticle(contentHash(text.replace("bridge", "bridges")), CID, "copy"));
    record({ id: "A8", name: "Привласнення чужої статті (копія / копія зі зміною 1 символу)", component: "ProvenanceRegistry", stride: "Spoofing, Repudiation",
      outcome: !same.ok && !ws.ok && oneChar.ok ? "partially" : (oneChar.ok ? "succeeded" : "blocked"),
      detail: `точна копія: ${same.error}; копія з іншими пробілами: ${ws.error} (нормалізація); зміна одного символу: прийнято — хеш інший. Пріоритет доводиться часом блоку оригіналу`,
      calls: { exact: same, whitespace: ws, oneChar } });
  }
  // A9. Pause as a kill switch must not freeze funds
  {
    const c = await deploy();
    const a = await article(c, "A9 article text", 80);
    await c.market.openRound(a.id);
    await c.market.connect(c.vA).stake(a.id, 1, { value: ethers.parseEther("0.002") });
    await c.market.connect(c.vB).stake(a.id, 2, { value: ethers.parseEther("0.001") });
    await time.increase(3601);
    await c.market.pause();
    await c.registry.pause();
    const fin = await attempt(() => c.market.finalize(a.id));
    const claim = await attempt(() => c.market.connect(c.vA).claimReward(a.id, 1));
    const newStake = await attempt(() => c.market.connect(c.vA).stake(a.id, 1, { value: ethers.parseEther("0.001") }));
    const newArticle = await attempt(() => c.registry.connect(c.publisher).registerArticle(contentHash("during pause"), CID, ""));
    record({ id: "A9", name: "Пауза не заморожує кошти учасників", component: "VerificationMarket", stride: "Denial of service",
      outcome: fin.ok && claim.ok && !newStake.ok && !newArticle.ok ? "blocked" : "succeeded",
      detail: `під паузою: finalize ${fin.ok ? "OK" : fin.error}, claimReward ${claim.ok ? "OK" : claim.error}, нова ставка ${newStake.error}, нова стаття ${newArticle.error}`,
      calls: { fin, claim, newStake, newArticle } });
  }
  const file = path.join(__dirname, "..", "reports", "lr4", "raw", "attacks_chain.json");
  fs.writeFileSync(file, JSON.stringify(results, (k, v) => (typeof v === "bigint" ? v.toString() : v), 2));
  console.log(`saved ${file}`);
}

main().catch(e => { console.error(e); process.exitCode = 1; });
