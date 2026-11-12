import type { Activity, RiskLevel } from './types';

/** Zones of config/geo/zones.geojson, in the fixed order that assigns their chart color. */
export const ZONES: { id: string; label: string }[] = [
  { id: 'gulf-of-aden', label: "Golfe d'Aden" },
  { id: 'bab-el-mandeb', label: 'Bab-el-Mandeb' },
  { id: 'red-sea', label: 'Mer Rouge' },
  { id: 'djibouti-approaches', label: 'Approches Djibouti' },
  { id: 'pas-de-calais', label: 'Pas-de-Calais (test)' },
];

export const zoneLabel = (id: string | null) =>
  id ? ZONES.find(z => z.id === id)?.label ?? id : 'Hors zone';

export const ACTIVITY_LABELS: Record<Activity, string> = {
  peche_inn: 'Pêche INN',
  narcotrafic: 'Narcotrafic',
  sanctions: 'Sanctions',
};

export const RISK_LEVELS: Record<RiskLevel, { label: string; icon: string }> = {
  rouge: { label: 'Rouge', icon: '▲' },
  orange: { label: 'Orange', icon: '◆' },
  vert: { label: 'Vert', icon: '●' },
};

const TYPE_GROUPS: Record<string, string> = {
  cargo: 'Cargo', petrolier: 'Pétrolier', passagers: 'Passagers', peche: 'Pêche',
  remorquage: 'Remorquage', militaire: 'Militaire', plaisance: 'Plaisance',
  grande_vitesse: 'Grande vitesse', service: 'Service', autre: 'Autre', inconnu: 'Inconnu',
};
export const typeGroupLabel = (group: string | null) => TYPE_GROUPS[group ?? 'inconnu'] ?? group ?? '—';

const compact = new Intl.NumberFormat('fr-FR', { notation: 'compact', maximumFractionDigits: 1 });
const decimal = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 });
const percent = new Intl.NumberFormat('fr-FR', { style: 'percent', maximumFractionDigits: 0 });

export const fmtCount = (value: number | null | undefined) =>
  value == null ? '—' : value >= 1000 ? compact.format(value) : String(Math.round(value));
export const fmtDecimal = (value: number | null | undefined) =>
  value == null ? '—' : decimal.format(value);
export const fmtPercent = (value: number | null | undefined) =>
  value == null ? '—' : percent.format(value);

export function fmtDuration(minutes: number | null | undefined): string {
  if (minutes == null) return '—';
  if (minutes < 1) return '< 1 min';
  if (minutes < 60) return `${Math.round(minutes)} min`;
  const hours = Math.floor(minutes / 60);
  const rest = Math.round(minutes % 60);
  return rest ? `${hours} h ${rest}` : `${hours} h`;
}

export function fmtAge(seconds: number | null | undefined): string {
  if (seconds == null) return '—';
  if (seconds < 120) return `${Math.round(seconds)} s`;
  return fmtDuration(seconds / 60);
}

// The API serves UTC instants; they are always shown in Paris time, whatever the viewer's timezone.
export const TIME_ZONE = 'Europe/Paris';

export const fmtDateTime = (iso: string | null) =>
  iso
    ? new Date(iso).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short', timeZone: TIME_ZONE })
    : '—';
export const fmtDateTimeSeconds = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString('fr-FR', { timeZone: TIME_ZONE }) : '—';
export const fmtHour = (iso: string) =>
  new Date(iso).toLocaleString('fr-FR', {
    day: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: TIME_ZONE,
  });
