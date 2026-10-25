import type { KPI, Vessel } from './domain';

const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';
const WS_URL = import.meta.env.VITE_WS_URL ?? 'ws://localhost:8000/ws/ais';

export async function getActiveVessels(): Promise<Vessel[]> {
  const response = await fetch(`${API_URL}/api/v1/vessels/active?limit=2000`);
  if (!response.ok) throw new Error(`Vessels API ${response.status}`);
  return (await response.json()).items as Vessel[];
}

export async function getVessel(mmsi: number): Promise<Vessel> {
  const response = await fetch(`${API_URL}/api/v1/vessels/${mmsi}`);
  if (!response.ok) throw new Error(`Vessel API ${response.status}`);
  return (await response.json()) as Vessel;
}

export async function getKpis(): Promise<KPI> {
  const response = await fetch(`${API_URL}/api/v1/kpis`);
  if (!response.ok) throw new Error(`KPI API ${response.status}`);
  return (await response.json()) as KPI;
}

export function connectAIS(onMessage: (vessel: Vessel) => void): () => void {
  const ws = new WebSocket(WS_URL);
  ws.onmessage = (event) => onMessage(JSON.parse(event.data) as Vessel);
  return () => ws.close();
}
