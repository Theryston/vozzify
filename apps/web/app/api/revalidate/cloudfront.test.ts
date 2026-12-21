import { revalidateTag } from 'next/cache';
import { expect, it, vi } from 'vitest';

import { POST } from './route';

vi.mock('server-only', () => ({}));
vi.mock('next/cache', () => ({ revalidateTag: vi.fn() }));

const secret = 'test-revalidation-bearer-for-cloudfront';

it.each([
  [`Bearer ${secret}`, 200],
  ['Bearer invalid', 401],
])(
  'validates the original bearer on a signed request (%#)',
  async (value, status) => {
    vi.stubEnv('API_URL', 'http://api.test');
    vi.stubEnv('REVALIDATE_SECRET', secret);
    vi.clearAllMocks();
    const response = await POST(
      new Request('https://web.test/api/revalidate', {
        method: 'POST',
        headers: {
          authorization: 'AWS4-HMAC-SHA256 example',
          'x-vozzify-authorization': value,
        },
        body: JSON.stringify({ tags: ['home'] }),
      }),
    );
    expect(response.status).toBe(status);
    expect(revalidateTag).toHaveBeenCalledTimes(status === 200 ? 1 : 0);
  },
);
