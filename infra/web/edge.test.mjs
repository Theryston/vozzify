import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';
import { Script } from 'node:vm';
import { createWeb } from '../web.ts';

globalThis.sst = {
  aws: {
    Nextjs: class {
      constructor(_name, args) {
        this.injection = args.edge.viewerRequest.injection;
      }
    },
  },
};
const { injection } = createWeb({ domainCertificate: 'fixture' });
const guard = new Script(`(function(event) { ${injection} })(event)`);

function request(ip, changes = {}) {
  const headers = {
    host: { value: 'vozzify.com' },
    'cf-connecting-ip': { value: '104.16.0.1' },
    'x-forwarded-for': { value: '104.16.0.1' },
    'x-vozzify-authorization': { value: 'spoofed' },
  };
  const event = {
    viewer: { ip },
    request: { method: 'POST', uri: '/api/revalidate', headers, ...changes },
  };
  const response = guard.runInNewContext({ event });
  return { response, headers: event.request.headers };
}

test('Cloudflare proxy address and host are required despite spoofed headers', () => {
  for (const ip of [
    '192.0.2.42',
    '104.15.255.255',
    '104.28.0.0',
    '2a06:98c8::1',
    '2606:4701::1',
    '::ffff:104.16.0.1',
  ]) {
    assert.equal(request(ip).response.statusCode, 403, ip);
  }
  const headers = { host: { value: 'preview.cloudfront.net' } };
  assert.equal(request('104.16.0.1', { headers }).response.statusCode, 403);
});

test('published network boundaries pass for Cloudflare IPv4 and IPv6', () => {
  for (const ip of [
    '104.16.0.0',
    '104.27.255.255',
    '173.245.48.1',
    '2400:cb00::1',
    '2606:4700::1',
    '2803:f800::1',
    '2405:b500::1',
    '2405:8100::1',
    '2a06:98c0::1',
    '2A06:98C7:ffff::1',
    '2c0f:f248::1',
  ]) {
    const result = request(ip);
    assert.equal(result.response, undefined, ip);
    assert.equal(result.headers['x-vozzify-authorization'], undefined);
  }
});

test('only the revalidation POST can relay one original authorization value', () => {
  const forwarded = 'x-vozzify-authorization';
  const headers = {
    host: { value: 'vozzify.com' },
    authorization: { value: 'Bearer fixture' },
    [forwarded]: { value: 'spoofed' },
  };
  const result = request('104.16.0.1', { headers: { ...headers } });
  assert.equal(result.headers[forwarded].value, 'Bearer fixture');
  for (const change of [{ uri: '/another' }, { method: 'GET' }]) {
    const other = request('104.16.0.1', { headers: { ...headers }, ...change });
    assert.equal(other.headers[forwarded], undefined);
  }
  headers.authorization.multiValue = [{ value: 'Bearer second' }];
  assert.equal(
    request('104.16.0.1', { headers }).headers[forwarded],
    undefined,
  );
});

test('production code including the installed SST router fits CloudFront', () => {
  const platform = new URL('../.sst/platform/', import.meta.url);
  const { transformSync } = createRequire(new URL('package.json', platform))(
    'esbuild',
  );
  const source = (name) =>
    readFileSync(new URL(`src/components/aws/${name}.ts`, platform), 'utf8');
  const router = source('router');
  const fragment = (prefix) => router.split(prefix)[1].split('`;')[0];
  const block = fragment('export const CF_BLOCK_CLOUDFRONT_URL_INJECTION = `');
  const route = fragment('export const CF_ROUTER_INJECTION = minify`').replace(
    /\$\{CLOUDFRONT_FUNCTION_SAFE_HEADER_LIMIT\}/,
    '9728',
  );
  // Mirror SST 4.17.2 src/util/minify.ts and its 4-character KV namespace.
  const minified = transformSync(route, {
    minifyWhitespace: true,
    minifySyntax: true,
    target: 'es2018',
  }).code;
  const full = source('ssr-site')
    .split('code: interpolate`')[1]
    .split('`,')[0]
    .replace(/\$\{userInjection\}/, injection)
    .replace(/\$\{blockCloudfrontUrlInjection\}/, block)
    .replace(/\$\{CF_ROUTER_INJECTION\}/, minified)
    .replace(/\$\{kvNamespace\}/, 'abcd');
  assert.ok(full.includes(injection) && full.includes('function routeSite'));
  assert.ok(Buffer.byteLength(full) <= 10240);
});
