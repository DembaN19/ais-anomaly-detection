import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ZONES, fmtHour, zoneLabel as businessZoneLabel } from '../format';
import { buildZoneSeries, niceTicks } from '../transform';
import type { ZoneTraffic } from '../types';

const HEIGHT = 240;
const MARGIN = { top: 12, right: 128, bottom: 28, left: 36 };
const LABEL_MIN_GAP = 14;
// Labels further apart than this horizontally cannot collide, whatever their height.
const LABEL_MIN_DX = 140;

/**
 * Color follows the zone (fixed order of ZONES), never its rank in the current data; a zone
 * outside ZONES (EEZ, operational area) is shown alone and takes the first color.
 */
const seriesVar = (zone: string) => `var(--series-${Math.max(0, ZONES.findIndex(z => z.id === zone)) + 1})`;

type Props = {
  rows: ZoneTraffic[];
  /** Selected zone, whose series the API returns when it is not a business zone. */
  zone?: { id: string; label: string } | null;
};

export function ZoneTrafficChart({ rows, zone = null }: Props) {
  const wrapper = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  const { hours, series } = useMemo(
    () => buildZoneSeries(rows, zone ? [...ZONES.map(z => z.id), zone.id] : ZONES.map(z => z.id)),
    [rows, zone],
  );
  const zoneLabel = (id: string) => (zone && id === zone.id ? zone.label : businessZoneLabel(id));

  const hasData = hours.length > 0;
  // Measured before paint, and re-attached once the data (hence the wrapper) exists.
  useLayoutEffect(() => {
    if (!wrapper.current) return;
    setWidth(wrapper.current.clientWidth);
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(wrapper.current);
    return () => observer.disconnect();
  }, [hasData]);

  if (!hasData) return <p className="empty">Aucune position en zone sur la période.</p>;

  const plotW = Math.max(120, width - MARGIN.left - MARGIN.right);
  const plotH = HEIGHT - MARGIN.top - MARGIN.bottom;
  const max = Math.max(1, ...series.flatMap(s => s.values.map(v => v ?? 0)));
  const ticks = niceTicks(max);
  const top = ticks[ticks.length - 1];
  const x = (i: number) => MARGIN.left + (hours.length === 1 ? plotW / 2 : (i / (hours.length - 1)) * plotW);
  const y = (v: number) => MARGIN.top + plotH - (v / top) * plotH;

  const path = (values: (number | null)[]) =>
    values.reduce((d, v, i) => (v == null ? d : `${d}${d && values[i - 1] != null ? 'L' : 'M'}${x(i)},${y(v)}`), '');

  // End labels sit at each series' last value; a label that would collide with the one above
  // is dropped (legend + tooltip still identify it) rather than nudged off its line.
  const endLabels = series
    .map(s => {
      const last = s.values.reduce<number | null>((acc, v, i) => (v == null ? acc : i), null);
      return last == null ? null : { id: s.id, cx: x(last), cy: y(s.values[last]!) };
    })
    .filter((l): l is { id: string; cx: number; cy: number } => l !== null)
    .sort((a, b) => a.cy - b.cy)
    .filter((label, i, all) => all.slice(0, i).every(
      prev => label.cy - prev.cy >= LABEL_MIN_GAP || Math.abs(label.cx - prev.cx) >= LABEL_MIN_DX));

  // A value with no neighbour draws no line segment: it gets a marker so it stays visible.
  const isolated = series.flatMap(s => s.values.flatMap((v, i) =>
    v != null && s.values[i - 1] == null && s.values[i + 1] == null ? [{ id: s.id, i, v }] : []));

  const onPointer = (event: React.PointerEvent<SVGRectElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    const ratio = (event.clientX - bounds.left) / bounds.width;
    setHover(Math.min(hours.length - 1, Math.max(0, Math.round(ratio * (hours.length - 1)))));
  };

  return <div className="chart" ref={wrapper}>
    <ul className="legend" aria-label="Légende">
      {series.map(s => <li key={s.id}><span className="key-line" style={{ background: seriesVar(s.id) }} />{zoneLabel(s.id)}</li>)}
    </ul>
    <svg width={width} height={HEIGHT} role="img" aria-label="Navires actifs par zone et par heure">
      {ticks.map(t => <g key={t}>
        <line className="grid" x1={MARGIN.left} x2={MARGIN.left + plotW} y1={y(t)} y2={y(t)} />
        <text className="tick" x={MARGIN.left - 6} y={y(t)} dy="0.32em" textAnchor="end">{t}</text>
      </g>)}
      {[0, Math.floor((hours.length - 1) / 2), hours.length - 1]
        .filter((v, i, a) => a.indexOf(v) === i)
        .map(i => <text key={i} className="tick" x={x(i)} y={HEIGHT - 8} textAnchor="middle">{fmtHour(hours[i])}</text>)}
      {series.map(s => <path key={s.id} d={path(s.values)} fill="none" stroke={seriesVar(s.id)}
                             strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />)}
      {isolated.map(p => <circle key={`${p.id}-${p.i}`} cx={x(p.i)} cy={y(p.v)} r={4} fill={seriesVar(p.id)} className="dot" />)}
      {endLabels.map(l => <text key={l.id} className="end-label" x={l.cx + 8} y={l.cy} dy="0.32em">{zoneLabel(l.id)}</text>)}
      {hover != null && <g>
        <line className="crosshair" x1={x(hover)} x2={x(hover)} y1={MARGIN.top} y2={MARGIN.top + plotH} />
        {series.map(s => s.values[hover] == null ? null :
          <circle key={s.id} cx={x(hover)} cy={y(s.values[hover]!)} r={4} fill={seriesVar(s.id)} className="dot" />)}
      </g>}
      <rect x={MARGIN.left} y={MARGIN.top} width={plotW} height={plotH} fill="transparent"
            onPointerMove={onPointer} onPointerLeave={() => setHover(null)} />
    </svg>
    {hover != null && <div className="tooltip" style={{ left: Math.min(x(hover) + 12, width - 180) }}>
      <div className="tooltip-title">{fmtHour(hours[hover])}</div>
      {series.map(s => <div key={s.id} className="tooltip-row">
        <span className="key-line" style={{ background: seriesVar(s.id) }} />
        <strong>{s.values[hover] ?? '—'}</strong><span>{zoneLabel(s.id)}</span>
      </div>)}
    </div>}
    <details className="table-view">
      <summary>Voir le tableau</summary>
      <table>
        <thead><tr><th>Heure</th>{series.map(s => <th key={s.id}>{zoneLabel(s.id)}</th>)}</tr></thead>
        <tbody>{hours.map((h, i) => <tr key={h}><td>{fmtHour(h)}</td>
          {series.map(s => <td key={s.id} className="num">{s.values[i] ?? '—'}</td>)}</tr>)}</tbody>
      </table>
    </details>
  </div>;
}
