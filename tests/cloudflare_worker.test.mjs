import assert from 'node:assert/strict';
import test from 'node:test';
import worker from '../deploy/cloudflare/worker.mjs';

const origin = 'https://vis.ontobase.ai';
const call = (path, env, init) => worker.fetch(new Request(origin + path, init), env);

test('the product entry uses the compiled index; private and unknown files never reach static storage', async () => {
  const paths = [];
  const env = { ASSETS: { fetch(request) { paths.push(new URL(request.url).pathname); return new Response('product'); } } };
  const home = await call('/', env);
  assert.equal(await home.text(), 'product');
  assert.equal(home.headers.get('Cache-Control'), 'no-store');
  assert.ok(!home.headers.get('Content-Security-Policy').includes('vis-media'));
  for (const path of ['/data/project.sqlite3', '/sources/1', '/models/private.glb', '/health.json', '/assets/backup.zip', '/api/unknown']) {
    assert.equal((await call(path, env)).status, 404);
  }
  assert.deepEqual(paths, ['/index.html']);
});

test('hashed public media preserves Range, HEAD, validators and missing-asset responses', async () => {
  const location = '/media/login-background-00000000abcd1234.mp4';
  const env = { ASSETS: { fetch(request) {
    assert.equal(request.headers.get('Range'), 'bytes=0-7');
    return new Response(request.method === 'HEAD' ? null : '12345678', {
      status: 206, headers: { 'Content-Range': 'bytes 0-7/24', ETag: '"fixed"' },
    });
  } } };
  for (const method of ['GET', 'HEAD']) {
    const res = await call(location, env, { method, headers: { Range: 'bytes=0-7' } });
    assert.equal(res.status, 206);
    assert.equal(res.headers.get('Content-Range'), 'bytes 0-7/24');
    assert.equal(res.headers.get('ETag'), '"fixed"');
    assert.match(res.headers.get('Cache-Control'), /immutable/);
    assert.equal(await res.text(), method === 'HEAD' ? '' : '12345678');
  }
  const missing = await call(location, { ASSETS: { fetch: () => new Response(null, { status: 404 }) } });
  assert.equal(missing.headers.get('Cache-Control'), 'no-store');
});

test('authenticated and denied API results travel through the private binding with no public cache', async () => {
  const path = '/api/workbench/objects/photos/content';
  const env = { WORKBENCH: { async fetch(req) {
    assert.equal(req.url, origin + path);
    assert.equal(req.headers.get('origin'), origin);
    assert.equal(await req.text(), '{"project":"fixture"}');
    return new Response(null, { status: 401, headers: { 'Set-Cookie': 'example=; HttpOnly; Secure' } });
  } } };
  const res = await call(path, env, { method: 'POST', headers: { Origin: origin }, body: '{"project":"fixture"}' });
  assert.equal(res.status, 401);
  assert.equal(res.headers.get('Cache-Control'), 'no-store');
  assert.match(res.headers.get('Set-Cookie'), /HttpOnly/);
  assert.equal((await call('/api/session', {})).status, 503);
});

test('health requires real backend readiness and records each independent release', async () => {
  for (const env of [{}, { WORKBENCH: { fetch: () => new Response('product') } }]) {
    assert.equal((await call('/health', env)).status, 503);
  }
  const backend = '2'.repeat(40), frontend = '1'.repeat(40);
  const env = { ONTOVIS_FRONTEND_RELEASE: frontend, WORKBENCH: {
    fetch: () => Response.json({ status: 'ok', backendRelease: backend }),
  } };
  assert.deepEqual(await (await call('/health', env)).json(), { status: 'ok', frontendRelease: frontend, backendRelease: backend });
  assert.equal(await (await call('/health', env, { method: 'HEAD' })).text(), '');
});
