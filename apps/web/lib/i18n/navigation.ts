import { createNavigation } from 'next-intl/navigation';

import { IntentLink } from './intent-link';
import { routing } from './routing';

export const Link = IntentLink;

export const {
  getPathname,
  redirect,
  permanentRedirect,
  usePathname,
  useRouter,
} = createNavigation(routing);
