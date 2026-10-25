import type {
  ActiveVessels, AnomalyEvent, DashboardSummary, Destination, EtaRow, FeedQuality, PortTraffic,
  RiskScore, VesselProfile, ZoneTraffic,
} from './types';

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';

/** Raised when the API answers 503: dbt has not built the analytics tables yet. */
export class AnalyticsUnavailable extends Error {}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${API_URL}/api/v1/analytics${path}`);
  if (response.status === 503) {
    const body = await response.json().catch(() => ({}));
    throw new AnalyticsUnavailable(body.detail ?? 'Tables analytiques indisponibles');
  }
  if (!response.ok) throw new Error(`Analytics API ${response.status} sur ${path}`);
  return (await response.json()) as T;
}

const items = <T>(path: string) => get<{ items: T[] }>(path).then(body => body.items);

export type AnalyticsData = {
  summary: DashboardSummary;
  traffic: ZoneTraffic[];
  activeVessels: ActiveVessels[];
  risks: RiskScore[];
  anomalies: AnomalyEvent[];
  portTraffic: PortTraffic[];
  destinations: Destination[];
  eta: EtaRow[];
  feed: FeedQuality[];
};

/** Everything the dashboard shows, for one period, fetched in parallel. */
export async function getAnalytics(hours: number): Promise<AnalyticsData> {
  const days = Math.max(1, Math.ceil(hours / 24));
  const [summary, traffic, activeVessels, risks, anomalies, portTraffic, destinations, eta, feed] =
    await Promise.all([
      get<DashboardSummary>('/dashboard'),
      items<ZoneTraffic>(`/traffic?hours=${hours}`),
      items<ActiveVessels>('/active-vessels?window=24h'),
      items<RiskScore>('/risk-scores?limit=50'),
      items<AnomalyEvent>(`/anomalies?hours=${hours}&limit=300`),
      items<PortTraffic>(`/port-traffic?days=${days}`),
      items<Destination>('/destinations'),
      items<EtaRow>('/eta?limit=200'),
      items<FeedQuality>(`/feed-quality?hours=${hours}`),
    ]);
  return { summary, traffic, activeVessels, risks, anomalies, portTraffic, destinations, eta, feed };
}

export const getVesselProfile = (mmsi: number) => get<VesselProfile>(`/vessels/${mmsi}`);
