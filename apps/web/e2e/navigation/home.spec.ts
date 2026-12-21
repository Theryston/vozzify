import { expect, type Page, test } from '@playwright/test';
import type { HomeItemClickEvent, RecordEventsBody } from '@vozzify/contracts';

import { VISITOR_ID_KEY } from '../../lib/visitor-id';
import { setTrackMock } from '../fake-track-api';
import {
  circularHero,
  circularTrack,
  installHomeMock,
  restoreHomeMocks,
} from '../home-circular-fixtures';
import { messages } from '../messages';
import { mockViewsApi } from '../views-api-mock';

const track = circularTrack('home-navigation-song', 'Home navigation song');

async function installFeed() {
  const { id, title, artistCredit, durationMs } = track;
  await setTrackMock({
    tracks: [
      {
        id,
        title,
        artistCredit,
        durationMs,
        processing: { status: 'COMPLETED' },
        notes: [{ pitch: 64, start: 2, end: 3 }],
      },
    ],
  });
  const en = [
    circularHero(id, title),
    ...['standard', 'ranked'].map((layout) => ({
      id: layout,
      layout,
      title: { key: 'home.rows.newTracks', params: {} },
      items: [track],
    })),
  ];
  await installHomeMock({ feeds: { en } }, id);
}

async function captureClicks(page: Page) {
  const clicks: HomeItemClickEvent[] = [];
  await page.route('**/v1/events', async (route) => {
    if (route.request().method() === 'POST') {
      const { events } = route.request().postDataJSON() as RecordEventsBody;
      clicks.push(
        ...events.filter((event) => event.type === 'home.item_click'),
      );
    }
    await route.fulfill({ status: 204 });
  });
  return clicks;
}

test.afterAll(restoreHomeMocks);

test('reopens the same Track from each home layout in one document and attributes each view to its click', async ({
  page,
}) => {
  await installFeed();
  const clicks = await captureClicks(page);
  const views = await mockViewsApi(page);
  await page.goto('/en');
  // The home tracker loads after hydration and creates the visitor on startup.
  await page.waitForFunction(
    (key) => localStorage.getItem(key),
    VISITOR_ID_KEY,
  );
  const timeOrigin = await page.evaluate(() => performance.timeOrigin);
  const rows = ['standard', 'standard', track.id, 'ranked'];
  for (const [index, rowId] of rows.entries()) {
    const row = page.locator(`[data-home-row-id="${rowId}"]`);
    await row.getByRole('link').click();
    await expect(page).toHaveURL(`/en/tracks/${track.id}`);
    await expect(
      page.getByRole('heading', { name: track.title }),
    ).toBeVisible();
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(timeOrigin);
    await expect
      .poll(() => clicks[index])
      .toMatchObject({
        rowId,
        itemId: track.id,
        clickId: expect.any(String),
      });
    await expect
      .poll(() => views.posts[index])
      .toMatchObject({
        trackId: track.id,
        body: { clickId: clicks[index]?.clickId },
      });
    await page.getByRole('link', { name: messages.en.header.home }).click();
    await expect(page).toHaveURL('/en');
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(timeOrigin);
  }
  expect(new Set(clicks.map((click) => click.clickId)).size).toBe(rows.length);
  expect(views.posts).toHaveLength(rows.length);
});
