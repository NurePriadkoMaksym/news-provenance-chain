import React from "react";
import { explorerTx } from "./lib/chain.js";
import { short } from "./lib/errors.js";

export const fmtTime = (ts) => new Date(Number(ts) * 1000).toLocaleString("uk-UA");

export function Hash({ value, n = 10 }) {
  if (!value) return null;
  return <code className="hash" title={value} onClick={() => navigator.clipboard?.writeText(value)}>{String(value).slice(0, n)}…{String(value).slice(-6)}</code>;
}

export function TxLink({ config, hash }) {
  const url = explorerTx(config, hash);
  return url ? <a href={url} target="_blank" rel="noreferrer"><Hash value={hash} /></a> : <Hash value={hash} />;
}

// API statuses (backend STATUSES) -> label and colour
const STATUS_VIEW = {
  Registered: ["Зареєстровано", "muted"], Scored: ["Оцінено моделлю", "info"], UnderReview: ["На перевірці", "muted"],
  ConfirmedCredible: ["Підтверджено: достовірна", "good"], ConfirmedFake: ["Підтверджено: фейк", "bad"], Unverified: ["Не підтверджено", "muted"],
};

export function Badge({ status }) {
  const [label, cls] = STATUS_VIEW[status] || [status, "muted"];
  return <span className={`badge ${cls}`}>{label}</span>;
}

// Gauge of P(fake). "Confidence" is the distance of the score from the undecided 50 % point, scaled to 0-100 %.
export function Gauge({ value }) {
  const verdict = value >= 50 ? "ймовірно недостовірна" : "ймовірно достовірна";
  const confidence = Math.round(Math.abs(value - 50) * 2);
  return (
    <div className="gauge">
      <div className="gauge-bar"><div className="gauge-fill" style={{ width: `${value}%`, background: value >= 50 ? "var(--bad)" : "var(--good)" }} /><div className="gauge-mid" /></div>
      <div className="gauge-text"><strong>{value}%</strong> ймовірність фейку · <strong>{verdict}</strong> · упевненість моделі {confidence}%</div>
    </div>
  );
}

export function Features({ features, explanation }) {
  if (!features?.length) return <p className="muted">Пояснення відсутнє.</p>;
  const max = Math.max(...features.map((f) => Math.abs(f.contribution)));
  const isShap = explanation?.unit?.startsWith("SHAP");
  return (
    <div className="features">
      {features.map((f) => (
        <div key={f.token} className="feature">
          <span className="feature-token" title={f.inText === false ? "слова немає в тексті: на оцінку вплинула його відсутність" : ""}>
            {f.token}{f.inText === false && <span className="muted small"> (відсутнє)</span>}
          </span>
          <div className="feature-track">
            <div className={`feature-bar ${f.direction}`} style={{ width: `${(Math.abs(f.contribution) / max) * 100}%` }} />
          </div>
          <span className="feature-val">{f.contribution > 0 ? "+" : ""}{f.contribution.toFixed(2)}</span>
        </div>
      ))}
      {isShap ? (
        <p className="muted small">
          Значення SHAP у log-odds (точний метод для лінійної моделі, фон — навчальна вибірка). Червоні слова підвищують оцінку «фейк»,
          сині знижують; базове значення {explanation.baseValue?.toFixed(2)} плюс сума всіх внесків дає рішення моделі.
          Це опис поведінки моделі, а не перевірка фактів.
        </p>
      ) : (
        <p className="muted small">Червоні слова підвищують оцінку «фейк», сині знижують. Внесок у log-odds логістичної регресії; це опис поведінки моделі, а не перевірка фактів.</p>
      )}
    </div>
  );
}

export function Integrity({ result }) {
  const names = {
    cid_digest: "CID відповідає цифровому відбитку в реєстрі", store_bytes: "Файл у сховищі відповідає своєму CID", text_hash: "Хеш тексту збігається з реєстром",
    score_input: "Оракул оцінював саме зареєстрований текст", explanation: "Пояснення відповідає запису в ланцюгу", model_hash: "Хеш моделі збігається з версією в ланцюгу",
  };
  return (
    <div className={`integrity ${result.ok ? "ok" : "fail"}`}>
      <strong>{result.ok ? "Цілісність підтверджена" : "Виявлено розбіжність: дані підмінено або пошкоджено"}</strong>
      <ul>
        {result.steps.map((s) => (
          <li key={s.name}><span className={s.ok === true ? "yes" : s.ok === false ? "no" : "na"}>{s.ok === true ? "✓" : s.ok === false ? "✗" : "–"}</span> <span title={s.detail}>{names[s.name] || s.name}</span></li>
        ))}
      </ul>
    </div>
  );
}

export function TxList({ txs, config, onClear }) {
  const [open, setOpen] = React.useState(true);
  if (!txs.length) return null;
  const label = { wallet: "Очікує підтвердження у гаманці…", pending: "Надіслано, чекаємо блок…", confirmed: "Підтверджено", failed: "Помилка" };
  return (
    <aside className="txlist" aria-live="polite">
      <div className="txlist-head"><strong>Транзакції ({txs.length})</strong><span><button className="link" onClick={() => setOpen(!open)}>{open ? "згорнути" : "показати"}</button>{" "}<button className="link" onClick={onClear}>очистити</button></span></div>
      {open && txs.map((t) => (
        <div key={t.id} className={`tx ${t.status}`}>
          <div>{t.label}</div>
          <div className="small">{label[t.status]}{t.block ? ` · блок ${t.block} · газ ${t.gas}` : ""}</div>
          {t.hash && <div className="small">хеш: <TxLink config={config} hash={t.hash} /></div>}
          {t.error && <div className="small err">{t.error}</div>}
        </div>
      ))}
    </aside>
  );
}

export const Address = ({ value }) => <code title={value}>{short(value)}</code>;
