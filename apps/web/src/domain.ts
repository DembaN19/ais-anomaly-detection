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

export type ZoneKind = 'operational' | 'business' | 'eez';

/** Entry of GET /api/v1/zones (no geometry). */
export type ZoneSummary = {
  id: string;
  name: string;
  kind: ZoneKind;
  sovereign?: string | null;
  bbox: [number, number, number, number];
};

export type ZoneGeometry =
  | { type: 'Polygon'; coordinates: number[][][] }
  | { type: 'MultiPolygon'; coordinates: number[][][][] };

/** GeoJSON feature of GET /api/v1/zones/{id}. */
export type ZoneFeature = {
  type: 'Feature';
  properties: ZoneSummary;
  geometry: ZoneGeometry;
};
