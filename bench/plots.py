"""ЛР 4: усі графіки розділу результатів із сирих даних reports/lr4/raw -> reports/lr4/fig/*.png

    python bench/plots.py
"""
import json
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "reports" / "lr4" / "raw"
FIG = ROOT / "reports" / "lr4" / "fig"
FIG.mkdir(parents=True, exist_ok=True)
# validated categorical palette (fixed order), text inks, recessive grid
C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
GRAY = "#8a8a8a"
plt.rcParams.update({"figure.dpi": 150, "savefig.dpi": 150, "font.size": 9, "axes.titlesize": 10, "axes.grid": True, "grid.alpha": 0.25,
                     "grid.color": "#999999", "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#666666",
                     "text.color": "#191919", "axes.labelcolor": "#191919", "xtick.color": "#666666", "ytick.color": "#666666",
                     "lines.linewidth": 2, "lines.markersize": 6, "legend.frameon": False})


def j(name):
    p = RAW / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def save(fig, name):
    fig.tight_layout()
    fig.savefig(FIG / name, bbox_inches="tight")
    plt.close(fig)
    print("fig", name)


def mean_sd(rows, key):
    a = np.array([r[key] for r in rows], dtype=float)
    return a.mean(), a.std(ddof=1) if len(a) > 1 else 0.0


# 1. confirmation latency distribution
def fig_latency():
    groups, labels = [], []
    for lab, name in (("Hardhat\n(automine)", "latency_local-automine.json"), ("Hardhat\n(блок 12 с)", "latency_local-12s.json"), ("Sepolia\n(реальні tx)", "latency_sepolia.json")):
        d = j(name)
        if d:
            groups.append([max(1e-3, r["ms"] / 1000) for r in d["rows"] if r["op"] != "verifyProvenance(view)"])
            labels.append(lab + f"\nn={len(groups[-1])}")
    pub = j("public_networks.json")
    if pub:
        for lab, key in (("Sepolia\n(модель)*", "sepolia"), ("Arbitrum\nSepolia*", "arbitrum-sepolia"), ("Base\nSepolia*", "base-sepolia")):
            n = pub["networks"].get(key, {})
            if "sim_latency_sample" in n:
                groups.append([max(1e-3, x) for x in n["sim_latency_sample"]])
                labels.append(lab + f"\n{len(n['intervals_s'])+1} блоків")
    fig, ax = plt.subplots(figsize=(8, 3.8))
    bp = ax.boxplot(groups, tick_labels=labels, showfliers=True, patch_artist=True, widths=0.5, medianprops={"color": "#191919"},
                    flierprops={"markersize": 3, "markerfacecolor": GRAY, "markeredgecolor": GRAY})
    for i, b in enumerate(bp["boxes"]):
        b.set_facecolor(C[i % len(C)])
        b.set_alpha(0.6)
    for i, g in enumerate(groups):
        m = np.median(g)
        ax.text(i + 1.27, m, f"{m * 1000:.1f} мс" if m < 1 else f"{m:.2f} с", va="center", ha="left", fontsize=7)
    ax.set_yscale("log")
    ax.set_ylim(1e-3, 60)
    ax.set_ylabel("Затримка підтвердження, с (лог.)")
    ax.set_title("Затримка від надсилання транзакції до квитанції (1 підтвердження)")
    ax.text(0.99, -0.32, "* модель за реальними інтервалами блоків із публічного RPC (транзакції не надсилались; для Sepolia поруч — реальні транзакції)", transform=ax.transAxes, ha="right", fontsize=7, color="#666666")
    save(fig, "01_latency_distribution.png")


# 2. gas vs input size
def fig_gas_size():
    d = j("gas_scaling.json")
    fig, ax = plt.subplots(figsize=(7, 3.8))
    for (key, lab), col in zip((("registerArticle_vs_url", "registerArticle: довжина sourceUrl"), ("registerArticle_vs_cid", "registerArticle: довжина contentCID"),
                                ("submitScore_vs_cid", "submitScore: довжина explanationCID")), C):
        rows = d[key]
        x = np.array([r["bytes"] for r in rows])
        y = np.array([r["values"][-1] for r in rows])  # warm value (first call of a fresh contract pays a 0->1 counter SSTORE)
        k, b = np.polyfit(x, y, 1)
        ax.plot(x, y / 1000, "o-", color=col, label=f"{lab}: {k:.1f} газу/байт")
    ax.set_xlabel("Розмір рядка, байт")
    ax.set_ylabel("Газ, тис.")
    ax.set_title("Газ лінійно залежить від розміру calldata/події (стан не росте)")
    ax.legend(fontsize=7)
    save(fig, "02_gas_vs_input_size.png")


