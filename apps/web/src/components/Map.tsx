import { useEffect, useRef, useState } from 'react';
import maplibregl, { Marker, type GeoJSONSource, type GeoJSONSourceSpecification } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import type { Vessel, ZoneFeature } from '../domain';
import { useAISStore } from '../store';

const NO_ZONE: GeoJSONSourceSpecification['data'] = { type: 'FeatureCollection', features: [] };

export function AISMap({ vessels, zone }: { vessels: Vessel[]; zone: ZoneFeature | null }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markers = useRef<Map<number, Marker>>(new Map());
  const select = useAISStore(s => s.select);
  const selectedMmsi = useAISStore(s => s.selectedMmsi);
  const [styleReady, setStyleReady] = useState(false);

  useEffect(() => {
    if (!ref.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: ref.current,
      style: 'https://demotiles.maplibre.org/style.json',
      center: [45, 14],
      zoom: 5,
    });
    map.addControl(new maplibregl.NavigationControl(), 'top-right');
    map.on('load', () => {
      map.addSource('zone', { type: 'geojson', data: NO_ZONE });
      map.addLayer({ id: 'zone-fill', type: 'fill', source: 'zone', paint: { 'fill-color': '#2a78d6', 'fill-opacity': 0.08 } });
      map.addLayer({ id: 'zone-line', type: 'line', source: 'zone', paint: { 'line-color': '#2a78d6', 'line-width': 1.5 } });
      setStyleReady(true);
    });
    mapRef.current = map;
    return () => map.remove();
  }, []);

  useEffect(() => {
    if (!mapRef.current) return;
    const seen = new Set<number>();
    for (const vessel of vessels) {
      seen.add(vessel.mmsi);
      let marker = markers.current.get(vessel.mmsi);
      if (!marker) {
        const el = document.createElement('button');
        el.className = 'vessel-marker';
        el.title = `${vessel.vessel_name ?? vessel.mmsi}`;
        el.onclick = () => select(vessel.mmsi);
        marker = new maplibregl.Marker({ element: el })
          .setLngLat([vessel.longitude, vessel.latitude])
          .addTo(mapRef.current);
        markers.current.set(vessel.mmsi, marker);
      } else {
        marker.setLngLat([vessel.longitude, vessel.latitude]);
      }
    }
    for (const [mmsi, marker] of markers.current) {
      if (!seen.has(mmsi)) { marker.remove(); markers.current.delete(mmsi); }
    }
  }, [vessels, select]);

  // Frame the selected zone right away: the camera does not need the style, whereas 'load'
  // waits for every basemap tile and glyph (seconds on a slow tile server), during which the
  // map would stay on its initial view, possibly away from every vessel.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !zone) return;
    const [west, south, east, north] = zone.properties.bbox;
    map.fitBounds([[west, south], [east, north]], { padding: 40, maxZoom: 8 });
  }, [zone]);

  // Outline the selected zone once its layer exists.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !styleReady) return;
    const data = zone ? (zone as unknown as GeoJSONSourceSpecification['data']) : NO_ZONE;
    (map.getSource('zone') as GeoJSONSource).setData(data);
  }, [zone, styleReady]);

  // Center on the selected vessel (e.g. picked from the analytics dashboard).
  useEffect(() => {
    const vessel = vessels.find(v => v.mmsi === selectedMmsi);
    if (!mapRef.current || !vessel) return;
    mapRef.current.flyTo({ center: [vessel.longitude, vessel.latitude], zoom: Math.max(mapRef.current.getZoom(), 7) });
    // Only when the selection changes, not on every position update of the vessel.
  }, [selectedMmsi]);

  return <div className="map" ref={ref} />;
}
