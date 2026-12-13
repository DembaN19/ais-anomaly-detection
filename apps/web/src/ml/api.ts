import type { CategoryCounts, DailyScore, FeatureExplanation, KpiDaily, KpiSanctions, MlStatus, VesselCategory, VesselDetail, VesselOrder, VesselProfile } from './types';

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';

/** Raised when the API answers 503: the DMA pipeline has not produced the tables yet. */
export class GoldMlUnavailable extends Error {}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${API_URL}/api/v1/ml${path}`);
  if (response.status === 503) {
    const body = await response.json().catch(() => ({}));
    throw new GoldMlUnavailable(body.detail ?? 'Gold ML indisponible');
  }
  if (!response.ok) throw new Error(`Gold ML API ${response.status} sur ${path}`);
  return (await response.json()) as T;
}

export type GoldMlData = {
  status: MlStatus;
  daily: KpiDaily[];
  sanctions: KpiSanctions[];
  vessels: VesselProfile[];
  counts: CategoryCounts;
};

/** Overview of the tab, fetched in parallel. */
export async function getGoldMl(order: VesselOrder, days: number, category: VesselCategory): Promise<GoldMlData> {
  const [status, daily, sanctions, { items: vessels, counts }] = await Promise.all([
    get<MlStatus>('/status'),
    get<{ items: KpiDaily[] }>(`/kpi/daily?days=${days}`).then(b => b.items),
    get<{ items: KpiSanctions[] }>('/kpi/sanctions').then(b => b.items),
    get<{ items: VesselProfile[]; counts?: CategoryCounts }>(`/vessels?order=${order}&category=${category}&limit=100`)
      .then(b => ({ items: b.items, counts: b.counts ?? {} })),
  ]);
  return { status, daily, sanctions, vessels, counts };
}

export const getVesselDetail = (mmsi: number) => get<VesselDetail>(`/vessels/${mmsi}`);

/**
 * Parses a model explanation stored as JSON: SHAP contributions of the forest or reconstruction
 * errors of the sequence model, worst first (null or malformed -> empty list).
 */
export function parseTopFeatures(raw: string | null | undefined): FeatureExplanation[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null && typeof item.feature === 'string')
      .map(item => ({
        feature: item.feature as string,
        value: typeof item.value === 'number' ? item.value : null,
        weight: Math.abs(Number(item.contribution ?? item.error ?? 0)) || 0,
      }));
  } catch {
    return [];
  }
}

/** Alert hours of one day, split by what the weather explains (chart and table rows). */
export type AlertDay = {
  day: string;
  unexplained: number;
  weather: number;
  forest: number;
  sequence: number;
  roughHours: number | null;
  gusts: number | null;
  waves: number | null;
};

/** Daily alert hours of both models, split into unexplained and explained by rough weather. */
export function alertDays(scores: DailyScore[]): AlertDay[] {
  return scores.map(s => {
    const forest = s.iforest_alert_hours ?? 0;
    const sequence = s.sequence_alert_hours ?? 0;
    const weather = (s.iforest_weather_explained_hours ?? 0) + (s.sequence_weather_explained_hours ?? 0);
    return {
      day: s.day,
      unexplained: Math.max(0, forest + sequence - weather),
      weather,
      forest,
      sequence,
      roughHours: s.rough_weather_hours ?? null,
      gusts: s.wind_gusts_max_ms ?? null,
      waves: s.wave_height_max_m ?? null,
    };
  });
}
