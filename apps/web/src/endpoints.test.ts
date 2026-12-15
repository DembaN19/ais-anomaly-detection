import { describe, expect, it } from 'vitest';
import { safeExternalUrl, wsUrl } from './endpoints';

describe('safeExternalUrl', () => {
  it.each([
    ['https://sanctionssearch.ofac.treas.gov/x', 'https://sanctionssearch.ofac.treas.gov/x'],
    ['javascript:alert(1)', null],
    ['data:text/html,<script>', null],
    ['http://example.org', null],
    ['not a url', null],
    [null, null],
  ])('keeps only https links: %s', (url, expected) => {
    expect(safeExternalUrl(url)).toBe(expected);
  });
});

describe('wsUrl', () => {
  it('uses the configured URL, else the page origin', () => {
    const page = { protocol: 'https:', host: 'ais.example.org' };
    expect(wsUrl('wss://x/ws/ais', page)).toBe('wss://x/ws/ais');
    expect(wsUrl('', page)).toBe('wss://ais.example.org/ws/ais');
    expect(wsUrl('', { protocol: 'http:', host: 'localhost:5173' })).toBe('ws://localhost:5173/ws/ais');
  });
});
