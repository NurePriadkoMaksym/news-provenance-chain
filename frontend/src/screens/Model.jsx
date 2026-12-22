import React, { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { sendTx } from "../lib/chain.js";
import { Hash } from "../ui.jsx";

// Model administrator screen: versions with verified cards, comparison table, deactivation (MODEL_ADMIN_ROLE).
// The screen is shown to every connected wallet on purpose: a wallet without the role gets the contract's own refusal,
// which is the negative scenario of the lab.
export default function Model({ ctx }) {
  const { chain, wallet, roles, track } = ctx;
  const [versions, setVersions] = useState(null);
  const [metrics, setMetrics] = useState(null);
  const [drift, setDrift] = useState(null);
  const [error, setError] = useState("");
  const load = () => {
    api.modelVersions().then(setVersions).catch((e) => setError(e.message));
    api.modelMetrics().then(setMetrics).catch(() => {});
    api.drift().then(setDrift).catch((e) => setDrift({ error: e.message }));
  };
  useEffect(load, []);

  async function deactivate(v) {
    setError("");
    try {
      const c = chain.oracle.connect(wallet.signer);
      await sendTx(track, `Вимкнення версії моделі v${v}`, () => c.deactivateModelVersion(v));
      load();
    } catch (e) { setError(e.message); }
  }

  return (
    <div className="stack">
      <DriftCard drift={drift} />
      <div className="card">
        <h2>Версії моделі</h2>
        {!roles?.modelAdmin && <p className="muted small">Цей гаманець не має ролі адміністратора моделі: кнопка нижче покаже відмову контракту.</p>}
        {error && <p className="err">{error}</p>}
        <table>
          <thead><tr><th>Версія</th><th>Хеш моделі</th><th>Картка</th><th>Стан</th><th></th></tr></thead>
          <tbody>
            {versions?.map((v) => (
              <tr key={v.versionId}>
                <td>v{v.versionId}{v.isLocalModel && <span className="badge info">на сервері</span>}</td>
                <td><Hash value={v.modelHash} n={14} /></td>
                <td>{v.cardVerified === true ? <span className="badge good">підтверджена</span> : v.cardVerified === false ? <span className="badge bad">не збігається</span> : "—"}
                  {v.card && <div className="small muted">{v.card.name}, F1 {v.card.test?.f1}, LIAR AUC {v.card.liarRocAuc}</div>}</td>
                <td>{v.active ? <span className="badge good">активна</span> : <span className="badge muted">вимкнена</span>}</td>
                <td>{v.active && <button className="danger" disabled={!wallet} onClick={() => deactivate(v.versionId)}>Вимкнути</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {metrics && (
        <div className="card">
          <h2>Порівняння моделей (тест)</h2>
          <table>
            <thead><tr><th>Модель</th><th>Precision</th><th>Recall</th><th>F1</th><th>PR-AUC</th><th>LIAR ROC-AUC</th></tr></thead>
            <tbody>
              {metrics.models.map((m) => (
                <tr key={m.family} className={m.family === metrics.production ? "active-row" : ""}>
                  <td>{m.model}{m.family === metrics.production && <span className="badge info">робоча</span>}</td>
                  <td>{m.precision.toFixed(3)}</td><td>{m.recall.toFixed(3)}</td><td>{m.f1.toFixed(3)}</td><td>{m.pr_auc.toFixed(3)}</td>
                  <td>{metrics.liar ? metrics.liar.models[m.family].roc_auc.toFixed(3) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">ROC-AUC ≈ 0,5 на LIAR означає, що на коротких твердженнях модель не краща за випадковий вибір. Дивіться картку моделі.</p>
        </div>
      )}
    </div>
  );
}

// Data drift monitor: PSI of the latest on-chain scores against the held-out reference (GET /api/model/drift).
function DriftCard({ drift }) {
  if (!drift) return null;
  if (drift.error) return <div className="card"><h2>Дрейф даних</h2><p className="err">{drift.error}</p></div>;
  const label = { ok: "стабільно", alert: "сповіщення", insufficient: "замало даних" }[drift.status];
  return (
    <div className="card">
      <div className="row"><h2>Дрейф даних</h2><span className={`badge ${drift.alert ? "bad" : "info"}`}>{label}</span></div>
      <dl className="facts">
        <dt>PSI оцінок</dt><dd>{drift.psi == null ? "—" : drift.psi.toFixed(3)} (поріг сповіщення {drift.threshold})</dd>
        <dt>Порівняно оцінок</dt><dd>{drift.n} останніх із ланцюга (мінімум {drift.minN})</dd>
        <dt>Середня оцінка</dt><dd>{drift.meanCurrent == null ? "—" : `${Math.round(drift.meanCurrent * 100)}%`} проти {Math.round(drift.meanReference * 100)}% в еталоні</dd>
      </dl>
      <p className="muted small">Еталон — оцінки моделі на відкладеній половині тестової вибірки, яку модель не бачила. PSI &lt; 0,1 — стабільно, понад 0,25 — сповіщення всім користувачам.</p>
    </div>
  );
}
