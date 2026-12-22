import React, { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { Badge, Features, Gauge, Hash, Integrity, TxLink, fmtTime } from "../ui.jsx";

// Screen 1: the model's decision for one article: result, confidence, main factors, link to the transaction.
export default function Decision({ ctx, initialId }) {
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
        {list && !list.length && <p className="muted">Статей ще немає. Видавець може зареєструвати першу на вкладці «Публікація».</p>}
        <ul className="list">
          {list?.map((a) => (
            <li key={a.id} className={selected === a.id ? "active" : ""} onClick={() => setSelected(a.id)}>
              <div className="row"><strong>#{a.id}</strong><Badge status={a.status} /></div>
              <div className="small muted">{a.sourceUrl || "без URL"}</div>
              {a.scored && <div className="small">оцінка {a.fakeProbability}% · модель v{a.versionId}</div>}
            </li>
          ))}
        </ul>
      </section>
      <section>{selected == null ? <div className="card muted">Оберіть статтю зі списку.</div> : <Detail key={selected} id={selected} ctx={ctx} onChanged={load} />}</section>
    </div>
  );
}

function Detail({ id, ctx, onChanged }) {
  const [art, setArt] = useState(null);
  const [exp, setExp] = useState(null);
  const [text, setText] = useState(null);
  const [integrity, setIntegrity] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const a = await api.article(id);
      setArt(a);
      if (a.scored) setExp(await api.explanation(id).catch((e) => ({ error: e.message })));
      return a;
    } catch (e) { setError(e.message); }
  }, [id]);

  useEffect(() => {
    let timer;
    const poll = async () => {
      const a = await refresh();
      if (a && !a.scored) timer = setTimeout(poll, 3000); // the oracle answers asynchronously
      else onChanged?.();
    };
    poll();
    api.content(id).then((c) => setText(c.text)).catch((e) => setText({ error: e.message }));
    return () => clearTimeout(timer);
  }, [id]);

  async function verify() {
    setBusy(true); setError("");
    try { setIntegrity(await api.integrity(id)); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  if (error && !art) return <div className="card err">{error}</div>;
  if (!art) return <div className="card muted">Завантаження…</div>;
  return (
    <div className="stack">
      <div className="card">
        <div className="row"><h2>Стаття #{art.id}</h2><Badge status={art.status} /></div>
        {art.scored ? <Gauge value={art.fakeProbability} /> : <p className="waiting">Оракул ще не записав оцінку. Сторінка оновиться сама.</p>}
        <dl className="facts">
          <dt>Версія моделі</dt><dd>v{art.versionId ?? "—"}</dd>
          <dt>Хеш тексту</dt><dd><Hash value={art.contentHash} /></dd>
          <dt>Видавець</dt><dd><code>{art.publisher}</code></dd>
          <dt>Опубліковано</dt><dd>{fmtTime(art.publishedAt)}</dd>
          <dt>Транзакція реєстрації</dt><dd><TxLink config={ctx.config} hash={art.registerTx} /></dd>
          {art.scoreTx && <><dt>Транзакція оцінки</dt><dd><TxLink config={ctx.config} hash={art.scoreTx} /></dd></>}
          {art.explanationCID && <><dt>CID пояснення</dt><dd><Hash value={art.explanationCID} n={14} /></dd></>}
        </dl>
      </div>
      {art.scored && (
        <div className="card">
          <h3>Що вплинуло на рішення (SHAP)</h3>
          {exp?.error ? <p className="err">{exp.error}</p> : <Features features={exp?.features} explanation={exp} />}
        </div>
      )}
      <div className="card">
        <h3>Перевірка цілісності</h3>
        <p className="muted small">Сервер заново виводить усі ланки: CID, хеш тексту, вхід оракула, пояснення і хеш моделі, і порівнює їх із записами в ланцюгу.</p>
        <button onClick={verify} disabled={busy}>{busy ? "Перевірка…" : "Перевірити цілісність"}</button>
        {error && <p className="err">{error}</p>}
        {integrity && <Integrity result={integrity} />}
      </div>
      <div className="card">
        <h3>Текст статті</h3>
        {text?.error ? <p className="err">{text.error}</p> : <pre className="article">{text ?? "Завантаження…"}</pre>}
      </div>
    </div>
  );
}