# 3. gas vs number of records / stakers
def fig_gas_records():
    d = j("gas_scaling.json")
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.6))
    r = d["registerArticle_vs_records"]
    x = [max(1, q["records"]) for q in r]
    axs[0].errorbar(x, [q["mean"] / 1000 for q in r], yerr=[q["sd"] / 1000 for q in r], fmt="o-", color=C[0], capsize=3, label="registerArticle (5 повторів)")
    axs[0].plot(x, [q["verifyProvenanceGas"]["mean"] / 1000 for q in r], "s-", color=C[1], label="verifyProvenance (view, без оплати)")
    axs[0].set_xscale("log")
    axs[0].set_ylim(0, 160)
    axs[0].set(xlabel="Статей у контракті (лог. шкала; 0 показано як 1)", ylabel="Газ, тис.", title="Від кількості записів: O(1)")
    axs[0].legend(fontsize=7)
    m = d["market_vs_stakers"]
    x = [q["stakers"] for q in m]
    for key, lab, col in (("stakeLast", "stake (остання ставка)", C[0]), ("finalize", "finalize", C[1]), ("claimWinner", "claimReward (переможець)", C[2]), ("claimLoser", "claimReward (програв)", C[3])):
        axs[1].plot(x, [q[key]["mean"] / 1000 for q in m], "o-", color=col, label=lab)
    axs[1].set_ylim(0, 130)
    axs[1].set(xlabel="Ставок у раунді", ylabel="Газ, тис.", title="Від кількості учасників раунду: O(1)")
    axs[1].legend(fontsize=7)
    save(fig, "03_gas_vs_records.png")


# 4/5. load: throughput & latency vs users, stage breakdown
def fig_load():
    d = j("load_scenario.json")
    by = defaultdict(list)
    for r in d["levels"]:
        by[r["users"]].append(r)
    users = sorted(by)
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.6))
    for key, lab, col in (("throughput_registered_per_s", "реєстрація в ланцюгу", C[0]), ("throughput_end_to_end_per_s", "повний сценарій (з оцінкою)", C[1])):
        ms = [mean_sd(by[u], key) for u in users]
        axs[0].errorbar(users, [m for m, _ in ms], yerr=[s for _, s in ms], fmt="o-", color=col, capsize=3, label=lab)
    axs[0].set(xlabel="Одночасних користувачів", ylabel="Статей за секунду", title="Пропускна здатність (5 повторів, ±SD)")
    axs[0].set_ylim(bottom=0)
    axs[0].legend(fontsize=7)
    for key, lab, col in (("p50", "медіана", C[0]), ("p95", "95-й процентиль", C[1])):
        ms = [mean_sd([{"v": r["total"][key]} for r in by[u]], "v") for u in users]
        axs[1].errorbar(users, [m for m, _ in ms], yerr=[s for _, s in ms], fmt="o-", color=col, capsize=3, label=lab)
    fails = [sum(r["failed"] for r in by[u]) / sum(r["users"] for r in by[u]) * 100 for u in users]
    for u, f in zip(users, fails):
        axs[1].annotate(f"збої {f:.1f} %", (u, mean_sd([{"v": r['total']['p95']} for r in by[u]], "v")[0]), textcoords="offset points", xytext=(-10, 8), fontsize=7)
    axs[1].set(xlabel="Одночасних користувачів", ylabel="Час повного сценарію, с", title="Затримка зростає лінійно — черга")
    axs[1].legend(fontsize=7)
    save(fig, "04_load_throughput_latency.png")

    fig, ax = plt.subplots(figsize=(7, 3.6))
    stages = [("upload", "завантаження тексту (API)"), ("register", "registerArticle"), ("oracle_wait", "очікування оракула"), ("read", "читання (API)")]
    bottom = np.zeros(len(users))
    xs = np.arange(len(users))
    for (k, lab), col in zip(stages, C):
        v = np.array([np.mean([r[k]["p50"] for r in by[u]]) for u in users])
        ax.bar(xs, v, 0.6, bottom=bottom, color=col, label=lab, edgecolor="white", linewidth=1)
        bottom += v
    for x, t in zip(xs, bottom):
        ax.text(x, t + 0.1, f"{t:.2f} с", ha="center", fontsize=7)
    ax.set_xticks(xs, [str(u) for u in users])
    ax.set(xlabel="Одночасних користувачів", ylabel="Медіана етапу, с", title="Склад затримки під навантаженням: найбільша частка — черга до оракула")
    ax.legend(fontsize=7)
    save(fig, "05_load_stage_breakdown.png")


