import type { KPI, Vessel } from './domain';

/** Same window as the API's KPI_SQL (services/api/src/ais_api/repositories.py). */
export const ACTIVE_WINDOW_MS = 15 * 60 * 1000;

/**
 * KPIs of a set of vessels (those of the selected zone), with the definitions of
 * GET /api/v1/kpis, which only covers the whole world.
 */
export function computeKpis(vessels: Vessel[], now: number = Date.now()): KPI {
  const active: Vessel[] = [];
  let latest = -Infinity;
  for (const vessel of vessels) {
    const observed = Date.parse(vessel.observed_at);
    if (Number.isNaN(observed)) continue;
    latest = Math.max(latest, observed);
    if (observed >= now - ACTIVE_WINDOW_MS) active.push(vessel);
  }
  const speeds = active.map(v => v.sog_knots).filter((s): s is number => s != null);
  return {
    active_vessels: active.length,
    average_speed_knots: speeds.length ? speeds.reduce((a, b) => a + b, 0) / speeds.length : null,
    vessels_with_destination: active.filter(v => v.destination != null).length,
    stale_vessels: vessels.length - active.length,
    freshness_seconds: Number.isFinite(latest) ? (now - latest) / 1000 : null,
  };
}
