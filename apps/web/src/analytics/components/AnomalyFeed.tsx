import { useMemo, useState } from 'react';
import { fmtDateTime, fmtDuration, zoneLabel } from '../format';
import type { AnomalyEvent } from '../types';

export function AnomalyFeed({ rows, onSelect }: { rows: AnomalyEvent[]; onSelect: (mmsi: number) => void }) {
  const [criterion, setCriterion] = useState<string>('');
  const criteria = useMemo(() => {
    const counts = new Map<string, { label: string; count: number }>();
    for (const r of rows) {
      const entry = counts.get(r.criterion_id) ?? { label: r.criterion_label, count: 0 };
      counts.set(r.criterion_id, { ...entry, count: entry.count + 1 });
    }
    return [...counts.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [rows]);
  const shown = criterion ? rows.filter(r => r.criterion_id === criterion) : rows;

  if (rows.length === 0) return <p className="empty">Aucune anomalie sur la période.</p>;
  return <>
    <div className="chips" role="group" aria-label="Filtrer par critère">
      <button className={criterion === '' ? 'chip active' : 'chip'} onClick={() => setCriterion('')}>Tous ({rows.length})</button>
      {criteria.map(([id, { label, count }]) =>
        <button key={id} className={criterion === id ? 'chip active' : 'chip'} onClick={() => setCriterion(id)} title={label}>
          {id} · {label} ({count})
        </button>)}
    </div>
    <div className="scroll">
      <table className="data-table">
        <thead><tr><th>Début</th><th>Critère</th><th>Navire</th><th>Durée</th><th>Zone</th><th>Détail</th></tr></thead>
        <tbody>{shown.slice(0, 100).map(a => <tr key={a.anomaly_id}>
          <td>{fmtDateTime(a.started_at)}</td>
          <td><span className="criterion">{a.criterion_id}</span> {a.criterion_label}</td>
          <td>
            <button className="link" onClick={() => onSelect(a.mmsi)}>{a.vessel_name ?? a.mmsi}</button>
            {a.other_mmsi && <span className="sub">avec {a.other_mmsi}</span>}
          </td>
          <td>{fmtDuration(a.duration_minutes)}</td>
          <td>{zoneLabel(a.zone_id)}</td>
          <td>{a.details ?? '—'}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </>;
}
