'use client';

import { type ReactNode, use } from 'react';

import { pendingFallback } from '@/lib/navigation-transition';

/**
 * Suspend the placeholder, never the destination. During a transition React
 * can keep the previous screen until the content or the deadline wins.
 * Direct requests and server renders have no pending client navigation.
 */
export function NavigationFallback({ children }: { children: ReactNode }) {
  const pending = pendingFallback();
  if (pending) use(pending);
  return children;
}
