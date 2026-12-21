'use client';

import { useLayoutEffect, useRef } from 'react';

/**
 * Next keeps recent pages in an Activity, including the list and its pages.
 * Remember the viewport alongside that list. A Link back to it is a push,
 * so browser history alone would only restore the position on Back.
 */
export function useListScroll() {
  const position = useRef<{ url: string; top: number } | null>(null);

  useLayoutEffect(() => {
    const remember = () => {
      position.current = { url: location.href, top: window.scrollY };
    };
    const saved = position.current;
    // Let the router finish its own scroll and focus handling first.
    const frame = requestAnimationFrame(() => {
      if (saved?.url === location.href && !location.hash) {
        window.scrollTo({ top: saved.top, behavior: 'instant' });
      }
      window.addEventListener('scroll', remember, { passive: true });
    });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('scroll', remember);
    };
  }, []);
}
