// @vitest-environment happy-dom

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, createElement, StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { expect, it, vi } from 'vitest';
import { postTrackView } from '../track-view-query';
import { useTrackView } from './use-track-view';

vi.mock('next-intl', () => ({ useLocale: () => 'pt-BR' }));
vi.mock('../track-view-query', () => ({ postTrackView: vi.fn() }));

type Visit = { signedIn: boolean; clickId?: string; visitorId?: string };

function Recorder({ signedIn, clickId, visitorId }: Visit) {
  useTrackView('song', signedIn, clickId, visitorId);
  return null;
}

it('counts each home click once under Strict Mode and attaches the latest view on sign-in', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const client = new QueryClient();
  const root = createRoot(document.createElement('div'));
  const render = async (visit: Visit) => {
    const child = createElement(Recorder, visit);
    const provider = createElement(QueryClientProvider, { client }, child);
    await act(() => root.render(createElement(StrictMode, null, provider)));
  };
  const first = { clickId: 'first', visitorId: 'visitor' };
  const second = { ...first, clickId: 'second' };
  vi.mocked(postTrackView)
    .mockResolvedValueOnce('first-view')
    .mockResolvedValue('second-view');
  try {
    await render({ ...first, signedIn: false });
    await render({ ...first, signedIn: false });
    await render({ ...second, signedIn: false });
    await render({ ...second, signedIn: true });
    await render({ signedIn: true });
    expect(vi.mocked(postTrackView).mock.calls).toEqual([
      ['song', undefined, 'pt-BR', first],
      ['song', undefined, 'pt-BR', second],
      ['song', 'second-view', undefined, second],
    ]);
  } finally {
    await act(() => root.unmount());
    client.clear();
    sessionStorage.clear();
    vi.unstubAllGlobals();
  }
});
