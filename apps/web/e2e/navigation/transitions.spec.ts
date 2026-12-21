import { expect, type Page, type Request, test } from '@playwright/test';

import { defaultAlbum } from '../fake-album-api-server';
import { defaultArtist } from '../fake-artist-api-server';
import { messages } from '../messages';

const albumUrl = `/pt-BR/albums/${defaultAlbum.id}`;
const artistUrl = `/pt-BR/artists/${defaultArtist.id}`;

function isArtistData(request: Request) {
  const headers = request.headers();
  return (
    new URL(request.url()).pathname === artistUrl &&
    headers.rsc === '1' &&
    !headers['next-router-prefetch']
  );
}

async function albumCredit(page: Page) {
  // Let Next finish preparing the loading UI and hydrating the link before interacting.
  const shell = page.waitForResponse((response) => {
    const request = response.request();
    const segment = request.headers()['next-router-segment-prefetch'];
    return (
      new URL(request.url()).pathname === artistUrl &&
      Boolean(segment?.includes('__PAGE__'))
    );
  });
  await page.goto(albumUrl);
  await (await shell).finished();
  const credit = page.getByRole('link', {
    name: defaultArtist.name,
    exact: true,
  });
  await expect(credit).toBeVisible();
  return credit;
}

test('preloads the artist on intent and opens the page without waiting for another response', async ({
  page,
}) => {
  const link = await albumCredit(page);
  const data = page.waitForResponse((response) =>
    isArtistData(response.request()),
  );
  await link.hover();
  expect((await data).ok()).toBe(true);
  await page.route('**/artists/**', (route) => route.abort());
  await link.click();
  await expect(
    page.getByRole('heading', { name: defaultArtist.name, level: 1 }),
  ).toBeVisible();
  await expect(page).toHaveURL(artistUrl);
});

test('keeps the album visible briefly, then shows the artist skeleton when data is slow', async ({
  page,
}) => {
  const release = Promise.withResolvers<void>();
  await page.route('**/artists/**', async (route) => {
    if (isArtistData(route.request())) await release.promise;
    await route.continue();
  });
  const link = await albumCredit(page);
  const data = page.waitForRequest(isArtistData);
  await link.focus();
  await data;
  const skeleton = page.getByRole('status', {
    name: messages['pt-BR'].artists.header.loading,
  });
  await page.keyboard.press('Enter');
  const album = page.getByRole('heading', { name: defaultAlbum.title });
  expect(await album.isVisible()).toBe(true);
  expect(await skeleton.isVisible()).toBe(false);
  await expect(skeleton).toBeVisible();
  release.resolve();
  await expect(
    page.getByRole('heading', { name: defaultArtist.name, level: 1 }),
  ).toBeVisible();
});
