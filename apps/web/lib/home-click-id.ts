/** Adds the click id to a card's existing Track link without losing its query. */
export function withClickId(href: string, clickId: string): string {
  const url = new URL(href, 'https://vozzify.invalid');
  url.searchParams.set('clickId', clickId);
  return `${url.pathname}${url.search}${url.hash}`;
}

/** Reads the click id and returns the same URL with that tracking value removed. */
export function consumeClickId(href: string): {
  clickId: string | undefined;
  cleanHref: string;
} {
  const url = new URL(href, 'https://vozzify.invalid');
  const clickId = url.searchParams.get('clickId') ?? undefined;
  url.searchParams.delete('clickId');
  return {
    clickId,
    cleanHref: `${url.pathname}${url.search}${url.hash}`,
  };
}

type HomeClick = { cleanHref: string; clickId: string };
let nextClick: HomeClick | undefined;
let activeClick: HomeClick | undefined;

/**
 * The home tracker tags the anchor in the capture phase, including for a new
 * tab. Next's onNavigate only runs in this tab, where the clean Link href
 * can stay the cache key and the click can travel in memory instead.
 */
export function prepareHomeNavigation(link: HTMLAnchorElement): void {
  const { clickId, cleanHref } = consumeClickId(link.href);
  if (clickId === undefined) return;
  link.setAttribute('href', cleanHref);
  nextClick = { clickId, cleanHref };
}

/** Every transition, including history traversal, supersedes an unfinished one. */
export function startHomeNavigation(href: string): void {
  activeClick = nextClick?.cleanHref === href ? nextClick : undefined;
  nextClick = undefined;
}

export function takeHomeClick(cleanHref: string): string | undefined {
  if (activeClick?.cleanHref !== cleanHref) return undefined;
  const { clickId } = activeClick;
  activeClick = undefined;
  return clickId;
}
