import type { Metadata } from 'next';
import { getTranslations } from 'next-intl/server';

import { NotFoundPage } from '@/components/not-found-page';

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations('notFound');

  // Next already emits a noindex tag for a 404 response.
  return {
    title: t('metaTitle'),
    description: t('metaDescription'),
  };
}

export default function NotFound() {
  return <NotFoundPage />;
}
