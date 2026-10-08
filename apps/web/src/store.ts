import { create } from 'zustand';
import type { Vessel, KPI } from './domain';

type State = {
  vessels: Record<number, Vessel>;
  kpis: KPI | null;
  selectedMmsi: number | null;
  setInitial: (vessels: Vessel[]) => void;
  upsert: (vessel: Vessel) => void;
  setKpis: (kpis: KPI) => void;
  select: (mmsi: number | null) => void;
};

export const useAISStore = create<State>((set) => ({
  vessels: {},
  kpis: null,
  selectedMmsi: null,
  setInitial: (vessels) => set({ vessels: Object.fromEntries(vessels.map(v => [v.mmsi, v])) }),
  upsert: (vessel) => set(s => ({ vessels: { ...s.vessels, [vessel.mmsi]: vessel } })),
  setKpis: (kpis) => set({ kpis }),
  select: (selectedMmsi) => set({ selectedMmsi }),
}));