# 6. component capacity -> bottleneck
def fig_components():
    d = j("load_components.json")
    caps = {}
    for key, lab in (("api_upload", "API: завантаження\nтексту"), ("chain_register", "Ланцюг (Hardhat):\nregisterArticle"), ("api_analyze", "API: передперегляд\nмоделі"), ("api_read", "API: читання\nстатті")):
        best = max(np.mean([r["rps"] for r in d[key] if r["concurrency"] == c]) for c in {r["concurrency"] for r in d[key]})
        caps[lab] = best
    log = ROOT / "oracle" / "logs" / "oracle.jsonl"
    if log.exists():
        lat = [json.loads(x).get("latencyMs") for x in log.read_text(encoding="utf-8").splitlines() if '"article_scored"' in x and "inferMs" in x]
        load = j("load_scenario.json")
        plateau = max(np.mean([r["throughput_end_to_end_per_s"] for r in load["levels"] if r["users"] == u]) for u in {r["users"] for r in load["levels"]})
        caps[f"Оракул (послідовний,\n{np.median(lat):.0f} мс/стаття)"] = plateau
    caps["Модель у процесі\n(з поясненням)"] = 1000 / d["model_inproc"]["ms_per_call"]
    items = sorted(caps.items(), key=lambda kv: kv[1])
    fig, ax = plt.subplots(figsize=(7.5, 3.6))
    cols = [C[7] if i == 0 else C[0] for i in range(len(items))]
    ax.barh([k for k, _ in items], [v for _, v in items], color=cols, height=0.55)
    for i, (_, v) in enumerate(items):
        ax.text(v, i, f" {v:.0f}/с", va="center", fontsize=8)
    ax.set_xlim(0, max(v for _, v in items) * 1.15)
    ax.set(xlabel="Максимальна виміряна пропускна здатність, операцій/с", title="Ємність компонентів: вузьке місце — оракул")
    save(fig, "06_component_capacity.png")


# 7. end-to-end breakdown
def fig_e2e():
    labs, data = [], []
    for name, lab in (("e2e_automine.json", "локальна мережа\n(automine)"), ("e2e_12s.json", "локальна мережа\n(блок 12 с)")):
        d = j(name)
        if d:
            labs.append(lab)
            data.append(d["summary"])
    if not data:
        return
    stages = [("upload", "API upload (IPFS)"), ("register_tx", "registerArticle до квитанції"), ("oracle_detect", "виявлення події оракулом"),
              ("oracle_infer", "інференс + пояснення"), ("oracle_other", "оракул: перевірки, IPFS, submitScore"), ("read_verify", "читання + перевірка цілісності")]
    fig, axs = plt.subplots(len(data), 1, figsize=(8, 1.6 * len(data) + 1.2))
    axs = np.atleast_1d(axs)
    for ax, lab, sm in zip(axs, labs, data):
        left = 0.0
        for (k, name), col in zip(stages, C):
            v = sm[k]["mean"]
            ax.barh([0], [v], left=left, color=col, label=name, edgecolor="white", linewidth=1, height=0.5)
            if v / sm["total"]["mean"] > 0.06:
                ax.text(left + v / 2, 0, f"{v * 1000:.0f} мс" if v < 1 else f"{v:.2f} с", ha="center", va="center", fontsize=7, color="white")
            left += v
        ax.set_yticks([0], [lab.replace(chr(10), " ")])
        ax.set_xlim(0, left * 1.3)
        ax.text(left, 0, f"  разом {sm['total']['mean']:.2f} с (p95 {sm['total']['p95']:.2f})", va="center", fontsize=8)
        ax.set_xlabel("Середній час, с")
    axs[0].set_title("Повний сценарій «публікація → оцінка → читання» по компонентах")
    axs[-1].legend(fontsize=7, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.45))
    save(fig, "07_e2e_breakdown.png")


