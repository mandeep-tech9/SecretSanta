export async function onRequest({ request, env }) {
  if (!env.API_ORIGIN) {
    return Response.json(
      { detail: "API_ORIGIN is not configured for this Cloudflare Pages deployment." },
      { status: 503 },
    );
  }

  let apiOrigin;
  try {
    apiOrigin = new URL(env.API_ORIGIN);
    if (!["http:", "https:"].includes(apiOrigin.protocol) || apiOrigin.username || apiOrigin.password || apiOrigin.pathname !== "/" || apiOrigin.search || apiOrigin.hash) {
      throw new Error("API_ORIGIN must be an HTTP(S) origin without a path or credentials.");
    }
  } catch {
    return Response.json(
      { detail: "API_ORIGIN must be a valid HTTP(S) origin, such as https://api.example.com." },
      { status: 500 },
    );
  }

  const incomingUrl = new URL(request.url);
  const upstreamUrl = new URL(incomingUrl.pathname + incomingUrl.search, apiOrigin);
  try {
    // Pass redirects (e.g. Sign in with Microsoft) through to the browser.
    return await fetch(new Request(upstreamUrl, request), { redirect: "manual" });
  } catch {
    return Response.json(
      { detail: "The configured API service could not be reached." },
      { status: 502 },
    );
  }
}
