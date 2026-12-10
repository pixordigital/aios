// Proxy /dashboard/* (and /api/*, /health) to AIOS backend via Cloudflare Tunnel.
// swap ORIGIN to stable tunnel/domain URL when available.
const ORIGIN = "https://brochures-budget-net-knitting.trycloudflare.com";

export async function onRequest(context) {
  const url = new URL(context.request.url);
  const target = ORIGIN + url.pathname + url.search;
  const method = context.request.method;
  // Preserva origem pública para o CSRF do backend (dashboard_csrf compara
  // Referer contra base_url/app_url/X-Forwarded-*). Sem isto, requests
  // POST de abos-e8i.pages.dev vinham com Referer cross-origin → 403.
  const headers = new Headers(context.request.headers);
  headers.set("x-forwarded-host", url.host);
  headers.set("x-forwarded-proto", url.protocol.replace(":", ""));
  headers.set("x-forwarded-for", context.request.headers.get("cf-connecting-ip") || headers.get("cf-connecting-ip") || "");
  const init = {
    method,
    headers,
    redirect: "manual",
  };
  if (method !== "GET" && method !== "HEAD") {
    init.body = context.request.body;
  }
  const res = await fetch(target, init);
  return new Response(res.body, { status: res.status, headers: res.headers });
}
