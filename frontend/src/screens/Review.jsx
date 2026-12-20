import React, { useCallback, useEffect, useState } from "react";
import { formatEther, parseEther } from "ethers";
import { api } from "../lib/api.js";
import { sendTx } from "../lib/chain.js";
import { Badge, Gauge, TxLink, fmtTime } from "../ui.jsx";

// Screen 5: the reviewer's decision. The model gives the first opinion; a verifier stakes ETH on "real" or "fake".
// The contract works with Agree / Disagree (relative to the model), so the buttons are mapped through the model verdict.
const AGREE = 1, DISAGREE = 2;
const eth = (wei) => Number(formatEther(wei)).toLocaleString("uk-UA", { maximumFractionDigits: 6 });

export default function Review({ ctx, initialId }) {
  const [list, setList] = useState(null);
  const [selected, setSelected] = useState(initialId ?? null);
  const [error, setError] = useState("");
  const load = useCallback(() => api.articles().then(setList).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (initialId != null) setSelected(initialId); }, [initialId]);

  return (
    <div className="two-col">
      <section className="card">
        <div className="row"><h2>Статті</h2><button className="secondary" onClick={load}>Оновити</button></div>
        {error && <p className="err">{error}</p>}
        {list && !list.length && <p className="muted">Статей ще немає.</p>}
        <ul className="list">
          {list?.map((a) => (
            <li key={a.id} className={selected === a.id ? "active" : ""} onClick={() => setSelected(a.id)}>
              <div className="row"><strong>#{a.id}</strong><Badge status={a.status} /></div>
              {a.scored ? <div className="small">модель: {a.fakeProbability}% фейк</div> : <div className="small muted">ще без оцінки моделі</div>}
            </li>
          ))}
        </ul>
      </section>
      <section>{selected == null ? <div className="card muted">Оберіть статтю зі списку.</div> : <Round key={selected} id={selected} ctx={ctx} onChanged={load} />}</section>
    </div>
  );
}

