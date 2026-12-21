'use client';

import { useLinkStatus } from 'next/link';
import { createNavigation } from 'next-intl/navigation';
import { type ComponentProps, useState } from 'react';

import { routing } from './routing';

const { Link: LocalizedLink } = createNavigation(routing);

function PendingIndicator() {
  const { pending } = useLinkStatus();
  return pending ? <span hidden data-navigation-pending="" /> : null;
}

/**
 * Let Next prepare the shell in view. Only fetch the whole destination
 * when someone points at it, touches it or tabs to it. In particular a
 * carousel should never fetch practice data for every song it contains.
 */
export function IntentLink({
  prefetch,
  onPointerEnter,
  onPointerLeave,
  onBlur,
  onFocus,
  children,
  ...props
}: ComponentProps<typeof LocalizedLink>) {
  const [intent, setIntent] = useState(false);
  return (
    <LocalizedLink
      {...props}
      prefetch={prefetch ?? (intent ? true : null)}
      onPointerEnter={(event) => {
        onPointerEnter?.(event);
        setIntent(true);
      }}
      onPointerLeave={(event) => {
        onPointerLeave?.(event);
        setIntent(false);
      }}
      onBlur={(event) => {
        onBlur?.(event);
        setIntent(false);
      }}
      onFocus={(event) => {
        onFocus?.(event);
        setIntent(true);
      }}
    >
      {children}
      <PendingIndicator />
    </LocalizedLink>
  );
}
