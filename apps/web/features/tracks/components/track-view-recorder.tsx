'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { SessionUserBoundary } from '@/features/auth/components/session-user';
import { consumeClickId, takeHomeClick } from '@/lib/home-click-id';
import { getOrCreateVisitorId } from '@/lib/visitor-id';

import { useTrackView } from '../hooks/use-track-view';

type Visit = {
  clickId: string | undefined;
  visitorId: string | undefined;
};

function RecordView({
  trackId,
  signedIn,
  clickId,
  visitorId,
}: Visit & {
  trackId: string;
  signedIn: boolean;
}) {
  useTrackView(trackId, signedIn, clickId, visitorId);
  return null;
}

/**
 * Counts the visit to the Track page. It waits for the session to be known, so
 * a signed-in User is on the view from the start; it renders nothing.
 */
export function TrackViewRecorder({ trackId }: { trackId: string }) {
  // A new push can reuse the entire practice page. Give just the recorder
  // a fresh identity while preserving the original visit on back/forward.
  const { bfcacheId } = useRouter();
  return <TrackVisit key={bfcacheId} trackId={trackId} />;
}

function TrackVisit({ trackId }: { trackId: string }) {
  const [visit, setVisit] = useState<Visit>();
  const read = useRef(false);
  useEffect(() => {
    // Both Strict Mode and a restored Activity can run the effect again.
    if (read.current) return;
    read.current = true;
    const { clickId: found, cleanHref } = consumeClickId(window.location.href);
    if (found !== undefined) {
      window.history.replaceState(window.history.state, '', cleanHref);
    }
    const clickId = found ?? takeHomeClick(cleanHref);
    try {
      setVisit({
        clickId,
        visitorId: getOrCreateVisitorId(window.localStorage),
      });
    } catch {
      setVisit({ clickId, visitorId: undefined });
    }
  }, []);
  if (!visit) return null;
  return (
    <SessionUserBoundary
      render={(user, loading) =>
        loading ? null : (
          <RecordView trackId={trackId} signedIn={user !== null} {...visit} />
        )
      }
    />
  );
}
