import { startHomeNavigation } from '@/lib/home-click-id';
import { beginNavigation } from '@/lib/navigation-transition';

export function onRouterTransitionStart(url: string) {
  startHomeNavigation(url);
  beginNavigation();
}
