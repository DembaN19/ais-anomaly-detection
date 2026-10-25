export type Vessel = {
  mmsi: number;
  imo?: number;
  vessel_name?: string;
  latitude: number;
  longitude: number;
  sog_knots?: number;
  cog_deg?: number;
  heading_deg?: number;
  vessel_type?: number;
  destination?: string;
  eta?: string;
  observed_at: string;
  updated_at: string;
};

export type KPI = {
  active_vessels: number;
  average_speed_knots?: number | null;
  vessels_with_destination: number;
  stale_vessels: number;
  freshness_seconds?: number | null;
};
