import assert from 'node:assert/strict';
import test from 'node:test';
import { needsCloudFront, validateSettings } from '../settings.ts';

const base = {
  account: '123456789012',
  sshIp: '192.0.2.42',
  alerts: 'alerts@example.org',
};

test('Lightsail keeps the web off CloudFront even during a web plan', () => {
  for (const mode of ['public', 'restore']) {
    const settings = validateSettings({
      ...base,
      mode,
      webHosting: 'lightsail',
      previewDiff: true,
    });
    assert.equal(settings.mode, mode);
    assert.equal(settings.certificate, undefined);
    assert.equal(needsCloudFront(settings, 'deploy', 'normal'), false);
    assert.equal(needsCloudFront(settings, 'diff', 'normal'), false);
    assert.equal(needsCloudFront(settings, 'diff', 'web-plan'), false);
  }
});

test('CloudFront remains available with an explicit certificate at cutover', () => {
  const restored = validateSettings({ ...base, mode: 'restore' });
  assert.equal(restored.webHosting, 'cloudfront');
  assert.equal(needsCloudFront(restored, 'diff', 'web-plan'), true);
  assert.equal(needsCloudFront(restored, 'deploy', 'normal'), false);
  const config = { ...base, mode: 'public', webHosting: 'cloudfront' };
  assert.throws(() => validateSettings(config), /certificate/);
  const certificate = 'arn:aws:acm:us-east-1:123456789012:certificate/abc';
  const active = validateSettings({ ...config, certificate });
  assert.equal(active.certificate, certificate);
  assert.equal(needsCloudFront(active, 'deploy', 'normal'), true);
});

test('rejects preview and ambiguous hosting values before deployment', () => {
  assert.throws(() => validateSettings({ ...base, mode: 'preview' }));
  for (const webHosting of ['invalid', null, true]) {
    assert.throws(() =>
      validateSettings({ ...base, mode: 'restore', webHosting }),
    );
  }
});
