"""Gas chart by function, cost of the main scenario in ETH and USD, and L1 vs L2 comparison.

Inputs:  reports/gas-report.txt (hardhat-gas-reporter), reports/scenario-localhost.json (scripts/scenario.js)
Outputs: reports/gas-by-function.png, reports/l2-comparison.png, reports/costs.json
Run:     python3 scripts/costs.py

Price assumptions (update before use, values as of mid-November 2026):
  ETH_USD          2054.82  ETH price, Fortune, 11 Nov 2026
  L1_NORMAL_GWEI   0.37     30-day average base fee, ultrasound.money via Coindoo/Coin Alert News, 7 Nov 2026
  L1_HIGH_GWEI     2.00     average base fee across 2025 (same source) - "elevated" scenario
  ARBITRUM_GWEI    0.02     Arbitrum One minimum L2 base fee since ArbOS Dia (Jan 2026)
  BASE_GWEI        0.005    Base minimum L2 base fee since 19 Feb 2026 (docs.base.org)
The L2 figures count the L2 execution fee at the minimum base fee only; the L1 data fee is extra.
"""
import json
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"

ETH_USD = 2054.82
L1_NORMAL_GWEI = 0.37
L1_HIGH_GWEI = 2.00
ARBITRUM_GWEI = 0.02
BASE_GWEI = 0.005

BLUE = "#2a78d6"
INK = "#0b0b0b"
INK2 = "#52514e"
GRID = "#e4e3df"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "text.color": INK, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.edgecolor": GRID})


def parse_gas_report():
    rows, contract = [], None
    for line in (REPORTS / "gas-report.txt").read_text().splitlines():
        cells = [c.strip() for c in re.split(r"[|·│]", line) if c.strip()]
        if len(cells) == 1 and re.match(r"^[A-Z]\w+$", cells[0]):
            contract = cells[0]
        elif contract and len(cells) >= 5 and re.match(r"^[a-z]", cells[0]):
            avg = int(cells[3].replace(",", ""))
            rows.append({"contract": contract, "function": cells[0], "min": cells[1], "max": cells[2], "avg": avg, "calls": int(cells[4])})
        if "Deployments" in line:
            contract = None
    deployments = [{"contract": m[0], "gas": int(m[1].replace(",", ""))}
                   for m in re.findall(r"\|\s+(\w+)\s+·[^·]*·[^·]*·\s+([\d,]+)\s+·\s+[\d.]+ %", (REPORTS / "gas-report.txt").read_text())]
    return rows, deployments


def usd(gas, gwei):
    return gas * gwei * 1e-9 * ETH_USD


def eth(gas, gwei):
    return gas * gwei * 1e-9


def gas_chart(rows):
    rows = [r for r in rows if r["function"] not in ("grantRole", "pause", "unpause")]
    rows.sort(key=lambda r: r["avg"])
    labels = [f'{r["contract"].replace("ProvenanceRegistry", "Registry").replace("CredibilityOracle", "Oracle").replace("VerificationMarket", "Market")}.{r["function"]}' for r in rows]
    fig, ax = plt.subplots(figsize=(8.4, 5.6), dpi=170)
    ax.barh(labels, [r["avg"] for r in rows], color=BLUE, height=0.62)
    for i, r in enumerate(rows):
        ax.text(r["avg"] + 1500, i, f'{r["avg"]:,}'.replace(",", " "), va="center", fontsize=8.5, color=INK2)
    ax.set_xlabel("Середній газ виклику (за тестами)")
    ax.set_title("Газ функцій, що змінюють стан", loc="left", fontsize=12, color=INK)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.set_xlim(0, max(r["avg"] for r in rows) * 1.15)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{int(v):,}".replace(",", " ")))
    fig.tight_layout()
    fig.savefig(REPORTS / "gas-by-function.png")


def l2_chart(total_gas):
    nets = [("Ethereum L1, 2,00 гвей", L1_HIGH_GWEI), ("Ethereum L1, 0,37 гвей", L1_NORMAL_GWEI),
            ("Arbitrum One, 0,02 гвей", ARBITRUM_GWEI), ("Base, 0,005 гвей", BASE_GWEI)]
    values = [usd(total_gas, g) for _, g in nets]
    fig, ax = plt.subplots(figsize=(8.4, 3.2), dpi=170)
    y = list(range(len(nets)))[::-1]
    ax.hlines(y, [min(values) / 3] * len(y), values, color=GRID, linewidth=2)
    ax.scatter(values, y, s=70, color=BLUE, zorder=3, edgecolors="white", linewidths=1.5)
    for yy, v in zip(y, values):
        ax.text(v * 1.25, yy, f"${v:.4f}" if v < 0.1 else f"${v:.2f}", va="center", fontsize=9, color=INK)
    ax.set_yticks(y, [n for n, _ in nets])
    ax.set_xscale("log")
    ax.set_xlim(min(values) / 3, max(values) * 4)
    ax.set_xlabel("Вартість головного сценарію, USD (логарифмічна шкала)")
    ax.set_title(f"Головний сценарій ({total_gas:,} газу): L1 проти L2".replace(",", " "), loc="left", fontsize=12, color=INK)
    ax.grid(axis="x", color=GRID, linewidth=0.8, which="major")
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"${v:g}"))
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(REPORTS / "l2-comparison.png")


def main():
    rows, deployments = parse_gas_report()
    scenario = json.loads((REPORTS / "scenario-localhost.json").read_text())
    steps = scenario["steps"]
    total = scenario["totalGas"]
    gas_chart(rows)
    l2_chart(total)
    result = {
        "assumptions": {"ETH_USD": ETH_USD, "L1_NORMAL_GWEI": L1_NORMAL_GWEI, "L1_HIGH_GWEI": L1_HIGH_GWEI,
                        "ARBITRUM_GWEI": ARBITRUM_GWEI, "BASE_GWEI": BASE_GWEI},
        "steps": [{**s, "eth_normal": eth(s["gas"], L1_NORMAL_GWEI), "usd_normal": usd(s["gas"], L1_NORMAL_GWEI),
                   "eth_high": eth(s["gas"], L1_HIGH_GWEI), "usd_high": usd(s["gas"], L1_HIGH_GWEI)} for s in steps],
        "total": {"gas": total, "eth_normal": eth(total, L1_NORMAL_GWEI), "usd_normal": usd(total, L1_NORMAL_GWEI),
                  "eth_high": eth(total, L1_HIGH_GWEI), "usd_high": usd(total, L1_HIGH_GWEI),
                  "usd_arbitrum": usd(total, ARBITRUM_GWEI), "usd_base": usd(total, BASE_GWEI)},
        "functions": rows,
        "deployments": [{**d, "usd_normal": usd(d["gas"], L1_NORMAL_GWEI), "usd_high": usd(d["gas"], L1_HIGH_GWEI)} for d in deployments],
    }
    (REPORTS / "costs.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    t = result["total"]
    print(f"Main scenario: {total} gas = {t['eth_normal']:.6f} ETH (${t['usd_normal']:.3f}) at {L1_NORMAL_GWEI} gwei; "
          f"{t['eth_high']:.6f} ETH (${t['usd_high']:.3f}) at {L1_HIGH_GWEI} gwei; Arbitrum ${t['usd_arbitrum']:.4f}; Base ${t['usd_base']:.4f}")


if __name__ == "__main__":
    main()
