import type { ZoneTraffic } from './types';

export type Series = { id: string; values: (number | null)[] };

/**
 * Zone traffic rows -> one series per zone on a shared hourly axis. Hours where a zone has
 * no row are null (no data), not 0, so the line breaks instead of dropping to zero.
 */
export function buildZoneSeries(rows: ZoneTraffic[], zoneOrder: string[]): { hours: string[]; series: Series[] } {
  const hours = [...new Set(rows.map(r => r.observed_hour))].sort();
  const index = new Map(hours.map((h, i) => [h, i]));
  const present = new Set(rows.map(r => r.zone_id));
  const series = zoneOrder.filter(z => present.has(z)).map(zone => {
    const values: (number | null)[] = hours.map(() => null);
    for (const row of rows) if (row.zone_id === zone) values[index.get(row.observed_hour)!] = row.active_vessels;
    return { id: zone, values };
  });
  return { hours, series };
}

export type Bar = { label: string; value: number };

/**
 * Sums `value` by `key`, sorted descending, keeping `limit` bars and folding the tail into
 * "Autres" so the list never grows past what one color can carry.
 */
export function topBars<T>(rows: readonly T[], key: (row: T) => string, value: (row: T) => number, limit: number): Bar[] {
  const totals = new Map<string, number>();
  for (const row of rows) totals.set(key(row), (totals.get(key(row)) ?? 0) + value(row));
  const sorted = [...totals.entries()].map(([label, v]) => ({ label, value: v })).sort((a, b) => b.value - a.value);
  if (sorted.length <= limit) return sorted;
  const rest = sorted.slice(limit - 1).reduce((sum, bar) => sum + bar.value, 0);
  return [...sorted.slice(0, limit - 1), { label: 'Autres', value: rest }];
}

/** Rounded axis maximum and tick values (0 included) for counts. */
export function niceTicks(max: number, count = 4): number[] {
  if (max <= 0) return [0, 1];
  const raw = max / count;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map(m => m * magnitude).find(s => s >= raw) ?? raw;
  const top = Math.ceil(max / step) * step;
  return Array.from({ length: Math.round(top / step) + 1 }, (_, i) => i * step);
}
