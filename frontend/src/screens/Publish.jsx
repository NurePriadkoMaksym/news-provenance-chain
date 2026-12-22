import React, { useState } from "react";
import { api, ApiError } from "../lib/api.js";
import { sendTx } from "../lib/chain.js";
import { Features, Gauge } from "../ui.jsx";

// Publisher screen: registration of the publisher, then upload -> preview -> registerArticle signed by the wallet.
export default function Publish({ ctx, onRegistered }) {
  const { chain, wallet, roles, track, refreshRoles } = ctx;
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [url, setUrl] = useState("");
  const [preview, setPreview] = useState(null);
  const [issues, setIssues] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);

  const fail = (e) => {
    if (e instanceof ApiError && e.issues.length) { setIssues(e.issues); setError(e.message); } else { setIssues([]); setError(e.message); }
  };

  async function registerPublisher() {
    setError(""); setBusy(true);
    try {
      const c = chain.registry.connect(wallet.signer);
      await sendTx(track, `Реєстрація видавця «${name}»`, () => c.registerPublisher(name.trim(), "ipfs://profile"));
      await refreshRoles();
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  async function check() {
    setError(""); setIssues([]); setPreview(null); setBusy(true);
    try { setPreview(await api.analyze(text)); } catch (e) { fail(e); } finally { setBusy(false); }
  }

  async function register() {
    setError(""); setIssues([]); setDone(null); setBusy(true);
    try {
      const up = await api.upload(text); // server validates the text, stores it and returns CID + hash
      const c = chain.registry.connect(wallet.signer);
      const receipt = await sendTx(track, "Реєстрація статті (registerArticle)", () => c.registerArticle(up.contentHash, up.cid, url.trim()));
      const ev = receipt.logs.map((l) => { try { return chain.registry.interface.parseLog(l); } catch { return null; } }).find((e) => e?.name === "ArticleRegistered");
      setDone({ id: Number(ev.args.articleId), cid: up.cid });
      setText(""); setPreview(null);
    } catch (e) { fail(e); } finally { setBusy(false); }
  }

  if (!wallet) return <div className="card">Підключіть гаманець, щоб публікувати статті.</div>;
  if (!roles?.publisher) {
    return (
      <div className="card narrow">
        <h2>Реєстрація видавця</h2>
        <p className="muted">Цей гаманець ще не зареєстрований як видавець. Реєстрація — одна транзакція; назва публікується в журналі подій.</p>
        <label>Назва видавця<input value={name} onChange={(e) => setName(e.target.value)} maxLength={64} placeholder="Наприклад, Kharkiv Daily" /></label>
        <button disabled={busy || !name.trim()} onClick={registerPublisher}>Зареєструвати видавця</button>
        {error && <p className="err">{error}</p>}
      </div>
    );
  }
  return (
    <div className="two-col">
      <section className="card">
        <h2>Нова стаття</h2>
        <label>Посилання на джерело (необов'язково)<input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" /></label>
        <label>Текст статті (англійською, щонайменше 200 символів)
          <textarea rows={14} value={text} onChange={(e) => { setText(e.target.value); setIssues([]); setError(""); }} placeholder="Вставте повний текст новини…" />
        </label>
        <div className="row">
          <button className="secondary" disabled={busy || !text.trim()} onClick={check}>Перевірити моделлю (без запису)</button>
          <button disabled={busy || !text.trim()} onClick={register}>Зареєструвати в ланцюгу</button>
        </div>
        {error && <div className="err"><p>{error}</p>{issues.length > 0 && <ul>{issues.map((i) => <li key={i.code}>{i.message}</li>)}</ul>}</div>}
        {done && (
          <div className="success">
            Статтю зареєстровано під номером <strong>#{done.id}</strong>. Оракул оцінить її за кілька секунд.
            <div><button className="link" onClick={() => onRegistered(done.id)}>Відкрити рішення моделі →</button></div>
          </div>
        )}
      </section>
      <section className="card">
        <h2>Попередній перегляд</h2>
        {!preview && <p className="muted">Це швидка перевірка без запису в ланцюг. Офіційну оцінку з версією моделі й хешем даних записує оракул після реєстрації.</p>}
        {preview && <><Gauge value={preview.fakeProbability} /><h3>Головні чинники</h3><Features features={preview.features} explanation={preview} />{preview.truncated && <p className="muted small">Модель прочитала лише перші 20 000 символів.</p>}</>}
      </section>
    </div>
  );
}
