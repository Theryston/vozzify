import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';

const bundle = pathToFileURL(`${process.cwd()}/`);
const { handler } = await import(new URL('index.mjs', bundle));
const path = '/robots.txt';
const response = await handler(
  {
    version: '2.0',
    rawPath: path,
    rawQueryString: '',
    headers: { host: 'vozzify.com', 'x-forwarded-proto': 'https' },
    requestContext: { http: { method: 'GET', path, sourceIp: '127.0.0.1' } },
    isBase64Encoded: false,
  },
  { getRemainingTimeInMillis: () => 25000 },
);
assert.equal(response.statusCode, 200);
const body = response.isBase64Encoded
  ? Buffer.from(response.body, 'base64').toString()
  : response.body;
assert.match(body, /Sitemap: https:\/\/vozzify\.com\/sitemap\.xml/);
const { default: redis } = await import(
  new URL('apps/web/cache-handlers/redis.ts', bundle)
);
const handlers = globalThis[Symbol.for('@next/cache-handlers-map')];
assert.equal(handlers.get('default'), redis);
assert.equal(handlers.get('remote'), redis);
