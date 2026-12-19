import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { Interface } from "ethers";
import { decodeError } from "./errors.js";

const abi = JSON.parse(fs.readFileSync(new URL("../abi/ProvenanceRegistry.json", import.meta.url)));
const iface = new Interface(abi);

test("custom error from the ABI becomes a readable message", () => {
  const data = iface.encodeErrorResult("PublisherNotRegistered", ["0x70997970C51812dc3A010C7d01b50e0d17dc79C8"]);
  assert.match(decodeError({ data }, iface), /не зареєстрований як видавець/);
});

test("access control error mentions the account", () => {
  const data = iface.encodeErrorResult("AccessControlUnauthorizedAccount", ["0x70997970C51812dc3A010C7d01b50e0d17dc79C8", "0x" + "11".repeat(32)]);
  assert.match(decodeError({ info: { error: { data } } }, iface), /0x7099…79C8.*ролі/);
});

test("user rejection in the wallet is not shown as an error of the system", () => {
  assert.match(decodeError({ code: "ACTION_REJECTED" }, iface), /скасували/);
});

test("duplicate article is explained", () => {
  const data = iface.encodeErrorResult("ArticleAlreadyExists", ["0x" + "ab".repeat(32)]);
  assert.match(decodeError({ data }, iface), /уже зареєстрована/);
});

test("unknown revert data and network problems fall back to a generic message", () => {
  assert.match(decodeError({ data: "0xdeadbeef", shortMessage: "execution reverted" }, iface), /execution reverted/);
  assert.match(decodeError({ message: "Failed to fetch" }, iface), /Немає зв'язку/);
});
