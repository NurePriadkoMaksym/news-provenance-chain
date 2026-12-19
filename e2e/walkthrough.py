"""End-to-end walkthrough of the web interface in headless Chrome (lab 3, step 8).

Needs the running stack: hardhat node + deployed contracts + registered model + oracle + backend + frontend (see README).
The wallet is a MOCK EIP-1193 provider that forwards every request to the local Hardhat node, whose development accounts
are unlocked. This tests the interface logic against the real chain. For the report, repeat the scenario by hand with MetaMask.

    python e2e/walkthrough.py            # screenshots and tx hashes go to reports/e2e/
"""
import json
import re
import sys
import time
from pathlib import Path

import pandas as pd
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "e2e"
URL, RPC = "http://127.0.0.1:5173", "http://127.0.0.1:8545"
PUBLISHER = "0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC"   # Hardhat account #2
OUTSIDER = "0x9965507D1a55bcC2695C58ba16FB37d819B0A4dc"    # Hardhat account #5: no roles at all
test = pd.read_csv(ROOT / "ml" / "data" / "processed" / "test.csv.gz")
REAL = test[test.label == "REAL"].text.iloc[0]
FAKE = test[test.label == "FAKE"].text.iloc[0]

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
    return [h for h in page.locator(".txlist .tx .hash").evaluate_all("els => els.map(e => e.title)")]


def open_as(browser, account):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    ctx.add_init_script(MOCK % (account, RPC))
    page = ctx.new_page()
    page.on("pageerror", lambda e: print("PAGE ERROR", e))
    page.goto(URL)
    page.get_by_role("button", name="Підключити гаманець").click()
    expect(page.locator(".wallet code")).to_be_visible()
    return ctx, page


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])

        # ---------------- main scenario: publisher ----------------
        ctx, page = open_as(browser, PUBLISHER)
        shot(page, "01_connected_reader_view", "wallet connected; no publisher role yet")
        page.get_by_role("button", name="Публікація").click()
        page.get_by_placeholder("Наприклад, Kharkiv Daily").fill("Kharkiv Daily")
        page.get_by_role("button", name="Зареєструвати видавця").click()
        expect(page.locator(".txlist .tx.confirmed")).to_have_count(1, timeout=20000)
        expect(page.get_by_role("heading", name="Нова стаття")).to_be_visible()
        shot(page, "02_publisher_registered", f"tx {tx_hashes(page)}")

        page.get_by_placeholder("https://…").fill("https://example.org/story-1")
        page.get_by_placeholder("Вставте повний текст новини…").fill(REAL)
        page.get_by_role("button", name="Перевірити моделлю (без запису)").click()
        expect(page.locator(".gauge")).to_be_visible(timeout=20000)
        shot(page, "03_preview_without_chain", "model preview, nothing written")

        page.get_by_role("button", name="Зареєструвати в ланцюгу").click()
        expect(page.locator(".success")).to_be_visible(timeout=30000)
        article_id = int(re.search(r"#(\d+)", page.locator(".success").inner_text()).group(1))
        shot(page, "04_article_registered", f"article #{article_id}, txs {tx_hashes(page)}")

        page.get_by_role("button", name="Відкрити рішення моделі →").click()
        expect(page.locator(".gauge")).to_be_visible(timeout=60000)  # the oracle answers asynchronously
        expect(page.locator(".features .feature")).to_have_count(8)
        expect(page.get_by_text("Оцінено моделлю").first).to_be_visible()
        shot(page, "05_model_decision", "score, confidence, factors, tx links")
        page.get_by_role("button", name="Перевірити цілісність").click()
        expect(page.locator(".integrity.ok")).to_be_visible(timeout=20000)
        shot(page, "06_integrity_ok", "all six links verified")

        # second article (fake-looking) so the audit has two rows
        page.get_by_role("button", name="Публікація").click()
        page.get_by_placeholder("Вставте повний текст новини…").fill(FAKE)
        page.get_by_role("button", name="Зареєструвати в ланцюгу").click()
        expect(page.locator(".success")).to_be_visible(timeout=30000)
        page.get_by_role("button", name="Відкрити рішення моделі →").click()
        expect(page.locator(".gauge")).to_be_visible(timeout=60000)

        page.get_by_role("button", name="Аудит").click()
        expect(page.locator("table").nth(1).locator("tbody tr")).to_have_count(2, timeout=20000)
        shot(page, "07_audit_trail", "history read directly from chain events")
        page.get_by_role("button", name="Цілісність").first.click()
        expect(page.locator(".integrity.ok")).to_be_visible(timeout=20000)

        # ---------------- negative 1: input the model cannot score ----------------
        page.get_by_role("button", name="Публікація").click()
        page.get_by_placeholder("Вставте повний текст новини…").fill("Привіт, світе! Це коротке повідомлення не англійською.")
        before = len(tx_hashes(page))
        page.get_by_role("button", name="Зареєструвати в ланцюгу").click()
        expect(page.locator(".err ul li").first).to_be_visible(timeout=10000)
        assert len(tx_hashes(page)) == before, "a rejected text must not produce a transaction"
        shot(page, "08_negative_bad_input", page.locator(".err").inner_text().replace("\n", " | "))

        # ---------------- negative 3: tampered off-chain file ----------------
        art = json.loads(__import__("urllib.request").request.urlopen("http://127.0.0.1:8000/api/articles/%d" % article_id).read())
        (ROOT / "offchain-data" / art["contentCID"]).write_bytes(b"tampered text")
        page.get_by_role("button", name="Рішення моделі").click()
        page.get_by_text(f"#{article_id}", exact=False).first.click()
        page.get_by_role("button", name="Перевірити цілісність").click()
        expect(page.locator(".integrity.fail")).to_be_visible(timeout=20000)
        shot(page, "09_negative_tampered_file", "integrity check exposes the replaced file")
        ctx.close()

        # ---------------- negative 2: wallet without roles ----------------
        ctx, page = open_as(browser, OUTSIDER)
        expect(page.get_by_text("читач (без ролей)")).to_be_visible()
        page.get_by_role("button", name="Модель").click()
        page.get_by_role("button", name="Вимкнути").click()
        expect(page.locator(".txlist .tx.failed")).to_have_count(1, timeout=20000)
        msg = page.locator(".txlist .tx.failed .err").inner_text()
        assert "не має потрібної ролі" in msg, msg
        shot(page, "10_negative_no_role", msg)
        page.get_by_role("button", name="Публікація").click()
        expect(page.get_by_role("heading", name="Реєстрація видавця")).to_be_visible()
        ctx.close()
        browser.close()
    (OUT / "walkthrough.json").write_text(json.dumps(log, indent=2, ensure_ascii=False))
    print("OK")


if __name__ == "__main__":
    sys.exit(main())
