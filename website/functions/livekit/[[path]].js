import { ORIGIN, proxy } from "../_shared/proxy.js";

// LiveKit signaling must be same-origin: browsers block cross-origin
// /rtc/validate fetches (CORS-adjacent failures, e.g. Brave + sslip host).
// Token endpoint returns wss://<page-host>/livekit; this function proxies it.
// WebSocket upgrades need raw fetch passthrough (101), not Response rebuild.
export async function onRequest(context) {
  const { request } = context;
  const upgrade = (request.headers.get("Upgrade") || "").toLowerCase();
  if (upgrade === "websocket") {
    const url = new URL(request.url);
    const target = ORIGIN + url.pathname + url.search;
    const headers = new Headers(request.headers);
    headers.set("x-public-host", url.host);
    headers.set("x-forwarded-host", url.host);
    headers.set("x-forwarded-proto", url.protocol.replace(":", ""));
    try {
      return await fetch(target, { method: request.method, headers, redirect: "manual" });
    } catch (e) {
      return new Response(JSON.stringify({ error: String(e), target }), { status: 502, headers: { "content-type": "application/json" } });
    }
  }
  return proxy(context);
}
