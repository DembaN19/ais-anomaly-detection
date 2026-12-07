import type { KpiDaily, KpiSanctions, MlStatus, VesselDetail, VesselOrder, VesselProfile } from './types';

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
};

/** Overview of the tab, fetched in parallel. */
export async function getGoldMl(order: VesselOrder, days: number): Promise<GoldMlData> {
  const [status, daily, sanctions, vessels] = await Promise.all([
    get<MlStatus>('/status'),
    get<{ items: KpiDaily[] }>(`/kpi/daily?days=${days}`).then(b => b.items),
    get<{ items: KpiSanctions[] }>('/kpi/sanctions').then(b => b.items),
    get<{ items: VesselProfile[] }>(`/vessels?order=${order}&limit=100`).then(b => b.items),
  ]);
  return { status, daily, sanctions, vessels };
}

export const getVesselDetail = (mmsi: number) => get<VesselDetail>(`/vessels/${mmsi}`);

/** Parses the SHAP explanation stored as JSON (null or malformed -> empty list). */
export function parseTopFeatures(raw: string | null): { feature: string; value: number | null; contribution: number }[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}
