import { useMemo, useState } from 'react';
import type { ZoneKind, ZoneSummary } from '../domain';

const GROUPS: { kind: ZoneKind; label: string }[] = [
  { kind: 'operational', label: 'Zone opérationnelle' },
  { kind: 'business', label: 'Zones métier' },
  { kind: 'eez', label: 'Zones économiques exclusives (ZEE)' },
];

/** Empty value = no filter (whole world). */
export const ALL_ZONES = '';

type Props = { zones: ZoneSummary[]; value: string; onChange: (id: string) => void };

/** Zone selector: a search box narrows the list (285 EEZ), the select picks the zone. */
export function ZoneFilter({ zones, value, onChange }: Props) {
  const [query, setQuery] = useState('');
  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return zones;
    // The selected zone stays listed so the select keeps showing it.
    return zones.filter(z => z.id === value
      || z.name.toLowerCase().includes(q)
      || (z.sovereign ?? '').toLowerCase().includes(q));
  }, [zones, query, value]);

  return <div className="zone-filter" role="group" aria-label="Filtrer par zone">
    <input
      type="search"
      placeholder="Chercher une zone…"
      aria-label="Chercher une zone"
      value={query}
      onChange={e => setQuery(e.target.value)}
    />
    <select aria-label="Zone affichée" value={value} onChange={e => onChange(e.target.value)}>
      <option value={ALL_ZONES}>Monde entier (sans filtre)</option>
      {GROUPS.map(group => {
        const items = visible.filter(z => z.kind === group.kind);
        return items.length > 0 && <optgroup key={group.kind} label={group.label}>
          {items.map(z => <option key={z.id} value={z.id}>{z.name}</option>)}
        </optgroup>;
      })}
    </select>
  </div>;
}
