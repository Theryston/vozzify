import { expect, test } from '@playwright/test';

import { messages } from '../messages';

test.use({ javaScriptEnabled: false });

for (const locale of ['en', 'pt-BR'] as const) {
  for (const path of ['artists/missing-resource-ui', 'not-found']) {
    test(`serves the 404 message and recovery links before hydration for /${locale}/${path}`, async ({
      page,
    }) => {
      const response = await page.goto(`/${locale}/${path}`);
      const copy = messages[locale].notFound;
      expect(response?.status()).toBe(404);
      expect(
        await page
          .getByRole('heading', { name: `404 ${copy.title}` })
          .isVisible(),
      ).toBe(true);
      await expect(
        page.getByRole('link', { name: copy.homeLabel }),
      ).toHaveAttribute('href', `/${locale}`);
    });
  }
}
