import { useCallback, useEffect, useMemo, useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { getActiveVessels, getKpis, getVessel, getZone, getZones, connectAIS } from './api';
import type { ZoneFeature, ZoneSummary } from './domain';
import { pointInZone } from './geo';
import { computeKpis } from './kpis';
import { useAISStore } from './store';
import { AISMap } from './components/Map';
import { Kpis } from './components/Kpis';
import { VesselPanel } from './components/VesselPanel';
import { ALL_ZONES, ZoneFilter } from './components/ZoneFilter';
import { AnalyticsView } from './analytics/AnalyticsView';
import { MlView } from './ml/MlView';

type Tab = 'map' | 'analytics' | 'ml';

const HASHES: Record<Tab, string> = { map: '', analytics: '#analytique', ml: '#gold-ml' };

export default function App() {
  // useShallow: Object.values returns a new array each call, which loops forever in zustand 5.
  const vessels = useAISStore(useShallow(s => Object.values(s.vessels)));
  const kpis = useAISStore(s => s.kpis);
  const setInitial = useAISStore(s => s.setInitial);
  const setKpis = useAISStore(s => s.setKpis);
  const upsert = useAISStore(s => s.upsert);
  const select = useAISStore(s => s.select);
  const selectedMmsi = useAISStore(s => s.selectedMmsi);
  const [zones, setZones] = useState<ZoneSummary[]>([]);
  const [zoneId, setZoneId] = useState<string>(ALL_ZONES);
  const [zone, setZone] = useState<ZoneFeature | null>(null);
  // #analytique and #gold-ml deep-link to their tab.
  const [tab, setTab] = useState<Tab>(
    () => (Object.entries(HASHES).find(([, hash]) => hash && hash === window.location.hash)?.[0] as Tab) ?? 'map',
  );

  useEffect(() => {
    window.history.replaceState(null, '', HASHES[tab] || window.location.pathname);
  }, [tab]);

  useEffect(() => {
    getActiveVessels().then(setInitial).catch(console.error);
    getKpis().then(setKpis).catch(console.error);
    const disconnect = connectAIS(upsert);
    const timer = window.setInterval(() => getKpis().then(setKpis).catch(console.error), 10000);
    return () => { disconnect(); window.clearInterval(timer); };
  }, [setInitial, setKpis, upsert]);

  // Zone catalog, preselecting the operational area the API designates.
  useEffect(() => {
    getZones().then(({ default: initial, items }) => { setZones(items); setZoneId(initial); }).catch(console.error);
  }, []);

  useEffect(() => {
    if (zoneId === ALL_ZONES) { setZone(null); return; }
    let current = true;
    getZone(zoneId).then(feature => { if (current) setZone(feature); }).catch(console.error);
    return () => { current = false; };
  }, [zoneId]);

  // Live updates arrive for every vessel; only those inside the selected zone are shown.
  const shown = useMemo(
    () => (zone ? vessels.filter(v => pointInZone(v.longitude, v.latitude, zone.geometry)) : vessels),
    [vessels, zone],
  );

  // The API's KPIs cover the whole world: with a zone, they are recomputed on its vessels.
  // The 10 s tick keeps the 15-minute window moving when no message arrives.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 10000);
    return () => window.clearInterval(timer);
  }, []);
  const shownKpis = useMemo(() => (zone ? computeKpis(shown, now) : kpis), [zone, shown, now, kpis]);

  // A vessel picked outside the zone (from a dashboard) stays on the map while it is selected.
  const onMap = useMemo(() => {
    const picked = selectedMmsi != null && !shown.some(v => v.mmsi === selectedMmsi)
      ? vessels.find(v => v.mmsi === selectedMmsi) : undefined;
    return picked ? [...shown, picked] : shown;
  }, [shown, vessels, selectedMmsi]);

  // A vessel picked on the dashboard may be older than the live window: load its last
  // known position before showing it on the map.
  const showVessel = useCallback((mmsi: number) => {
    getVessel(mmsi).then(upsert).catch(console.error).finally(() => { select(mmsi); setTab('map'); });
  }, [upsert, select]);

  return <div className="shell">
    <header>
      <div><h1>AIS — Supervision maritime</h1><p>{zone ? zone.properties.name : 'Monde entier'} · quasi temps réel</p></div>
      <nav className="tabs" aria-label="Vues">
        <button className={tab === 'map' ? 'tab active' : 'tab'} aria-pressed={tab === 'map'} onClick={() => setTab('map')}>Carte</button>
        <button className={tab === 'analytics' ? 'tab active' : 'tab'} aria-pressed={tab === 'analytics'} onClick={() => setTab('analytics')}>Analytique</button>
        <button className={tab === 'ml' ? 'tab active' : 'tab'} aria-pressed={tab === 'ml'} onClick={() => setTab('ml')}>Gold ML</button>
      </nav>
      <ZoneFilter zones={zones} value={zoneId} onChange={setZoneId} />
      <div className="badge">{zone ? `${shown.length} / ${vessels.length}` : vessels.length} navires</div>
    </header>
    {tab === 'map' ? <Kpis kpis={shownKpis} scope={zone?.properties.name ?? null} /> : <div />}
    <main>
      <AISMap vessels={onMap} zone={zone} />
      {tab === 'map' && <VesselPanel />}
      {tab === 'analytics' && <div className="analytics-layer"><AnalyticsView zone={zone} onSelectVessel={showVessel} /></div>}
      {tab === 'ml' && <div className="analytics-layer"><MlView onSelectVessel={showVessel} /></div>}
    </main>
  </div>;
}
