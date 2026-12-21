import { expect, test } from '@playwright/test';

import { VISITOR_ID_KEY } from '../../../lib/visitor-id';
import { ADA, mockAuthApi } from '../../auth-api-mock';
import { defaultHomeRows } from '../../fake-home-api';
import { setTrackMock } from '../../fake-track-api';
import {
  circularHero,
  installHomeMock,
  restoreHomeMocks,
} from '../../home-circular-fixtures';
import { messages } from '../../messages';

test.afterAll(restoreHomeMocks);

test('returns to the same feed position and reopens a song while route responses are stalled', async ({
  page,
}) => {
  const id = 'default-en-4-0';
  const title = 'Default song 4-0';
  await setTrackMock({
    tracks: [{ id, title, processing: { status: 'COMPLETED' } }],
  });
  const lead = circularHero('remember-home', 'Remember this home');
  await installHomeMock(
    {
      feeds: { en: [lead, ...defaultHomeRows('en').slice(1)] },
    },
    lead.id,
  );
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/en');
  await page.waitForFunction(
    (key) => localStorage.getItem(key),
    VISITOR_ID_KEY,
  );
  const song = page.getByRole('link', { name: new RegExp(title) });
  await song.scrollIntoViewIfNeeded();
  const y = await page.evaluate(() => scrollY);
  expect(y).toBeGreaterThan(0);
  await song.click();
  const heading = page.getByRole('heading', { name: title, level: 1 });
  await expect(heading).toBeVisible();

  const resume = Promise.withResolvers<void>();
  await page.route('**/en**', async (route) => {
    if (route.request().headers().rsc === '1') await resume.promise;
    await route.continue();
  });
  try {
    await page.getByRole('link', { name: messages.en.header.home }).click();
    await expect(song).toBeInViewport();
    await expect.poll(() => page.evaluate(() => scrollY)).toBe(y);
    await song.click();
    await expect(heading).toBeVisible();
    await page.goBack();
    await expect(song).toBeInViewport();
  } finally {
    resume.resolve();
  }
});

test('signing out discards the personal feed in the same tab', async ({
  page,
  context,
  baseURL,
}) => {
  const guest = circularHero('public-home', 'Public selection');
  const personal = circularHero('personal-home', 'Personal selection');
  await installHomeMock(
    {
      feeds: { en: [guest] },
      personal: { en: [personal] },
    },
    guest.id,
  );
  await mockAuthApi(page, { user: { ...ADA, username: 'ada' } });
  const name = 'vozzify.session_token';
  await context.addCookies([{ name, value: 'fixture', url: String(baseURL) }]);
  await page.goto('/en');
  const mine = page.getByRole('heading', { name: personal.track.title });
  await expect(mine).toBeVisible();
  const account = messages.en.header.account;
  await page.getByRole('button', { name: account.accountMenu }).click();
  // The browser auth mock and the server feed fixture use distinct sessions.
  await context.clearCookies({ name });
  await page.getByRole('menuitem', { name: account.signOut }).click();
  await expect(
    page.getByRole('heading', { name: guest.track.title }),
  ).toBeVisible();
  await expect(mine).toBeHidden();
});
