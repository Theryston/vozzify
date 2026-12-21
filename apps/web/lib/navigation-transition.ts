const FALLBACK_DELAY_MS = 250;

let pending: Promise<void> | undefined;

/** Start the clock before fetching. Only a fallback ever waits for it. */
export function beginNavigation() {
  const current = new Promise<void>((resolve) => {
    setTimeout(() => {
      if (pending === current) pending = undefined;
      resolve();
    }, FALLBACK_DELAY_MS);
  });
  pending = current;
}

export function pendingFallback() {
  return pending;
}
