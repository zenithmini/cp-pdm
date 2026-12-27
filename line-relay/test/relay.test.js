// 用 Cloudflare 官方的本機執行環境（workerd）測試，不需要帳號。設定直接讀 wrangler.jsonc。
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { after, before, test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { createTestHarness } from "wrangler";

const SECRET = "channel-secret";
const TOKEN = "t".repeat(40);
const server = createTestHarness({
  root: new URL("..", import.meta.url).pathname,
  workers: [{ configPath: "./wrangler.jsonc", secrets: { LINE_CHANNEL_SECRET: SECRET, RELAY_TOKEN: TOKEN } }],
});
let base;

before(async () => {
  base = (await server.listen()).url;
});
after(() => server.close());

const sign = (body, secret = SECRET) => createHmac("sha256", secret).update(body).digest("base64");
const hook = (body, signature = sign(body)) => server.fetch("/webhook", { method: "POST", body, headers: { "x-line-signature": signature } });
const status = (token = TOKEN) => server.fetch("/status", { headers: { authorization: `Bearer ${token}` } });
const connected = async () => (await (await status()).json()).connected;

async function until(check) {
  for (let i = 0; i < 100; i++) {
    if (await check()) return;
    await sleep(50);
  }
  assert.fail("等不到預期的狀態");
}

async function connect({ ack = true } = {}) {
  const url = new URL("/connect", base);
  url.protocol = "ws:";
  const ws = new WebSocket(url, { headers: { authorization: `Bearer ${TOKEN}` } });
  const got = [];
  const closed = new Promise((resolve) => ws.addEventListener("close", (e) => resolve(e.code)));
  ws.addEventListener("message", ({ data }) => {
    got.push(data);
    if (ack && data !== "pong") ws.send(JSON.stringify({ ack: JSON.parse(data).id }));
  });
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  return { ws, got, closed };
}

test("沒有連線時回 503，讓 LINE 稍後重送", async () => {
  assert.equal((await hook('{"events":[]}')).status, 503);
  assert.deepEqual(await (await status()).json(), { connected: false, since: null });
});

test("簽章或金鑰不對就拒絕", async () => {
  assert.equal((await hook("{}", sign("{}", "other"))).status, 401);
  assert.equal((await hook("{}", "")).status, 401);
  assert.equal((await status("x".repeat(40))).status, 401);
  assert.equal((await server.fetch("/connect")).status, 401);
  assert.equal((await server.fetch("/connect", { headers: { authorization: `Bearer ${TOKEN}` } })).status, 426);
  for (const path of ["/", "/webhook", "/other"]) assert.equal((await server.fetch(path)).status, 404);
});

test("原封不動轉給 PDM，收到回報才回 200", async () => {
  const { ws, got } = await connect();
  const body = JSON.stringify({ events: [{ message: { text: "訂單 大同🔧" } }] });
  assert.equal((await hook(body)).status, 200);
  const m = JSON.parse(got[0]);
  assert.equal(Buffer.from(m.body, "base64").toString(), body);
  assert.equal(m.signature, sign(body));
  const many = await Promise.all(Array.from({ length: 20 }, (_, i) => hook(`{"events":[${i}]}`)));
  assert.ok(many.every((r) => r.status === 200));
  assert.equal(new Set(got.map((x) => JSON.parse(x).id)).size, 21);
  assert.equal(await connected(), true);
  ws.send("ping");
  await until(() => got.at(-1) === "pong");
  // 休眠後再醒來，連線與轉送照常
  await server.getWorker().evictDurableObject("Relay", { name: "main", webSockets: "hibernate" });
  assert.equal((await hook('{"events":["醒來"]}')).status, 200);
  ws.close(1000);
  await until(async () => !(await connected()));
});

test("PDM 沒有回報收到時回 503", async () => {
  const { ws, got } = await connect({ ack: false });
  ws.send("不是 JSON");
  assert.equal((await hook('{"events":[]}')).status, 503);
  assert.equal(got.length, 1);
  ws.close(1000);
  await until(async () => !(await connected()));
});

test("新的連線取代舊的", async () => {
  const a = await connect();
  const b = await connect();
  assert.equal(await a.closed, 4000);
  assert.equal((await hook('{"events":[]}')).status, 200);
  assert.equal(a.got.length, 0);
  assert.equal(b.got.length, 1);
  b.ws.close(1000);
});

test("太大的內容拒絕", async () => {
  const body = "x".repeat(1024 * 1024 + 1);
  assert.equal((await hook(body)).status, 413);
});
