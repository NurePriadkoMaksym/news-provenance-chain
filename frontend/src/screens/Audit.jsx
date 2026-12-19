import React, { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { readAudit } from "../lib/chain.js";
import { Address, Hash, Integrity, TxLink, fmtTime } from "../ui.jsx";

// Screen 2: audit trail. Every row is read straight from the blockchain (ScoreSubmitted / ModelVersion* events),
// not from our server, so it can be checked against any other node.
export default function Audit({ ctx, onOpen }) {
  const { chain } = ctx;
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState("all");
  const [check, setCheck] = useState({});

  const load = () => { setError(""); readAudit(chain).then(setData).catch((e) => setError(`Не вдалося прочитати ланцюг: ${e.message}`)); };
  useEffect(load, [chain]);

  async function verify(id) {
    setCheck((c) => ({ ...c, [id]: { loading: true } }));
    try { const r = await api.integrity(id); setCheck((c) => ({ ...c, [id]: { res: r } })); } catch (e) { setCheck((c) => ({ ...c, [id]: { err: e.message } })); }
  }

  if (error) return <div className="card err">{error}</div>;
  if (!data) return <div className="card muted">Читаємо події з блокчейну…</div>;
  const rows = data.rows.filter((r) => version === "all" || r.versionId === Number(version));
  return (
    <div className="stack">
      <div className="card">
        <div className="row"><h2>Версії моделі в ланцюгу</h2><button className="secondary" onClick={load}>Оновити</button></div>
        <table>
          <thead><tr><th>Версія</th><th>Хеш файлу моделі (SHA-256)</th><th>Стан</th><th>Реєстрація</th><th>Оцінок</th></tr></thead>
          <tbody>
            {data.versions.map((v) => (
              <tr key={v.versionId}>
                <td>v{v.versionId}</td><td><Hash value={v.modelHash} n={14} /></td>
                <td>{v.active ? <span className="badge good">активна</span> : <span className="badge muted">вимкнена</span>}</td>
                <td><TxLink config={chain.config} hash={v.tx} /></td>
                <td>{data.rows.filter((r) => r.versionId === v.versionId).length}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted small">Щоб довести через рік, що рішення ухвалила саме ця версія: порівняйте SHA-256 файлу моделі з хешем тут і з хешем у пояснення рішення.</p>
      </div>
      <div className="card">
        <div className="row">
          <h2>Історія рішень</h2>
          <label className="inline">Версія моделі
            <select value={version} onChange={(e) => setVersion(e.target.value)}>
              <option value="all">усі</option>{data.versions.map((v) => <option key={v.versionId} value={v.versionId}>v{v.versionId}</option>)}
            </select>
          </label>
        </div>
        {!rows.length && <p className="muted">Рішень ще немає.</p>}
        {rows.length > 0 && (
          <table>
            <thead><tr><th>Стаття</th><th>Оцінка</th><th>Модель</th><th>Хеш вхідних даних</th><th>Оракул</th><th>Час</th><th>Транзакція</th><th></th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <React.Fragment key={r.tx}>
                  <tr>
                    <td><button className="link" onClick={() => onOpen(r.articleId)}>#{r.articleId}</button></td>
                    <td>{r.fakeProbability}%</td><td>v{r.versionId}</td><td><Hash value={r.inputHash} /></td>
                    <td><Address value={r.oracle} /></td><td>{fmtTime(r.timestamp)}</td><td><TxLink config={chain.config} hash={r.tx} /></td>
                    <td><button className="secondary small-btn" onClick={() => verify(r.articleId)}>Цілісність</button></td>
                  </tr>
                  {check[r.articleId] && (
                    <tr className="detail-row"><td colSpan={8}>
                      {check[r.articleId].loading && "Перевірка…"}{check[r.articleId].err && <span className="err">{check[r.articleId].err}</span>}
                      {check[r.articleId].res && <Integrity result={check[r.articleId].res} />}
                    </td></tr>
                  )}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
