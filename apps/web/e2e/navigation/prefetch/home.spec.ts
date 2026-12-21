import { expect, test } from '@playwright/test';
import { VISITOR_ID_KEY } from '../../../lib/visitor-id';
import { setTrackMock } from '../../fake-track-api';
import {
  circularHero,
  circularTrack,
  installHomeMock,
  restoreHomeMocks,
} from '../../home-circular-fixtures';

test.afterAll(restoreHomeMocks);

test('prepares only the song the visitor points at, even in a row of visible links', async ({
  page,
}) => {
  const lead = circularHero('prefetch-lead', 'Featured song');
  const songs = [
    circularTrack('prefetch-chosen', 'Chosen song'),
    circularTrack('prefetch-neighbor', 'Neighbor song'),
  ];
  await setTrackMock({
    tracks: [lead.track, ...songs].map(({ id, title }) => ({
      id,
      title,
      processing: { status: 'COMPLETED' },
    })),
  });
  const row = {
    id: 'prefetch',
    layout: 'standard',
    title: { key: 'home.rows.newTracks', params: {} },
    items: songs,
  };
  await installHomeMock({ feeds: { en: [lead, row] } }, lead.id);

  const requested = new Set<string>();
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith('/en/tracks/')) requested.add(path);
  });
  await page.goto('/en');
  await page.waitForFunction(
    (key) => localStorage.getItem(key),
    VISITOR_ID_KEY,
  );
  await expect(
    page.getByRole('link', { name: /Neighbor song/ }),
  ).toBeInViewport();
  const destination = '/en/tracks/prefetch-chosen';
  const data = page.waitForResponse((response) => {
    const headers = response.request().headers();
    return (
      new URL(response.url()).pathname === destination &&
      headers.rsc === '1' &&
      !headers['next-router-prefetch']
    );
  });
  await page.getByRole('link', { name: /Chosen song/ }).hover();
  expect((await data).ok()).toBe(true);
  expect([...requested]).toEqual([destination]);
});
