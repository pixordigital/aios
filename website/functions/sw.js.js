import { proxy } from "./_shared/proxy.js";

export async function onRequest(context) {
  // no-store, not no-cache: pages.dev CDN cached the proxied SW script
  // (cf-cache-status HIT) and served a stale version for ~45min.
  return proxy(context, (headers) => headers.set("cache-control", "no-store"));
}
