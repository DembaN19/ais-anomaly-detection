import { useEffect, useRef } from 'react';
import maplibregl, { Marker } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import type { Vessel } from '../domain';
import { useAISStore } from '../store';

export function AISMap({ vessels }: { vessels: Vessel[] }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markers = useRef<Map<number, Marker>>(new Map());
  const select = useAISStore(s => s.select);
  const selectedMmsi = useAISStore(s => s.selectedMmsi);

  useEffect(() => {
    if (!ref.current || mapRef.current) return;
    const map = new maplibregl.Map({
      container: ref.current,
      style: 'https://demotiles.maplibre.org/style.json',
      center: [45, 14],
      zoom: 5,
    });
    map.addControl(new maplibregl.NavigationControl(), 'top-right');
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

  // Center on the selected vessel (e.g. picked from the analytics dashboard).
  useEffect(() => {
    const vessel = vessels.find(v => v.mmsi === selectedMmsi);
    if (!mapRef.current || !vessel) return;
    mapRef.current.flyTo({ center: [vessel.longitude, vessel.latitude], zoom: Math.max(mapRef.current.getZoom(), 7) });
    // Only when the selection changes, not on every position update of the vessel.
  }, [selectedMmsi]);

  return <div className="map" ref={ref} />;
}
