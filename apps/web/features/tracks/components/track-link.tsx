'use client';

import { type ReactNode, useRef } from 'react';

import { prepareHomeNavigation } from '@/lib/home-click-id';
import { Link } from '@/lib/i18n/navigation';

export function TrackLink({
  trackId,
  ...props
}: {
  trackId: string;
  className: string;
  children: ReactNode;
}) {
  const link = useRef<HTMLAnchorElement>(null);
  return (
    <Link
      {...props}
      ref={link}
      href={`/tracks/${trackId}`}
      prefetchOnIntentOnly
      onNavigate={() => {
        if (link.current) prepareHomeNavigation(link.current);
      }}
    />
  );
}
