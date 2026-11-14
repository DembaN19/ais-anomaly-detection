import type {
  ActiveVessels, AnomalyEvent, DashboardSummary, Destination, EtaRow, FeedQuality, PortTraffic,
  RiskScore, VesselProfile, ZoneTraffic, ZoneVessels,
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
  zoneVessels: ZoneVessels[];
  activeVessels: ActiveVessels[];
  risks: RiskScore[];
  anomalies: AnomalyEvent[];
  portTraffic: PortTraffic[];
  destinations: Destination[];
  eta: EtaRow[];
  feed: FeedQuality[];
};

/** Appends the zone filter to an analytics path (no zone = whole world). */
export function withZone(path: string, zoneId: string | null): string {
  if (!zoneId) return path;
  return `${path}${path.includes('?') ? '&' : '?'}zone=${encodeURIComponent(zoneId)}`;
}

/**
 * Everything the dashboard shows, for one period and zone, fetched in parallel. Feed quality
 * describes the whole stream and is never filtered by zone.
 */
export async function getAnalytics(hours: number, zoneId: string | null = null): Promise<AnalyticsData> {
  const days = Math.max(1, Math.ceil(hours / 24));
  const z = (path: string) => withZone(path, zoneId);
  const [summary, traffic, zoneVessels, activeVessels, risks, anomalies, portTraffic, destinations, eta, feed] =
    await Promise.all([
      get<DashboardSummary>(z('/dashboard')),
      items<ZoneTraffic>(z(`/traffic?hours=${hours}`)),
      items<ZoneVessels>(z('/zone-vessels?window=24h')),
      items<ActiveVessels>(z('/active-vessels?window=24h')),
      items<RiskScore>(z('/risk-scores?limit=50')),
      items<AnomalyEvent>(z(`/anomalies?hours=${hours}&limit=300`)),
      items<PortTraffic>(z(`/port-traffic?days=${days}`)),
      items<Destination>(z('/destinations')),
      items<EtaRow>(z('/eta?limit=200')),
      items<FeedQuality>(`/feed-quality?hours=${hours}`),
    ]);
  return { summary, traffic, zoneVessels, activeVessels, risks, anomalies, portTraffic, destinations, eta, feed };
}

export const getVesselProfile = (mmsi: number) => get<VesselProfile>(`/vessels/${mmsi}`);
