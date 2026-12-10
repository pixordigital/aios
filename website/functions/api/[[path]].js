const ORIGIN = "https://brochures-budget-net-knitting.trycloudflare.com";

export async function onRequest(context) {
  const url = new URL(context.request.url);
  const target = ORIGIN + url.pathname + url.search;
  const method = context.request.method;
  const headers = new Headers(context.request.headers);
  headers.set("x-public-host", url.host);
  headers.set("x-forwarded-host", url.host);
  headers.set("x-forwarded-proto", url.protocol.replace(":", ""));
  headers.set("x-forwarded-for", context.request.headers.get("cf-connecting-ip") || "");
  const init = { method, headers, redirect: "manual" };
  if (method !== "GET" && method !== "HEAD") init.body = context.request.body;
  try {
    const res = await fetch(target, init);
    return new Response(res.body, { status: res.status, headers: res.headers });
  } catch (e) {
    return new Response(JSON.stringify({ error: String(e), target }), { status: 502, headers: { "content-type": "application/json" } });
  }
}
