import { useCallback, useEffect, useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { getActiveVessels, getKpis, getVessel, connectAIS } from './api';
import { useAISStore } from './store';
import { AISMap } from './components/Map';
import { Kpis } from './components/Kpis';
import { VesselPanel } from './components/VesselPanel';
import { AnalyticsView } from './analytics/AnalyticsView';

type Tab = 'map' | 'analytics';

export default function App() {
  // useShallow: Object.values returns a new array each call, which loops forever in zustand 5.
  const vessels = useAISStore(useShallow(s => Object.values(s.vessels)));
  const kpis = useAISStore(s => s.kpis);
  const setInitial = useAISStore(s => s.setInitial);
  const setKpis = useAISStore(s => s.setKpis);
  const upsert = useAISStore(s => s.upsert);
  const select = useAISStore(s => s.select);
  // #analytique deep-links to the dashboard.
  const [tab, setTab] = useState<Tab>(() => (window.location.hash === '#analytique' ? 'analytics' : 'map'));

  useEffect(() => {
    window.history.replaceState(null, '', tab === 'analytics' ? '#analytique' : window.location.pathname);
  }, [tab]);

  useEffect(() => {
    getActiveVessels().then(setInitial).catch(console.error);
    getKpis().then(setKpis).catch(console.error);
    const disconnect = connectAIS(upsert);
    const timer = window.setInterval(() => getKpis().then(setKpis).catch(console.error), 10000);
    return () => { disconnect(); window.clearInterval(timer); };
  }, [setInitial, setKpis, upsert]);

  // A vessel picked on the dashboard may be older than the live window: load its last
  // known position before showing it on the map.
  const showVessel = useCallback((mmsi: number) => {
    getVessel(mmsi).then(upsert).catch(console.error).finally(() => { select(mmsi); setTab('map'); });
  }, [upsert, select]);

  return <div className="shell">
    <header>
      <div><h1>AIS — Corne de l'Afrique</h1><p>Supervision quasi temps réel</p></div>
      <nav className="tabs" aria-label="Vues">
        <button className={tab === 'map' ? 'tab active' : 'tab'} aria-pressed={tab === 'map'} onClick={() => setTab('map')}>Carte</button>
        <button className={tab === 'analytics' ? 'tab active' : 'tab'} aria-pressed={tab === 'analytics'} onClick={() => setTab('analytics')}>Analytique</button>
      </nav>
      <div className="badge">{vessels.length} navires en mémoire</div>
    </header>
    {tab === 'map' ? <Kpis kpis={kpis} /> : <div />}
    <main>
      <AISMap vessels={vessels} />
      {tab === 'map' && <VesselPanel />}
      {tab === 'analytics' && <div className="analytics-layer"><AnalyticsView onSelectVessel={showVessel} /></div>}
    </main>
  </div>;
}
