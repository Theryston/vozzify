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
 * Let Next prepare the shell in view unless even that would trigger a
 * resource lookup per card. Prefetch the full destination on intent.
 */
export function IntentLink({
  prefetch,
  prefetchOnIntentOnly = false,
  onPointerEnter,
  onPointerLeave,
  onBlur,
  onFocus,
  children,
  ...props
}: ComponentProps<typeof LocalizedLink> & { prefetchOnIntentOnly?: boolean }) {
  const [intent, setIntent] = useState(false);
  const inView = prefetchOnIntentOnly ? false : null;
  return (
    <LocalizedLink
      {...props}
      prefetch={prefetch ?? (intent ? true : inView)}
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
