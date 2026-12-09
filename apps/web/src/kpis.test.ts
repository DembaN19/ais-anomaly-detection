import { describe, expect, it } from 'vitest';
import { computeKpis } from './kpis';
import type { Vessel } from './domain';

const NOW = Date.parse('2026-12-09T12:00:00Z');
const vessel = (mmsi: number, minutesAgo: number, extra: Partial<Vessel> = {}): Vessel => ({
  mmsi, latitude: 0, longitude: 0,
  observed_at: new Date(NOW - minutesAgo * 60000).toISOString(),
  updated_at: new Date(NOW).toISOString(),
  ...extra,
});

describe('computeKpis', () => {
  it('counts only vessels seen in the last 15 minutes as active', () => {
    const kpis = computeKpis([
      vessel(1, 1, { sog_knots: 10, destination: 'DJIBOUTI' }),
      vessel(2, 14, { sog_knots: 20 }),
      vessel(3, 30, { sog_knots: 99, destination: 'ADEN' }),
    ], NOW);
    expect(kpis.active_vessels).toBe(2);
    expect(kpis.average_speed_knots).toBe(15);
    expect(kpis.vessels_with_destination).toBe(1);
    expect(kpis.stale_vessels).toBe(1);
    expect(kpis.freshness_seconds).toBe(60);
  });

  it('returns zeros and no averages for an empty zone', () => {
    const kpis = computeKpis([], NOW);
    expect(kpis.active_vessels).toBe(0);
    expect(kpis.average_speed_knots).toBeNull();
    expect(kpis.freshness_seconds).toBeNull();
  });
});
