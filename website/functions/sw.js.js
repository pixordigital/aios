import { proxy } from "./_shared/proxy.js";

export async function onRequest(context) {
  return proxy(context, (headers) => headers.set("cache-control", "no-cache"));
}