# 8. model comparison with CI and CV
def fig_models():
    d = j("ml_compare.json")
    m = j("../../ml/metrics.json")
    if not d:
        return
    names = {"baseline": "NB\n(базовий)", "logreg": "LogReg\n(робоча)", "mlp": "MLP", "random_forest": "Random\nForest"}
    fams = ["baseline", "logreg", "mlp", "random_forest"]
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.6))
    ci = {r["family"]: r["ci"]["f1"] for r in m["models"]} if m else {}
    f1 = [d["models"][f]["f1"] for f in fams]
    err = [[f - ci[fa][0] for f, fa in zip(f1, fams)], [ci[fa][1] - f for f, fa in zip(f1, fams)]] if ci else None
    axs[0].bar([names[f] for f in fams], f1, yerr=err, capsize=4, color=[GRAY, C[0], C[1], C[2]], width=0.55)
    for i, v in enumerate(f1):
        axs[0].text(i, 0.862, f"{v:.3f}", ha="center", fontsize=8, color="white")
    axs[0].axhline(0.85, ls="--", color=C[7], lw=1)
    axs[0].text(-0.45, 0.852, "НФВ 2: 0,85", fontsize=7, ha="left")
    axs[0].axhline(0.90, ls=":", color=C[7], lw=1)
    axs[0].text(0.5, 0.902, "НФВ 3: 0,90", fontsize=7, ha="center", color="#ec4647")
    axs[0].set(ylim=(0.85, 1.0), ylabel="F1 на тесті (95 % bootstrap ДІ)", title="Тестова вибірка, n=893")
    cv = d["cv"]["f1"]
    axs[1].boxplot([cv[f] for f in ("baseline", "logreg", "mlp")], tick_labels=[names[f] for f in ("baseline", "logreg", "mlp")], patch_artist=True,
                   medianprops={"color": "#191919"})
    t = d["cv"]["tests"]
    axs[1].set(ylabel="F1 на фолді", title=f"5×5 групова CV: LogReg−NB p={t['logreg_vs_baseline']['corrected_p']:.1e}, LogReg−MLP p={t['logreg_vs_mlp']['corrected_p']:.2f}")
    axs[1].title.set_fontsize(8)
    save(fig, "08_model_comparison.png")


# 9. robustness
def fig_robust():
    d = j("ml_robust.json")
    if not d:
        return
    kinds = {"typo": "Друкарські помилки (частка слів)", "dropout": "Викидання слів (частка)", "truncate": "Обрізання тексту (частка)"}
    fig, axs = plt.subplots(1, 3, figsize=(11, 3.4), sharey=True)
    for ax, (k, title) in zip(axs, kinds.items()):
        for f, lab, col in (("baseline", "NB (базовий)", GRAY), ("logreg", "LogReg", C[0]), ("mlp", "MLP", C[1])):
            rows = [r for r in d["results"] if r["kind"] == k and r["model"] == f]
            lev = sorted({r["level"] for r in rows})
            mu = [np.mean([r["f1"] for r in rows if r["level"] == l]) for l in lev]
            sd = [np.std([r["f1"] for r in rows if r["level"] == l]) for l in lev]
            ax.errorbar(lev, mu, yerr=sd, fmt="o-", color=col, capsize=2, label=lab, markersize=4)
        ax.set(title=title, xlabel="Рівень спотворення")
    axs[0].set_ylabel("F1 (середнє ± SD, 5 зерен)")
    axs[0].legend(fontsize=7)
    save(fig, "09_robustness.png")


# 10. learning curve
def fig_curve():
    d = j("ml_curve.json")
    if not d:
        return
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for f, lab, col in (("baseline", "NB (базовий)", GRAY), ("logreg", "LogReg", C[0])):
        rows = [r for r in d["rows"] if r["model"] == f]
        fr = sorted({r["frac"] for r in rows})
        n = [np.mean([r["n_train"] for r in rows if r["frac"] == x]) for x in fr]
        mu = np.array([np.mean([r["test_f1"] for r in rows if r["frac"] == x]) for x in fr])
        sd = np.array([np.std([r["test_f1"] for r in rows if r["frac"] == x]) for x in fr])
        tr = [np.mean([r["train_f1"] for r in rows if r["frac"] == x]) for x in fr]
        ax.plot(n, mu, "o-", color=col, label=f"{lab}: тест")
        ax.fill_between(n, mu - sd, mu + sd, color=col, alpha=0.15)
        ax.plot(n, tr, "--", color=col, lw=1, label=f"{lab}: навчальна")
    ax.set_xscale("log")
    ax.set(xlabel="Розмір навчальної вибірки, статей (лог.)", ylabel="F1", title="Крива навчання: якість ще росте — більше даних допомогло б")
    ax.legend(fontsize=7)
    save(fig, "10_learning_curve.png")


