// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest';
import {
  prepareHomeNavigation,
  startHomeNavigation,
  takeHomeClick,
} from './home-click-id';

const path = '/pt-BR/tracks/song';

function clickedLink(clickId: string) {
  const link = document.createElement('a');
  link.href = `${path}?clickId=${clickId}`;
  return link;
}

describe('home click attribution during client navigation', () => {
  it('keeps the route stable and consumes each click once, including a repeat', () => {
    for (const id of ['first', 'second']) {
      const link = clickedLink(id);
      prepareHomeNavigation(link);
      expect(link.getAttribute('href')).toBe(path);
      startHomeNavigation(path);
      expect(takeHomeClick(path)).toBe(id);
      expect(takeHomeClick(path)).toBeUndefined();
    }
  });

  it('discards a superseded click even if history later returns to the same song', () => {
    prepareHomeNavigation(clickedLink('discarded'));
    startHomeNavigation(path);
    startHomeNavigation('/pt-BR');
    startHomeNavigation(path);
    expect(takeHomeClick(path)).toBeUndefined();
  });

  it('never attributes a different song or a plain Track link to the home', () => {
    prepareHomeNavigation(clickedLink('other'));
    startHomeNavigation('/pt-BR/tracks/other');
    expect(takeHomeClick('/pt-BR/tracks/other')).toBeUndefined();
    const link = document.createElement('a');
    link.href = path;
    prepareHomeNavigation(link);
    startHomeNavigation(path);
    expect(takeHomeClick(path)).toBeUndefined();
  });
});