function Round({ id, ctx, onChanged }) {
  const { chain, wallet, track, config } = ctx;
  const [art, setArt] = useState(null);
  const [st, setSt] = useState(null);
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(Math.floor(Date.now() / 1000));

  const load = useCallback(async () => {
    try {
      const a = await api.article(id);
      setArt(a);
      const [rc, minStake, latest] = await Promise.all([chain.market.roundCount(id), chain.market.minStake(), chain.reader.getBlock("latest")]);
      const roundId = Number(rc);
      const s = { roundId, minStake, chainNow: Number(latest.timestamp) };
      if (roundId > 0) {
        s.round = await chain.market.getRound(id, roundId);
        if (wallet) s.mine = await chain.market.getStake(id, roundId, wallet.address);
      }
      if (wallet) {
        s.stats = await chain.market.getStats(wallet.address);
        s.k = Number(await chain.market.reputationFactor(wallet.address));
      }
      setSt(s);
      setAmount((v) => v || formatEther(minStake));
    } catch (e) { setError(e.message); }
  }, [id, chain, wallet]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { const t = setInterval(() => setNow(Math.floor(Date.now() / 1000)), 1000); return () => clearInterval(t); }, []);

  async function act(label, fn) {
    setBusy(true); setError("");
    try { await sendTx(track, label, fn); await load(); onChanged?.(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  const market = () => chain.market.connect(wallet.signer);

  if (error && !st) return <div className="card err">{error}</div>;
  if (!art || !st) return <div className="card muted">Завантаження…</div>;

  const { round, mine, roundId } = st;
  const modelSaysFake = art.scored && art.fakeProbability >= 50;
  const sideOf = (verdict) => ((verdict === "fake") === modelSaysFake ? AGREE : DISAGREE); // verdict -> Agree/Disagree
  const chainNow = Math.max(st.chainNow, now);
  const deadline = round ? Number(round.deadline) : 0;
  const hasRound = roundId > 0;
  const finalized = hasRound && round.finalized;
  const open = hasRound && !finalized;
  const votingOpen = open && chainNow < deadline;
  const canFinalize = open && chainNow >= deadline;
  const showOpen = wallet && art.scored && (!hasRound || (finalized && Number(round.outcome) === 0));
  const myPos = mine && mine.amount > 0n ? mine : null;
  const mySide = myPos ? (((Number(myPos.side) === AGREE) === modelSaysFake) ? "фейк" : "справжня") : null; // Agree with a "fake" model = fake
  const pool = (side) => (round ? (side === AGREE ? round.agreePool : round.disagreePool) : 0n);
  const weight = (side) => (round ? (side === AGREE ? round.agreeWeight : round.disagreeWeight) : 0n);
  const cnt = (side) => (round ? Number(side === AGREE ? round.agreeCount : round.disagreeCount) : 0);
  const fakeSide = sideOf("fake"), realSide = sideOf("real");
  const remaining = Math.max(0, deadline - chainNow);

  const outcomeText = () => {
    if (!finalized) return null;
    if (Number(round.outcome) === 0) return "Раунд завершено без рішення (одна сторона порожня або рівність ваг): статус «Не підтверджено», усі ставки повертаються повністю.";
    return `Раунд завершено: стаття ${round.articleCredible ? "підтверджена як достовірна" : "підтверджена як фейк"}. Програли втрачають 50% ставки, ця сума ділиться між переможцями пропорційно вазі.`;
  };

  async function skipTime() { // local development chain only: jump to the end of the voting period
    setBusy(true); setError("");
    try {
      await chain.reader.send("evm_increaseTime", [remaining + 5]);
      await chain.reader.send("evm_mine", []);
      await load();
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  return (
    <div className="stack">
      <div className="card">
        <div className="row"><h2>Перевірка статті #{art.id}</h2><Badge status={art.status} /></div>
        {art.scored ? <><p className="muted small">Перше рішення ухвалила модель (v{art.versionId}). Рецензент підтверджує його або спростовує, ставлячи ETH.</p><Gauge value={art.fakeProbability} /></>
                    : <p className="waiting">Модель ще не оцінила статтю: раунд перевірки відкрити не можна.</p>}
        {!wallet && <p className="muted">Підключіть гаманець, щоб відкривати раунди й голосувати.</p>}
      </div>

      {showOpen && (
        <div className="card">
          <h3>{finalized ? "Новий раунд" : "Раунд перевірки"}</h3>
          <p className="muted small">{finalized ? "Попередній раунд завершено. Можна відкрити наступний." : "Раунду ще немає. Відкрити його може будь-який гаманець; стаття перейде в статус «На перевірці»."}</p>
          <button disabled={busy} onClick={() => act("Відкриття раунду перевірки (openRound)", () => market().openRound(id))}>Відкрити раунд перевірки</button>
        </div>
      )}

      {hasRound && (
        <div className="card">
          <div className="row"><h3>Раунд #{roundId}</h3><span className="small muted">дедлайн: {fmtTime(deadline)}{votingOpen ? ` · залишилось ${Math.floor(remaining / 60)} хв ${remaining % 60} с` : ""}</span></div>
          <div className="sides">
            <div className="side real"><strong>Справжня</strong><div className="small">ставок: {cnt(realSide)} · {eth(pool(realSide))} ETH</div><div className="small muted">вага {eth(weight(realSide))}</div></div>
            <div className="side fake"><strong>Фейк</strong><div className="small">ставок: {cnt(fakeSide)} · {eth(pool(fakeSide))} ETH</div><div className="small muted">вага {eth(weight(fakeSide))}</div></div>
          </div>
          {myPos && <p className="small">Ваша ставка: <strong>{eth(myPos.amount)} ETH</strong> на «{mySide}», вага {eth(myPos.weight)}{myPos.claimed ? " · виплату отримано" : ""}.</p>}
          {stats(st)}

          {votingOpen && wallet && !myPos && (
            <>
              <label>Ставка, ETH (мінімум {eth(st.minStake)})<input value={amount} onChange={(e) => setAmount(e.target.value)} /></label>
              <p className="small muted">Ваш висновок: ця стаття справжня чи фейк? Модель вважає її {modelSaysFake ? "фейком" : "справжньою"}.</p>
              <div className="vote">
                <button className="real" disabled={busy} onClick={() => act("Голос: справжня (stake)", () => market().stake(id, realSide, { value: parseEther(amount || "0") }))}>Справжня {realSide === AGREE ? "(згоден з моделлю)" : "(не згоден з моделлю)"}</button>
                <button className="fake" disabled={busy} onClick={() => act("Голос: фейк (stake)", () => market().stake(id, fakeSide, { value: parseEther(amount || "0") }))}>Фейк {fakeSide === AGREE ? "(згоден з моделлю)" : "(не згоден з моделлю)"}</button>
              </div>
            </>
          )}
          {votingOpen && wallet && myPos && cnt(Number(myPos.side) === AGREE ? DISAGREE : AGREE) === 0 && (
            <button className="secondary" disabled={busy} onClick={() => act("Відкликання ставки (withdrawStake)", () => market().withdrawStake(id))}>Забрати ставку (поки немає протилежних)</button>
          )}
          {canFinalize && wallet && <div><button disabled={busy} onClick={() => act("Завершення раунду (finalize)", () => market().finalize(id))}>Завершити раунд</button><p className="small muted">Час голосування вийшов. Завершити може будь-хто.</p></div>}
          {finalized && <div className="success">{outcomeText()}</div>}
          {finalized && wallet && myPos && !myPos.claimed && <div style={{ marginTop: 10 }}><button disabled={busy} onClick={() => act("Отримання виплати (claimReward)", () => market().claimReward(id, roundId))}>Забрати виплату</button></div>}
          {config.chainId === 31337 && votingOpen && (
            <div className="devbox"><div className="small muted">Лише для локальної мережі (демонстрація): голосування триває кілька днів, тому тут можна перемотати годинник вузла до дедлайну.</div>
              <button className="secondary" disabled={busy} onClick={skipTime}>Перемотати час до дедлайну</button></div>
          )}
        </div>
      )}
      {error && <div className="card err">{error}</div>}
    </div>
  );
}

function stats(st) {
  if (!st.stats) return null;
  return <p className="small muted">Ваша репутація: правильних {Number(st.stats.correct)}, помилкових {Number(st.stats.wrong)} · коефіцієнт ваги {(st.k / 100).toFixed(0)}%.</p>;
}