# 11. adversarial
def fig_adv():
    d = j("ml_adversarial.json")
    if not d:
        return
    fig, axs = plt.subplots(1, 2, figsize=(10, 3.6), sharey=True)
    series = (("v1", "LogReg v1 (робоча)", C[0], "-"), ("v2", "LogReg v2 (змаг. навчання)", C[2], "-"), ("v2_adaptive", "v2, адаптивна атака", C[2], "--"),
              ("baseline", "NB (перенесення)", GRAY, "-"), ("mlp", "MLP (перенесення)", C[1], "-"))
    for ax, key, title, xl in ((axs[0], "append", "Дописування «правдивих» слів у кінець фейку", "Дописано слів k"),
                               (axs[1], "delete", "Видалення k найсильніших «фейкових» слів", "Видалено токенів k")):
        rows = d[key]
        k = [r["k"] for r in rows]
        for s, lab, col, ls in series:
            ax.plot(k, [r[f"recall_{s}"] for r in rows], marker="o", ls=ls, color=col, label=lab, markersize=4)
        ax.set(title=title, xlabel=xl)
    axs[0].set_ylabel("Повнота на фейках (частка виявлених)")
    axs[0].legend(fontsize=7)
    save(fig, "11_adversarial.png")


# 12/13. centralized vs blockchain
def fig_central():
    cl = j("central_latency.json")
    lat = j("latency_local-automine.json")
    l12 = j("latency_local-12s.json")
    e2e = j("e2e_automine.json")
    if not cl:
        return
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ops = [("registerArticle", "register+score"), ("openRound", "openRound"), ("stake", "stake")]
    xs = np.arange(len(ops))
    w = 0.26
    cen = [np.median(cl["ms"][c]) for _, c in ops]
    loc = [np.median([r["ms"] for r in lat["rows"] if r["op"] == o]) for o, _ in ops]
    if e2e:
        loc[0] = np.median([r["total"] for r in e2e["rows"]]) * 1000  # register + oracle score, like the central single call
    s12 = [np.median([r["ms"] for r in l12["rows"] if r["op"] == o]) for o, _ in ops] if l12 else None
    ax.bar(xs - w, cen, w, color=C[2], label="централізований (FastAPI + SQLite)")
    ax.bar(xs, loc, w, color=C[0], label="блокчейн, локальна мережа (automine)")
    if s12:
        if e2e and j("e2e_12s.json"):
            s12[0] = np.median([r["total"] for r in j("e2e_12s.json")["rows"]]) * 1000
        ax.bar(xs + w, s12, w, color=C[1], label="блокчейн, блок 12 с (як Sepolia)")
    ax.set_yscale("log")
    ax.set_xticks(xs, ["публікація + оцінка", "відкрити раунд", "ставка"])
    ax.set(ylabel="Медіана, мс (лог.)", title="Затримка операцій: централізований сервер vs блокчейн")
    ax.legend(fontsize=7)
    save(fig, "12_central_vs_chain_latency.png")

    cload = j("central_load.json")
    bload = j("load_scenario.json")
    if cload and bload:
        fig, ax = plt.subplots(figsize=(7, 3.4))
        for d, key, lab, col in ((cload, "throughput_per_s", "централізований", C[2]), (bload, "throughput_end_to_end_per_s", "блокчейн (локально, з оракулом)", C[0])):
            by = defaultdict(list)
            for r in d["levels"]:
                by[r["users"]].append(r[key])
            u = sorted(by)
            ax.errorbar(u, [np.mean(by[x]) for x in u], yerr=[np.std(by[x]) for x in u], fmt="o-", color=col, capsize=3, label=lab)
        ax.set(xlabel="Одночасних користувачів", ylabel="Статей за секунду (з оцінкою)", title="Пропускна здатність головного сценарію")
        ax.set_ylim(bottom=0)
        ax.legend(fontsize=7)
        save(fig, "13_central_vs_chain_throughput.png")


