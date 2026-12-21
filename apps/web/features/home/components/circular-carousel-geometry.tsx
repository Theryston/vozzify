'use client';

import {
  type Dispatch,
  type MutableRefObject,
  type SetStateAction,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';

import { focusedTrackId } from './circular-carousel-focus';

const EDGE_TOLERANCE = 2;
type LoopingUpdate = {
  track: HTMLUListElement;
  looping: boolean;
  exhausted: boolean;
  setLooping: (looping: boolean) => void;
  setCentered: (centered: boolean) => void;
  transitionFocus: MutableRefObject<string | undefined>;
};

export function segmentWidth(track: HTMLUListElement): number | undefined {
  const children = Array.from(track.children);
  const itemsPerSegment = children.length / 3;
  if (!Number.isInteger(itemsPerSegment) || itemsPerSegment === 0) {
    return undefined;
  }
  const first = children[0];
  const second = children[itemsPerSegment];
  if (!first || !second) return undefined;
  return (
    second.getBoundingClientRect().left - first.getBoundingClientRect().left
  );
}

function recenter(
  track: HTMLUListElement,
  setCenter: Dispatch<SetStateAction<number>>,
): void {
  const segmentStart = segmentWidth(track);
  if (segmentStart === undefined || segmentStart <= 0) return;
  const segmentEnd = segmentStart * 2;
  if (track.scrollLeft < segmentStart - track.clientWidth) {
    track.scrollLeft += segmentStart;
    setCenter((center) => (center + 2) % 3);
  } else if (track.scrollLeft > segmentEnd) {
    track.scrollLeft -= segmentStart;
    setCenter((center) => (center + 1) % 3);
  }
}

function updateLooping({
  track,
  looping,
  exhausted,
  setLooping,
  setCentered,
  transitionFocus,
}: LoopingUpdate): void {
  // A hidden Activity has no dimensions. Keep the carousel and scroll
  // offset intact until it can actually be measured again.
  if (track.clientWidth === 0) return;
  const width = segmentWidth(track);
  const contentWidth = looping ? width : track.scrollWidth;
  const overflow =
    contentWidth !== undefined &&
    contentWidth - track.clientWidth > EDGE_TOLERANCE;
  const shouldLoop = exhausted && overflow;
  if (shouldLoop === looping) return;
  // Read focus before switching keys can remove the focused DOM link.
  transitionFocus.current = focusedTrackId(track, document.activeElement);
  setLooping(shouldLoop);
  setCentered(false);
}

function centerOnMiddleCopy(track: HTMLUListElement): void {
  const first = track.firstElementChild;
  const middle = track.querySelector<HTMLElement>(
    '[data-carousel-copy="middle"]',
  );
  if (!first || !middle) return;
  const trackLeft = track.getBoundingClientRect().left;
  const firstOffset = first.getBoundingClientRect().left - trackLeft;
  const middleOffset = middle.getBoundingClientRect().left - trackLeft;
  track.scrollLeft += middleOffset - firstOffset;
}

function useLoopingObservation(
  trackRef: MutableRefObject<HTMLUListElement | null>,
  {
    looping,
    exhausted,
    setLooping,
    setCentered,
    transitionFocus,
  }: Omit<LoopingUpdate, 'track'>,
): void {
  useEffect(() => {
    const track = trackRef.current;
    if (!track) return;
    const update = () =>
      updateLooping({
        track,
        looping,
        exhausted,
        setLooping,
        setCentered,
        transitionFocus,
      });
    update();
    const resizeObserver =
      typeof ResizeObserver === 'undefined'
        ? undefined
        : new ResizeObserver(update);
    resizeObserver?.observe(track);
    const contents = new MutationObserver(update);
    contents.observe(track, { childList: true });
    return () => {
      resizeObserver?.disconnect();
      contents.disconnect();
    };
  }, [exhausted, looping, setCentered, setLooping, trackRef, transitionFocus]);
}

export function useLooping(
  trackRef: MutableRefObject<HTMLUListElement | null>,
  exhausted: boolean,
): {
  looping: boolean;
  centered: boolean;
  transitionFocus: MutableRefObject<string | undefined>;
} {
  const [looping, setLooping] = useState(false);
  const [centered, setCentered] = useState(false);
  const transitionFocus = useRef<string | undefined>(undefined);
  useLayoutEffect(() => {
    const track = trackRef.current;
    // Revealing an Activity replays layout effects with the prior scrollLeft.
    if (!track || !looping || centered) return;
    centerOnMiddleCopy(track);
    setCentered(true);
  }, [centered, looping, trackRef]);
  useLoopingObservation(trackRef, {
    looping,
    exhausted,
    setLooping,
    setCentered,
    transitionFocus,
  });
  return { looping, centered, transitionFocus };
}

export function useRecenterOnScroll(
  trackRef: MutableRefObject<HTMLUListElement | null>,
  looping: boolean,
  setCenter: Dispatch<SetStateAction<number>>,
): void {
  const offset = useRef<number | undefined>(undefined);
  useLayoutEffect(() => {
    const track = trackRef.current;
    if (!track || !looping) {
      offset.current = undefined;
      return;
    }
    // History can reset a hidden scroller to zero while React preserves
    // the logical copy. Restore its position before the row is painted.
    if (offset.current !== undefined) track.scrollLeft = offset.current;
    offset.current = track.scrollLeft;
    const update = () => {
      if (!track.clientWidth) return;
      recenter(track, setCenter);
      offset.current = track.scrollLeft;
    };
    track.addEventListener('scroll', update, { passive: true });
    return () => track.removeEventListener('scroll', update);
  }, [looping, setCenter, trackRef]);
}
