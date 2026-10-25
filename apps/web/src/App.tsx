import { useEffect } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { getActiveVessels, getKpis, connectAIS } from './api';
import { useAISStore } from './store';
import { AISMap } from './components/Map';
import { Kpis } from './components/Kpis';
import { VesselPanel } from './components/VesselPanel';

export default function App() {
  // useShallow: Object.values returns a new array each call, which loops forever in zustand 5.
  const vessels = useAISStore(useShallow(s => Object.values(s.vessels)));
  const kpis = useAISStore(s => s.kpis);
  const setInitial = useAISStore(s => s.setInitial);
  const setKpis = useAISStore(s => s.setKpis);
  const upsert = useAISStore(s => s.upsert);

  useEffect(() => {
    getActiveVessels().then(setInitial).catch(console.error);
    getKpis().then(setKpis).catch(console.error);
    const disconnect = connectAIS(upsert);
    const timer = window.setInterval(() => getKpis().then(setKpis).catch(console.error), 10000);
    return () => { disconnect(); window.clearInterval(timer); };
  }, [setInitial, setKpis, upsert]);

  return <div className="shell">
    <header><div><h1>AIS — Corne de l'Afrique</h1><p>Supervision quasi temps réel</p></div><div className="badge">{vessels.length} navires en mémoire</div></header>
    <Kpis kpis={kpis} />
    <main><AISMap vessels={vessels} /><VesselPanel /></main>
  </div>;
}
