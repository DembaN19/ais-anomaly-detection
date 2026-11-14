export type RiskLevel = 'vert' | 'orange' | 'rouge';
export type Activity = 'peche_inn' | 'narcotrafic' | 'sanctions';

export type DashboardSummary = {
  generated_at: string;
  active_vessels: number;
  moving_vessels: number;
  stopped_vessels: number;
  average_speed_knots: number | null;
  vessels_with_destination: number;
  destination_unknown_rate: number | null;
  freshness_seconds: number | null;
  anomaly_events_24h: number;
  kpi_events_24h: number;
  vessels_orange: number;
  vessels_red: number;
};

export type AnomalyEvent = {
  anomaly_id: string;
  criterion_id: string;
  criterion_label: string;
  mmsi: number;
  vessel_name: string | null;
  other_mmsi: number | null;
  started_at: string;
  ended_at: string;
  duration_minutes: number | null;
  zone_id: string | null;
  details: string | null;
};

export type RiskScore = {
  mmsi: number;
  vessel_name: string | null;
  flag_country: string | null;
  vessel_type_group: string | null;
  activity: Activity;
  score_kpi_id: string;
  risk_score: number;
  risk_level: RiskLevel;
  kpi_events: number;
  contributing_kpis: string | null;
};

/** Active vessels (last 24 h) whose last position lies in a catalog zone. */
export type ZoneVessels = {
  zone_id: string;
  name: string;
  kind: 'operational' | 'business' | 'eez';
  active_vessels: number;
};

export type ZoneTraffic = {
  observed_hour: string;
  zone_id: string;
  active_vessels: number;
  average_speed_knots: number | null;
  /** Null for a zone recomputed from positions (not a dbt business zone). */
  presence_hours: number | null;
};

export type ActiveVessels = {
  vessel_type_group: string;
  flag_country: string;
  motion_state: 'en_mouvement' | 'a_l_arret';
  active_vessels: number;
};

export type PortTraffic = {
  port_locode: string;
  port_name: string | null;
  traffic_date: string;
  vessel_type_group: string;
  arrivals: number;
  departures: number;
  avg_call_minutes: number | null;
};

export type Destination = {
  destination_locode: string;
  destination_port_name: string;
  destination_status: 'reconnue' | 'non_reconnue' | 'vide';
  vessels: number;
};

export type EtaRow = {
  mmsi: number;
  vessel_name: string | null;
  destination_locode: string | null;
  declared_eta: string | null;
  computed_eta: string | null;
  eta_deviation_hours: number | null;
  eta_status: 'manquante' | 'expiree' | 'valide';
};

export type FeedQuality = {
  observed_hour: string;
  source: string;
  messages: number;
  messages_per_minute: number;
  filtered_rate: number;
  vessels: number;
  vessels_without_static_rate: number | null;
  p95_latency_seconds: number | null;
};

export type VesselProfile = {
  vessel: { mmsi: number; vessel_name: string | null; flag_country: string | null;
            is_flag_of_convenience: boolean; is_sanctioned: boolean; profile_score: number };
  risk_scores: Pick<RiskScore, 'activity' | 'score_kpi_id' | 'risk_score' | 'risk_level' | 'contributing_kpis'>[];
  anomalies: AnomalyEvent[];
};
