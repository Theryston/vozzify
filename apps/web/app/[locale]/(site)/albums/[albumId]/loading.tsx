import { NavigationFallback } from '@/components/navigation-fallback';
import { AlbumHeaderSkeleton } from '@/features/albums/components/album-header-skeleton';

/** Same-dimension header skeleton while the album header streams in. */
export default function AlbumLoading() {
  return (
    <NavigationFallback>
      <AlbumHeaderSkeleton />
    </NavigationFallback>
  );
}
