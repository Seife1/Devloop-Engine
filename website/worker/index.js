// Serves release binaries from R2 at /dl/<asset>; everything else falls through to the static site.
// Binaries exceed the 25 MiB per-file static-asset limit, so they live in R2 (free tier, no egress fees).
const SAFE_KEY = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/dl/")) return env.ASSETS.fetch(request);
    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response("Method not allowed", { status: 405 });
    }
    const key = decodeURIComponent(url.pathname.slice(4));
    if (!SAFE_KEY.test(key)) return new Response("Not found", { status: 404 });
    const obj = await env.RELEASES.get(key);
    if (!obj) return new Response("Not found", { status: 404 });
    const headers = new Headers({
      "content-type": key.endsWith(".txt") ? "text/plain; charset=utf-8" : "application/octet-stream",
      "cache-control": "public, max-age=300",
      etag: obj.httpEtag,
      "content-length": String(obj.size),
    });
    return new Response(request.method === "HEAD" ? null : obj.body, { headers });
  },
};
