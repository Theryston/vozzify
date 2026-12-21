// @vitest-environment happy-dom

import { Activity, act, createElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useListScroll } from './use-list-scroll';

function List() {
  useListScroll();
  return null;
}

let root: Root;

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.useFakeTimers({
    toFake: ['requestAnimationFrame', 'cancelAnimationFrame'],
  });
  root = createRoot(document.createElement('div'));
});

afterEach(async () => {
  await act(() => root.unmount());
  vi.useRealTimers();
  document.documentElement.scrollTop = 0;
  history.replaceState(null, '', '/');
});

async function navigate(path: string, mode: 'hidden' | 'visible') {
  history.replaceState(null, '', path);
  const props = { mode, children: createElement(List) };
  await act(() => root.render(createElement(Activity, props)));
}

function scroll(top: number) {
  document.documentElement.scrollTop = top;
  window.dispatchEvent(new Event('scroll'));
}

async function leaveList(path: string) {
  await navigate(path, 'visible');
  vi.advanceTimersToNextFrame();
  scroll(120);
  scroll(850);
  await navigate('/en/tracks/song', 'hidden');
  scroll(30);
}

describe('useListScroll', () => {
  it('restores the last list position after the router scrolls, ignoring scrolls on the song', async () => {
    await leaveList('/en');
    const scrollTo = vi.spyOn(window, 'scrollTo');
    await navigate('/en', 'visible');
    expect(scrollTo).not.toHaveBeenCalled();
    scroll(0);
    vi.advanceTimersToNextFrame();
    expect(scrollTo).toHaveBeenCalledExactlyOnceWith({
      top: 850,
      behavior: 'instant',
    });
    expect(window.scrollY).toBe(850);
  });

  it.each([
    ['/en/search?q=one', '/en/search?q=two'],
    ['/en#main', '/en#main'],
  ])('leaves the router position intact from %s to %s', async (from, to) => {
    await leaveList(from);
    await navigate(to, 'visible');
    vi.advanceTimersToNextFrame();
    expect(window.scrollY).toBe(30);
  });

  it('cancels a pending restoration when the user leaves again before paint', async () => {
    await leaveList('/en');
    await navigate('/en', 'visible');
    await navigate('/en/tracks/other', 'hidden');
    vi.advanceTimersToNextFrame();
    expect(window.scrollY).toBe(30);
    scroll(60);
    await navigate('/en', 'visible');
    vi.advanceTimersToNextFrame();
    expect(window.scrollY).toBe(850);
  });
});
