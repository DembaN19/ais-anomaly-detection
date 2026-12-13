import { useLayoutEffect, useRef, useState } from 'react';
import { fmtCount, fmtDecimal } from '../../analytics/format';
import { niceTicks } from '../../analytics/transform';
import type { AlertDay } from '../api';

const HEIGHT = 220;
const STRIP = 10; // rough-weather strip under the columns
const MARGIN = { top: 12, right: 12, bottom: 48, left: 32 };
const MAX_BAR = 24;
const GAP = 2; // surface gap between the two segments
const RADIUS = 4;

// Segment order is fixed: unexplained (series 1) sits on the baseline, weather (series 2) above.
const SERIES = [
  { key: 'unexplained', label: 'Non expliquées', color: 'var(--series-1)' },
  { key: 'weather', label: 'Expliquées par la météo', color: 'var(--series-2)' },
] as const;

const shortDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', timeZone: 'UTC' });

/** Column whose top corners only are rounded (square at the baseline). */
function topRounded(x: number, y: number, w: number, h: number): string {
  const r = Math.min(RADIUS, h, w / 2);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

/**
 * Alert hours per day (forest + sequence), stacked as unexplained and explained by rough weather,
 * with the day's rough-weather hours as a one-hue strip under each column.
 */
export function AlertHoursChart({ days }: { days: AlertDay[] }) {
  const wrapper = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  const hasData = days.length > 0;

  useLayoutEffect(() => {
    if (!wrapper.current) return;
    setWidth(wrapper.current.clientWidth);
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(wrapper.current);
    return () => observer.disconnect();
  }, [hasData]);

  if (!hasData) return <p className="empty">Aucun score sur la période (pas de modèle épinglé ou navire absent).</p>;

  const plotW = Math.max(120, width - MARGIN.left - MARGIN.right);
  const plotH = HEIGHT - MARGIN.top - MARGIN.bottom;
  const ticks = niceTicks(Math.max(1, ...days.map(d => d.unexplained + d.weather)));
  const top = ticks[ticks.length - 1];
  const band = plotW / days.length;
  const barW = Math.min(MAX_BAR, Math.max(2, band * 0.6));
  const cx = (i: number) => MARGIN.left + band * i + band / 2;
  const y = (v: number) => MARGIN.top + plotH - (v / top) * plotH;
  const baseline = y(0);
  const stripY = baseline + 6;
  const labelEvery = Math.max(1, Math.ceil(days.length / Math.max(1, Math.floor(plotW / 56))));

  const segments = (d: AlertDay, i: number) => {
    const x = cx(i) - barW / 2;
    const lowH = baseline - y(d.unexplained);
    const highH = baseline - y(d.unexplained + d.weather) - lowH - (d.unexplained && d.weather ? GAP : 0);
    return <g key={d.day} opacity={hover == null || hover === i ? 1 : 0.55}>
      {d.unexplained > 0 && (d.weather > 0
        ? <rect x={x} y={y(d.unexplained)} width={barW} height={lowH} fill={SERIES[0].color} />
        : <path d={topRounded(x, y(d.unexplained), barW, lowH)} fill={SERIES[0].color} />)}
      {d.weather > 0 && highH > 0 &&
        <path d={topRounded(x, y(d.unexplained + d.weather), barW, highH)} fill={SERIES[1].color} />}
      <rect x={x} y={stripY} width={barW} height={STRIP} rx={2} className="strip-cell"
            style={{ opacity: d.roughHours == null ? 0.15 : 0.12 + 0.88 * Math.min(1, d.roughHours / 24) }}>
      </rect>
    </g>;
  };

  const onPointer = (event: React.PointerEvent<SVGRectElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    setHover(Math.min(days.length - 1, Math.max(0, Math.floor(((event.clientX - bounds.left) / bounds.width) * days.length))));
  };
  const current = hover == null ? null : days[hover];

  return <div className="chart" ref={wrapper}>
    <ul className="legend" aria-label="Légende">
      {SERIES.map(s => <li key={s.key}><span className="key-box" style={{ background: s.color }} />{s.label}</li>)}
      <li><span className="key-box strip-cell" />Heures de gros temps (plus foncé = plus longtemps)</li>
    </ul>
    <svg width={width} height={HEIGHT} role="img" aria-label="Heures d'alerte par jour, expliquées ou non par la météo">
      {ticks.map(t => <g key={t}>
        <line className="grid" x1={MARGIN.left} x2={MARGIN.left + plotW} y1={y(t)} y2={y(t)} />
        <text className="tick" x={MARGIN.left - 6} y={y(t)} dy="0.32em" textAnchor="end">{t}</text>
      </g>)}
      {days.map(segments)}
      {days.map((d, i) => i % labelEvery === 0 || i === days.length - 1
        ? <text key={d.day} className="tick" x={cx(i)} y={HEIGHT - 10} textAnchor="middle">{shortDay(d.day)}</text>
        : null)}
      <text className="tick" x={MARGIN.left - 6} y={stripY + STRIP / 2} dy="0.32em" textAnchor="end">☁︎</text>
      <rect x={MARGIN.left} y={MARGIN.top} width={plotW} height={HEIGHT - MARGIN.top - 20} fill="transparent"
            onPointerMove={onPointer} onPointerLeave={() => setHover(null)} />
    </svg>
    {current && hover != null && <div className="tooltip" style={{ left: Math.min(cx(hover) + 14, width - 220) }}>
      <div className="tooltip-title">{current.day}</div>
      <div className="tooltip-row"><span className="key-box" style={{ background: SERIES[0].color }} />
        <strong>{fmtCount(current.unexplained)} h</strong><span>non expliquées</span></div>
      <div className="tooltip-row"><span className="key-box" style={{ background: SERIES[1].color }} />
        <strong>{fmtCount(current.weather)} h</strong><span>expliquées par la météo</span></div>
      <div className="tooltip-sep" />
      <div className="tooltip-row"><strong>{fmtCount(current.forest)} h</strong><span>Isolation Forest</span></div>
      <div className="tooltip-row"><strong>{fmtCount(current.sequence)} h</strong><span>modèle de séquence</span></div>
      <div className="tooltip-sep" />
      <div className="tooltip-row"><span aria-hidden="true">☁︎</span>
        <strong>{current.roughHours == null ? '—' : `${fmtCount(current.roughHours)} h`}</strong><span>de gros temps</span></div>
      <div className="tooltip-row"><strong>{fmtDecimal(current.gusts)}</strong><span>m/s rafales max</span></div>
      <div className="tooltip-row"><strong>{fmtDecimal(current.waves)}</strong><span>m vagues max</span></div>
    </div>}
    <details className="table-view">
      <summary>Voir le tableau</summary>
      <table>
        <thead><tr><th>Jour</th><th>Non expliquées (h)</th><th>Météo (h)</th><th>Forêt (h)</th><th>Séquence (h)</th>
          <th>Gros temps (h)</th><th>Rafales max (m/s)</th><th>Vagues max (m)</th></tr></thead>
        <tbody>{days.map(d => <tr key={d.day}><td>{d.day}</td>
          <td className="num">{d.unexplained}</td><td className="num">{d.weather}</td>
          <td className="num">{d.forest}</td><td className="num">{d.sequence}</td>
          <td className="num">{d.roughHours ?? '—'}</td><td className="num">{fmtDecimal(d.gusts)}</td>
          <td className="num">{fmtDecimal(d.waves)}</td></tr>)}</tbody>
      </table>
    </details>
  </div>;
}