# 14. cost
def fig_cost():
    d = j("costs_lr4.json")
    if not d:
        return
    nets = list(d["monthly_usd"])
    v = [d["monthly_usd"][n]["full_cycle_usd"] for n in nets]
    labels = [n.replace("ethereum-mainnet ", "Ethereum L1\n").replace("(поточна)", f"({d['gwei'][n]:.2f} gwei,\nзараз)" if "поточна" in n else "").replace("-mainnet", "").replace("-one", " One").replace("arbitrum", "Arbitrum").replace("base", "Base").replace("optimism", "Optimism").replace(", пік)", ",\nпік)") for n in nets]
    labels.append("централізований\nсервер")
    v.append(sum(d["centralized_monthly_usd"].values()))
    fixed = sum(d["fixed_monthly_usd"].values())
    fig, ax = plt.subplots(figsize=(8, 3.8))
    cols = [C[0]] * 3 + [C[1]] * (len(nets) - 3) + [C[2]]
    ax.bar(labels, [x + (fixed if i < len(nets) else 0) for i, x in enumerate(v)], color=cols, width=0.6)
    for i, x in enumerate(v):
        tot = x + (fixed if i < len(nets) else 0)
        ax.text(i, tot * 1.15, f"${tot:,.0f}", ha="center", fontsize=7)
    ax.set_yscale("log")
    ax.set(ylabel="USD на місяць (лог.)", title=f"Місяць роботи: 1000 повних циклів перевірки на добу (ETH = {d['eth_usd']:.0f} USD; + {fixed:.0f} USD сервер оракула/API)")
    ax.title.set_fontsize(9)
    ax.tick_params(axis="x", labelsize=7)
    save(fig, "14_monthly_cost.png")


# 15. NFR 5: concurrent rounds
def fig_rounds():
    d = j("load_rounds.json")
    if not d:
        return
    phases = ["openRound", "stake", "finalize", "claim"]
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.4))
    for i, ph in enumerate(phases):
        vals = [r["phases"][ph]["latency"]["p95"] for r in d["reps"]]
        axs[0].bar(i, np.mean(vals), yerr=np.std(vals), color=C[i], capsize=3, width=0.6)
    axs[0].set_xticks(range(4), phases)
    axs[0].set(ylabel="p95 затримки транзакції, с", title=f"{d['rounds']} раундів одночасно ({len(d['reps'])} повторів)")
    fs = [r["fail_share"] * 100 for r in d["reps"]]
    axs[1].bar(range(1, len(fs) + 1), fs, color=C[0], width=0.6)
    axs[1].axhline(5, ls="--", color=C[7], lw=1)
    axs[1].text(0.6, 5.1, "НФВ 5: ≤ 5 %", fontsize=7)
    axs[1].set(ylim=(0, 6), xlabel="Повтор", ylabel="Неуспішних транзакцій, %", title=f"Частка збоїв: {np.mean(fs):.2f} % з {sum(r['tx_total'] for r in d['reps'])} транзакцій")
    save(fig, "15_concurrent_rounds.png")


# 16. security summary
def fig_security():
    a = (j("attacks_chain.json") or []) + (j("attacks_offchain.json") or [])
    if not a:
        return
    colors = {"blocked": C[5], "partially": C[3], "succeeded": C[7]}
    names = {"blocked": "відбито", "partially": "частково", "succeeded": "вдалася"}
    fig, ax = plt.subplots(figsize=(8, 0.32 * len(a) + 0.8))
    for i, x in enumerate(a):
        ax.barh(i, 1, color=colors[x["outcome"]], height=0.7)
        ax.text(0.02, i, f"{x['id']}  {x['name']}", va="center", fontsize=7, color="white" if x["outcome"] != "partially" else "#191919")
        ax.text(1.02, i, names[x["outcome"]], va="center", fontsize=7)
    ax.set_yticks([])
    ax.set_xticks([])
    ax.invert_yaxis()
    ax.set_xlim(0, 1.2)
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title("Практична перевірка атак")
    save(fig, "16_attacks_summary.png")


if __name__ == "__main__":
    for f in (fig_latency, fig_gas_size, fig_gas_records, fig_load, fig_components, fig_e2e, fig_models, fig_robust, fig_curve, fig_adv, fig_central, fig_cost, fig_rounds, fig_security):
        try:
            f()
        except Exception as e:  # noqa: BLE001
            print("skip", f.__name__, type(e).__name__, e)
