import type { ZoneGeometry } from './domain';

/** Even-odd ray casting on one ring of [lon, lat] points. */
function inRing(lon: number, lat: number, ring: number[][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > lat !== yj > lat && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** Inside the outer ring and outside every hole (islands cut out of an EEZ). */
function inPolygon(lon: number, lat: number, rings: number[][][]): boolean {
  if (!rings.length || !inRing(lon, lat, rings[0])) return false;
  return !rings.slice(1).some(hole => inRing(lon, lat, hole));
}

/** Whether a position falls inside a zone (GeoJSON Polygon or MultiPolygon). */
export function pointInZone(lon: number, lat: number, geometry: ZoneGeometry): boolean {
  return geometry.type === 'Polygon'
    ? inPolygon(lon, lat, geometry.coordinates)
    : geometry.coordinates.some(polygon => inPolygon(lon, lat, polygon));
}
