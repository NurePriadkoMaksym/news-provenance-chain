"""Screenshots for the LR3 additions: SHAP explanation, verification market round, drift alert.

Runs against the local stack (e2e/start_stack.ps1) with a mock wallet that forwards to the Hardhat node.
Hardhat accounts are public test accounts: never send real funds to them.
    python e2e/lr3_extra.py market     # SHAP decision screen + one full market round
    python e2e/lr3_extra.py drift      # drift card and alert banner (after scripts/simulate_drift.js)
"""
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "e2e_lr3"
OUT.mkdir(parents=True, exist_ok=True)
URL, RPC = "http://localhost:5173", "http://127.0.0.1:8545"
ADMIN = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
REVIEWER_A = "0x90F79bf6EB2c4f870365E785982E1f101E93b906"  # Hardhat #3
REVIEWER_B = "0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65"  # Hardhat #4

MOCK = """
(() => {
  const ACCOUNT = "%s", RPC = "%s";
  window.ethereum = {
    isMock: true,
    request: async ({ method, params }) => {
      if (method === "eth_requestAccounts" || method === "eth_accounts") return [ACCOUNT];
      if (method === "wallet_switchEthereumChain") return null;
      const res = await fetch(RPC, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: Date.now(), method, params: params || [] }) });
      const j = await res.json();
      if (j.error) { const e = new Error(j.error.message); e.code = j.error.code; e.data = j.error.data; throw e; }
      return j.result;
    },
    on() {}, removeListener() {}
  };
})();
"""
log = []


def shot(page, name, note=""):
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
    log.append({"step": name, "note": note})
    print(f"[{name}] {note}")


def tx_hashes(page):
    return page.locator(".txlist .tx .hash").evaluate_all("els => els.map(e => e.title)")


def open_as(browser, account):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    ctx.add_init_script(MOCK % (account, RPC))
    page = ctx.new_page()
    page.on("pageerror", lambda e: print("PAGE ERROR", e))
    page.goto(URL)
    page.get_by_role("button", name="Підключити гаманець").click()
    expect(page.locator(".wallet code")).to_be_visible()
    return ctx, page


def open_review(page, article_id):
    page.get_by_role("button", name="Перевірка рецензентом").click()
    page.locator("ul.list li").filter(has_text=f"#{article_id}").first.click()
    expect(page.get_by_role("heading", name=f"Перевірка статті #{article_id}")).to_be_visible(timeout=20000)


def stake(page, side, amount):
    page.get_by_label("Ставка, ETH", exact=False).fill(amount)
    page.locator(f".vote button.{side}").click()
    expect(page.get_by_text("Ваша ставка:")).to_be_visible(timeout=20000)


def market(browser, article_id=1):
    ctx, page = open_as(browser, REVIEWER_A)
    page.locator("ul.list li").filter(has_text=f"#{article_id}").first.click()
    expect(page.locator(".features .feature").first).to_be_visible(timeout=20000)
    shot(page, "01_shap_decision", "decision screen with SHAP contributions")

    open_review(page, article_id)
    shot(page, "02_review_no_round", "reviewer screen before a round")
    page.get_by_role("button", name="Відкрити раунд перевірки").click()
    expect(page.get_by_role("heading", name="Раунд #", exact=False)).to_be_visible(timeout=20000)
    stake(page, "fake", "0.01")
    shot(page, "03_round_open_stake_a", f"#3 staked 0.01 on FAKE; txs {tx_hashes(page)}")
    ctx.close()

    ctx, page = open_as(browser, REVIEWER_B)
    open_review(page, article_id)
    stake(page, "real", "0.005")
    shot(page, "04_stake_b", f"#4 staked 0.005 on REAL; txs {tx_hashes(page)}")
    page.get_by_role("button", name="Перемотати час до дедлайну").click()
    page.get_by_role("button", name="Завершити раунд").click()
    expect(page.locator(".success")).to_be_visible(timeout=20000)
    shot(page, "05_round_finalized", f"{page.locator('.success').inner_text()} txs {tx_hashes(page)}")
    ctx.close()

    ctx, page = open_as(browser, REVIEWER_A)
    open_review(page, article_id)
    page.get_by_role("button", name="Забрати виплату").click()
    expect(page.get_by_text("виплату отримано", exact=False)).to_be_visible(timeout=20000)
    shot(page, "06_reward_claimed", f"#3 claimed; txs {tx_hashes(page)}")
    page.get_by_role("button", name="Аудит").click()
    page.wait_for_timeout(2500)
    shot(page, "07_audit_after_round", "audit trail with market events")
    ctx.close()


def drift(browser):
    ctx, page = open_as(browser, ADMIN)
    expect(page.locator(".banner.warn")).to_be_visible(timeout=40000)
    shot(page, "08_drift_banner", page.locator(".banner.warn").inner_text())
    page.get_by_role("button", name="Модель").click()
    page.wait_for_timeout(2500)
    shot(page, "09_drift_card", "model screen with drift card")
    ctx.close()


def main(mode):
    with sync_playwright() as p:
        exe = os.environ.get("CHROME")  # e.g. a chromium already downloaded by another Playwright version
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        market(browser) if mode == "market" else drift(browser)
        browser.close()
    f = OUT / "lr3_extra.json"
    old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    f.write_text(json.dumps(old + log, indent=2, ensure_ascii=False), encoding="utf-8")
    print("OK")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "market")
