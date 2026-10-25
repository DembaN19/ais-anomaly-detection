import { describe, expect, it } from 'vitest';
import { buildZoneSeries, niceTicks, topBars } from './transform';
import type { ZoneTraffic } from './types';

const row = (hour: string, zone: string, vessels: number): ZoneTraffic => ({
  observed_hour: hour, zone_id: zone, active_vessels: vessels, average_speed_knots: null, presence_hours: 0,
});

describe('buildZoneSeries', () => {
  it('aligns zones on a shared hourly axis with null for missing hours', () => {
    const { hours, series } = buildZoneSeries(
      [row('2026-10-25T10:00:00Z', 'red-sea', 3), row('2026-10-25T11:00:00Z', 'gulf-of-aden', 5),
       row('2026-10-25T10:00:00Z', 'gulf-of-aden', 4)],
      ['gulf-of-aden', 'bab-el-mandeb', 'red-sea'],
    );
    expect(hours).toEqual(['2026-10-25T10:00:00Z', '2026-10-25T11:00:00Z']);
    expect(series).toEqual([
      { id: 'gulf-of-aden', values: [4, 5] },
      { id: 'red-sea', values: [3, null] },
    ]);
  });

  it('keeps the fixed zone order so a zone keeps its color when another disappears', () => {
    const { series } = buildZoneSeries([row('h', 'red-sea', 1)], ['gulf-of-aden', 'red-sea']);
    expect(series.map(s => s.id)).toEqual(['red-sea']);
  });
});

describe('topBars', () => {
  it('sums by key, sorts descending and folds the tail into Autres', () => {
    const rows: [string, number][] = [["a", 1], ["b", 5], ["a", 2], ["c", 1], ["d", 1]];
    expect(topBars(rows, r => r[0], r => r[1], 3)).toEqual([
      { label: 'b', value: 5 }, { label: 'a', value: 3 }, { label: 'Autres', value: 2 },
    ]);
  });
});

describe('niceTicks', () => {
  it.each([[0, [0, 1]], [7, [0, 2, 4, 6, 8]], [23, [0, 10, 20, 30]], [1, [0, 0.5, 1]]])(
    'max %s -> %j', (max, expected) => expect(niceTicks(max)).toEqual(expected),
  );
});
