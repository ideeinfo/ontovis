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

async function videoRange(request, response) {
  if (response.status !== 200) return response;
  const headers = new Headers(response.headers);
  headers.set('Accept-Ranges', 'bytes');
  const range = /^bytes=(\d*)-(\d*)$/i.exec(request.headers.get('Range') || '');
  const validator = request.headers.get('If-Range');
  const matches = !validator || (validator.startsWith('"') && validator === headers.get('ETag'))
    || Date.parse(validator) === Date.parse(headers.get('Last-Modified'));
  if (request.method !== 'GET' || !range || !(range[1] || range[2]) || !matches) {
    return new Response(response.body, { headers });
  }
  // The build bounds public login videos at 12 MiB. Private project media bypass this path.
  const video = await response.blob();
  const start = range[1] ? Number(range[1]) : Math.max(0, video.size - Number(range[2]));
  const end = range[1] && range[2] ? Math.min(Number(range[2]), video.size - 1) : video.size - 1;
  if (start > end || start >= video.size) {
    headers.set('Content-Range', `bytes */${video.size}`);
    headers.set('Content-Length', '0');
    return new Response(null, { status: 416, headers });
  }
  headers.set('Content-Range', `bytes ${start}-${end}/${video.size}`);
  headers.set('Content-Length', String(end - start + 1));
  return new Response(video.slice(start, end + 1), { status: 206, headers });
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
    let response = await env.ASSETS.fetch(file);
    if (loginMedia.test(pathname) && pathname.endsWith('.mp4')) response = await videoRange(request, response);
    return serve(response, immutable && [200, 206, 304].includes(response.status) ? 'public, max-age=31536000, immutable' : 'no-store');
  },
};
