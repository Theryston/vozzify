import { afterEach, describe, expect, it, vi } from 'vitest';

import { beginNavigation, pendingFallback } from './navigation-transition';

describe('route loading feedback', () => {
  afterEach(() => {
    vi.runAllTimers();
    vi.useRealTimers();
  });

  it('only holds the fallback during the first 250 ms of a client navigation', async () => {
    vi.useFakeTimers();
    expect(pendingFallback()).toBeUndefined();
    beginNavigation();
    const pending = pendingFallback();
    expect(pending).toBeInstanceOf(Promise);
    vi.advanceTimersByTime(249);
    expect(pendingFallback()).toBe(pending);
    vi.advanceTimersByTime(1);
    await pending;
    expect(pendingFallback()).toBeUndefined();
  });

  it('gives a superseding navigation its own delay', () => {
    vi.useFakeTimers();
    beginNavigation();
    vi.advanceTimersByTime(200);
    beginNavigation();
    const second = pendingFallback();
    vi.advanceTimersByTime(50);
    expect(pendingFallback()).toBe(second);
    vi.advanceTimersByTime(200);
    expect(pendingFallback()).toBeUndefined();
  });
});
