// PDM 的 LINE 中繼（P110）。PDM 不對外開放，所以由它主動連到這裡，LINE 的訊息再從這條連線轉過去。
//   POST /webhook  LINE 呼叫；驗證簽章後轉給 PDM，PDM 收到才回 200，否則回 503 讓 LINE 稍後重送
//   GET  /connect  PDM 的連線程式（WebSocket，Bearer RELAY_TOKEN）
//   GET  /status   目前有沒有連線（Bearer RELAY_TOKEN）
// 這裡不保存訊息內容，也沒有發送訊息的權杖。
import { DurableObject } from "cloudflare:workers";

const ACK_MS = 1500; // LINE 等回應的時間很短，超過就當成沒收到
const MAX_BODY = 1024 * 1024;
const REPLACED = 4000;
const encoder = new TextEncoder();

const text = (status, body) => new Response(body, { status, headers: { "content-type": "text/plain; charset=utf-8" } });

function base64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

// 先各自雜湊成一樣長再逐位元組比對，回應時間不會透露差在哪裡
async function same(a, b) {
  const [x, y] = await Promise.all([a, b].map(async (v) => new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(v)))));
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

async function signed(secret, body, signature) {
  const key = await crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return same(base64(new Uint8Array(await crypto.subtle.sign("HMAC", key, body))), signature);
}

async function allowed(request, env) {
  if ((env.RELAY_TOKEN ?? "").length < 32) return false;
  return same(request.headers.get("authorization") ?? "", `Bearer ${env.RELAY_TOKEN}`);
}

const relay = (env) => env.RELAY.get(env.RELAY.idFromName("main"), { locationHint: "apac" });

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    if (pathname === "/webhook" && request.method === "POST") {
      if (!env.LINE_CHANNEL_SECRET) return text(500, "LINE_CHANNEL_SECRET is not set");
      if (Number(request.headers.get("content-length") ?? 0) > MAX_BODY) return text(413, "too large");
      const body = new Uint8Array(await request.arrayBuffer());
      if (body.length > MAX_BODY) return text(413, "too large");
      const signature = request.headers.get("x-line-signature") ?? "";
      if (!(await signed(env.LINE_CHANNEL_SECRET, body, signature))) return text(401, "bad signature");
      const ok = await relay(env).deliver(base64(body), signature);
      return ok ? text(200, "ok") : text(503, "PDM is not connected");
    }
    if (pathname === "/connect" && request.method === "GET") {
      if (!(await allowed(request, env))) return text(401, "unauthorized");
      if ((request.headers.get("upgrade") ?? "").toLowerCase() !== "websocket") return text(426, "websocket only");
      return relay(env).fetch(request);
    }
    if (pathname === "/status" && request.method === "GET") {
      if (!(await allowed(request, env))) return text(401, "unauthorized");
      return Response.json(await relay(env).status());
    }
    return text(404, "not found");
  },
};

export class Relay extends DurableObject {
  waiting = new Map(); // 等 PDM 回報收到的訊息

  constructor(ctx, env) {
    super(ctx, env);
    // 沒有訊息時可以休眠；ping 由平台自動回覆，不會喚醒也不計費
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  // 只保留最新的一條連線
  current() {
    const open = this.ctx.getWebSockets().filter((ws) => ws.readyState === WebSocket.OPEN);
    return open.sort((a, b) => b.deserializeAttachment().n - a.deserializeAttachment().n)[0];
  }

  async fetch() {
    const last = this.current();
    const n = (last?.deserializeAttachment().n ?? 0) + 1;
    for (const ws of this.ctx.getWebSockets()) ws.close(REPLACED, "replaced");
    const { 0: client, 1: server } = new WebSocketPair();
    this.ctx.acceptWebSocket(server);
    server.serializeAttachment({ n, since: new Date().toISOString() });
    return new Response(null, { status: 101, webSocket: client });
  }

  async deliver(body, signature) {
    const ws = this.current();
    if (!ws) return false;
    const id = crypto.randomUUID();
    const done = new Promise((resolve) => {
      const timer = setTimeout(() => resolve(false), ACK_MS);
      this.waiting.set(id, () => {
        clearTimeout(timer);
        resolve(true);
      });
    });
    try {
      ws.send(JSON.stringify({ id, signature, body }));
      return await done;
    } catch {
      return false;
    } finally {
      this.waiting.delete(id);
    }
  }

  status() {
    const ws = this.current();
    return { connected: Boolean(ws), since: ws?.deserializeAttachment().since ?? null };
  }

  webSocketMessage(ws, message) {
    try {
      this.waiting.get(JSON.parse(message).ack)?.();
    } catch {
      // 看不懂的內容不理會
    }
  }
}
