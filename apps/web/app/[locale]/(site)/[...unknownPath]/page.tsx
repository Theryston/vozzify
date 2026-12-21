import { notFound } from 'next/navigation';

import { NotFoundPage } from '@/components/not-found-page';

/**
 * The proxy sets a 404 before rewriting missing resources here. Render its
 * destination in the request so the status survives and visitors can use
 * the recovery links even before the client scripts run. Throwing notFound
 * for the generated path leaves the error document empty until hydration.
 */
export const instant = false;

export function generateStaticParams() {
  // Prebuilding the rewrite destination would cache a 200 status with it.
  return [{ unknownPath: ['unknown'] }];
}

export default async function UnknownPath({
  params,
}: PageProps<'/[locale]/[...unknownPath]'>) {
  const { unknownPath } = await params;
  if (unknownPath.length !== 1 || unknownPath[0] !== 'not-found') notFound();
  return <NotFoundPage />;
}
