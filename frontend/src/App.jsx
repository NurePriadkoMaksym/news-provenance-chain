import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./lib/api.js";
import { connectedChain, connectWallet, readRoles } from "./lib/chain.js";
import { decodeError, short } from "./lib/errors.js";
import { TxList } from "./ui.jsx";
import Decision from "./screens/Decision.jsx";
import Publish from "./screens/Publish.jsx";
import Audit from "./screens/Audit.jsx";
import Model from "./screens/Model.jsx";
import Review from "./screens/Review.jsx";

const TABS = [
  { id: "decision", label: "Рішення моделі" },
  { id: "review", label: "Перевірка рецензентом" },
  { id: "audit", label: "Аудит" },
  { id: "publish", label: "Публікація", role: "publisher" },
  { id: "model", label: "Модель", role: "modelAdmin" },
];

export default function App() {
  const [config, setConfig] = useState(null);
  const [fatal, setFatal] = useState("");
  const [wallet, setWallet] = useState(null);
  const [roles, setRoles] = useState(null);
  const [tab, setTab] = useState("decision");
  const [openId, setOpenId] = useState(null);
  const [txs, setTxs] = useState([]);
  const [connectError, setConnectError] = useState("");
  const [drift, setDrift] = useState(null);

  useEffect(() => { api.config().then(setConfig).catch((e) => setFatal(e.message)); }, []);
  // Drift alert (extra task): the backend compares the latest on-chain scores with the reference distribution (PSI).
  useEffect(() => {
    const check = () => api.drift().then(setDrift).catch(() => {});
    check();
    const t = setInterval(check, 30000);
    return () => clearInterval(t);
  }, []);
  const chain = useMemo(() => (config ? connectedChain(config) : null), [config]);
  const track = useCallback((u) => setTxs((list) => (list.some((t) => t.id === u.id) ? list.map((t) => (t.id === u.id ? { ...t, ...u } : t)) : [u, ...list])), []);
  const refreshRoles = useCallback(async () => { if (chain && wallet) setRoles(await readRoles(chain, wallet.address)); }, [chain, wallet]);
  useEffect(() => { refreshRoles().catch((e) => setConnectError(decodeError(e))); }, [refreshRoles]);

  useEffect(() => {
    if (!window.ethereum) return;
    const reload = () => { setWallet(null); setRoles(null); };
    window.ethereum.on?.("accountsChanged", reload);
    window.ethereum.on?.("chainChanged", reload);
    return () => { window.ethereum.removeListener?.("accountsChanged", reload); window.ethereum.removeListener?.("chainChanged", reload); };
  }, []);

  async function connect() {
    setConnectError("");
    try { setWallet(await connectWallet(config)); } catch (e) { setConnectError(decodeError(e)); }
  }

  if (fatal) return <div className="page"><div className="card err"><h2>Сервер недоступний</h2><p>{fatal}</p><p className="muted small">Перевірте, що запущені вузол Hardhat, контракти розгорнуті (deployments/localhost.json) і працює backend.</p></div></div>;
  if (!chain) return <div className="page"><div className="card muted">Завантаження…</div></div>;

  const roleLabels = roles ? [roles.admin && "адміністратор", roles.modelAdmin && "адмін моделі", roles.oracle && "оракул", roles.publisher && "видавець"].filter(Boolean) : [];
  const ctx = { config, chain, wallet, roles, track, refreshRoles };
  return (
    <div className="page">
      <header>
        <div><h1>Походження новин</h1><div className="muted small">мережа {config.chainId} · реєстр {short(config.addresses.ProvenanceRegistry)}</div></div>
        <div className="wallet">
          {wallet ? <><div><code>{short(wallet.address)}</code></div><div className="small muted">{roleLabels.length ? roleLabels.join(", ") : "читач (без ролей)"}</div></>
                  : <button onClick={connect}>Підключити гаманець</button>}
        </div>
      </header>
      {connectError && <div className="banner err">{connectError}</div>}
      {drift?.alert && (
        <div className="banner warn" role="alert">
          <strong>Сповіщення: виявлено дрейф даних.</strong> Розподіл останніх {drift.n} оцінок у ланцюгу відрізняється від еталонного
          (PSI = {drift.psi.toFixed(2)} &gt; {drift.threshold}; середня оцінка {Math.round(drift.meanCurrent * 100)}% проти {Math.round(drift.meanReference * 100)}%).
          Рішення моделі можуть бути ненадійними; деталі на вкладці «Модель».
        </div>
      )}
      <nav>
        {TABS.map((t) => (
          <button key={t.id} className={`tab ${tab === t.id ? "on" : ""}`} onClick={() => setTab(t.id)}>
            {t.label}{t.role && roles?.[t.role] && <span className="dot" title="доступно вашій ролі" />}
          </button>
        ))}
      </nav>
      <main>
        {tab === "decision" && <Decision ctx={ctx} initialId={openId} />}
        {tab === "review" && <Review ctx={ctx} initialId={openId} />}
        {tab === "audit" && <Audit ctx={ctx} onOpen={(id) => { setOpenId(id); setTab("decision"); }} />}
        {tab === "publish" && <Publish ctx={ctx} onRegistered={(id) => { setOpenId(id); setTab("decision"); }} />}
        {tab === "model" && <Model ctx={ctx} />}
      </main>
      <TxList txs={txs} config={config} onClear={() => setTxs([])} />
    </div>
  );
}
