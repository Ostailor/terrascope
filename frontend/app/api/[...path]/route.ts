// Keep the browser on one origin and resolve the API host at request time.
// Never forward user cookies, credentials, a client-supplied Host or redirects.
export const dynamic = "force-dynamic";

async function proxy(request: Request) {
  const incoming = new URL(request.url);
  if (!incoming.pathname.startsWith("/api/")) {
    return Response.json({ detail: "Unknown API route" }, { status: 404 });
  }

  try {
    const target = new URL(process.env.API_ORIGIN || "http://127.0.0.1:8000");
    if (!["http:", "https:"].includes(target.protocol) || target.username || target.password) {
      throw new Error("Invalid API_ORIGIN");
    }
    target.pathname = incoming.pathname;
    target.search = incoming.search;
    const headers = new Headers();
    for (const name of ["content-type", "if-none-match", "if-modified-since"]) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }

    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body: request.method === "POST" ? await request.arrayBuffer() : undefined,
      signal: request.signal,
      cache: "no-store",
      redirect: "error",
    });
    // fetch decompresses response bodies. Next.js handles downstream compression.
    const responseHeaders = new Headers();
    for (const name of ["content-type", "cache-control", "etag", "last-modified"]) {
      const value = upstream.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
  } catch {
    return Response.json({ detail: "TerraScope API unavailable" }, { status: 502 });
  }
}

export { proxy as GET, proxy as POST };
