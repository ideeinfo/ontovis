// Static files are built specifically for production. The workbench API runs as a private service.
const asset = /^\/assets\/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8}\.(?:js|css|png|webp|jpe?g|svg|woff2?)$/;
const loginMedia = /^\/media\/login-background(?:-poster)?-[a-f0-9]{16}\.(?:mp4|webp)$/;
const policy = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data: https://tile.openstreetmap.org; media-src 'self'; connect-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'";

function serve(response, cache = 'no-store') {
  const result = new Response(response.body, response);
  result.headers.set('Cache-Control', cache);
  result.headers.set('X-Content-Type-Options', 'nosniff');
  result.headers.set('Content-Security-Policy', policy);
  result.headers.set('X-Robots-Tag', 'noindex, nofollow');
  return result;
}

function unavailable() {
  return serve(Response.json({ status: 'unavailable', code: 'WORKBENCH_UNAVAILABLE' }, { status: 503 }));
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    const read = request.method === 'GET' || request.method === 'HEAD';
    const health = pathname === '/health';
    const api = /^\/api\/(?:session(?:\/(?:login|logout))?|workbench\/.+)$/.test(pathname);
    if (health || api) {
      if (!(read || (api && request.method === 'POST'))) return serve(new Response(null, { status: 405 }));
      try {
        if (health) {
          const response = await env.WORKBENCH.fetch(new Request(request.url, { headers: { Accept: 'application/json' } }));
          if (!response.ok) return unavailable();
          const ready = await response.json();
          const commit = /^[0-9a-f]{40}$/;
          if (ready.status !== 'ok' || !commit.test(ready.backendRelease) || !commit.test(env.ONTOVIS_FRONTEND_RELEASE)) return unavailable();
          return serve(new Response(request.method === 'HEAD' ? null : JSON.stringify({
            status: 'ok', frontendRelease: env.ONTOVIS_FRONTEND_RELEASE,
            backendRelease: ready.backendRelease, sourceRelease: ready.sourceRelease,
          }), { headers: { 'Content-Type': 'application/json' } }));
        }
        return serve(await env.WORKBENCH.fetch(request));
      } catch {
        return unavailable();
      }
    }
    if (!read) return serve(new Response(null, { status: 405 }));
    const immutable = asset.test(pathname) || loginMedia.test(pathname);
    if (!immutable && !['/', '/index.html', '/login-media-manifest.json', '/model-thumbnail-renderer.js'].includes(pathname)) {
      return serve(new Response(null, { status: 404 }));
    }
    const file = pathname === '/' ? new Request(new URL('/index.html', request.url), request) : request;
    const response = await env.ASSETS.fetch(file);
    return serve(response, immutable && [200, 206, 304].includes(response.status) ? 'public, max-age=31536000, immutable' : 'no-store');
  },
};
