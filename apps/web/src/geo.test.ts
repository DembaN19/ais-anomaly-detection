import { describe, expect, it } from 'vitest';
import { pointInZone } from './geo';
import type { ZoneGeometry } from './domain';

const square = (x: number, y: number, size: number) =>
  [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]];

describe('pointInZone', () => {
  const withIsland: ZoneGeometry = { type: 'Polygon', coordinates: [square(0, 0, 10), square(4, 4, 2)] };

  it('keeps positions inside the outer ring', () => {
    expect(pointInZone(1, 1, withIsland)).toBe(true);
  });

  it('rejects positions outside the zone or on an island hole', () => {
    expect(pointInZone(11, 1, withIsland)).toBe(false);
    expect(pointInZone(5, 5, withIsland)).toBe(false);
  });

  it('accepts any part of a MultiPolygon', () => {
    const multi: ZoneGeometry = { type: 'MultiPolygon', coordinates: [[square(0, 0, 1)], [square(40, 10, 2)]] };
    expect(pointInZone(41, 11, multi)).toBe(true);
    expect(pointInZone(20, 5, multi)).toBe(false);
  });
});
