import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { niceTicks } from '../../analytics/transform';

const MARGIN = { top: 12, right: 12, bottom: 30, left: 36 };
const STRIP = 10; // optional one-hue strip under the columns
const MAX_BAR = 24;
const GAP = 2; // surface gap between the two segments
const RADIUS = 4;

export type ColumnSeries = { label: string; color: string };

type Props<T> = {
  rows: T[];
  day: (row: T) => string;
  /** Exactly two series: the first sits on the baseline, the second above it. */
  series: [ColumnSeries, ColumnSeries];
  values: (row: T) => [number, number];
  /** Strip under each column, intensity in [0, 1] (null = unknown, drawn faint). */
  strip?: { label: string; mark: string; intensity: (row: T) => number | null };
  tooltip: (row: T) => ReactNode;
  table: { head: string[]; cells: (row: T) => ReactNode[] };
  ariaLabel: string;
  height?: number;
  empty: string;
};

const shortDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', timeZone: 'UTC' });

/** Column whose top corners only are rounded (square at the baseline). */
function topRounded(x: number, y: number, w: number, h: number): string {
  const r = Math.min(RADIUS, h, w / 2);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

/**
 * Daily columns of two stacked series (fixed order, 2px surface gap, rounded data end), with a
 * hover tooltip per day, an optional intensity strip, a legend and a table view.
 */
export function StackedColumns<T>({ rows, day, series, values, strip, tooltip, table, ariaLabel, height = 220, empty }: Props<T>) {
  const wrapper = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  const hasData = rows.length > 0;

  useLayoutEffect(() => {
    if (!wrapper.current) return;
    setWidth(wrapper.current.clientWidth);
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(wrapper.current);
    return () => observer.disconnect();
  }, [hasData]);

  if (!hasData) return <p className="empty">{empty}</p>;

  const bottom = MARGIN.bottom + (strip ? STRIP + 8 : 0);
  const plotW = Math.max(120, width - MARGIN.left - MARGIN.right);
  const plotH = height - MARGIN.top - bottom;
  const ticks = niceTicks(Math.max(1, ...rows.map(r => values(r)[0] + values(r)[1])));
  const top = ticks[ticks.length - 1];
  const band = plotW / rows.length;
  const barW = Math.min(MAX_BAR, Math.max(2, band * 0.6));
  const cx = (i: number) => MARGIN.left + band * i + band / 2;
  const y = (v: number) => MARGIN.top + plotH - (v / top) * plotH;
  const baseline = y(0);
  const stripY = baseline + 6;
  const labelEvery = Math.max(1, Math.ceil(rows.length / Math.max(1, Math.floor(plotW / 56))));

  const column = (row: T, i: number) => {
    const [low, high] = values(row);
    const x = cx(i) - barW / 2;
    const lowH = baseline - y(low);
    const highH = baseline - y(low + high) - lowH - (low && high ? GAP : 0);
    const intensity = strip?.intensity(row);
    return <g key={day(row)} opacity={hover == null || hover === i ? 1 : 0.55}>
      {low > 0 && (high > 0
        ? <rect x={x} y={y(low)} width={barW} height={lowH} fill={series[0].color} />
        : <path d={topRounded(x, y(low), barW, lowH)} fill={series[0].color} />)}
      {high > 0 && highH > 0 && <path d={topRounded(x, y(low + high), barW, highH)} fill={series[1].color} />}
      {strip && <rect x={x} y={stripY} width={barW} height={STRIP} rx={2} className="strip-cell"
                      style={{ opacity: intensity == null ? 0.15 : 0.12 + 0.88 * Math.min(1, intensity) }} />}
    </g>;
  };

  const onPointer = (event: React.PointerEvent<SVGRectElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    setHover(Math.min(rows.length - 1, Math.max(0, Math.floor(((event.clientX - bounds.left) / bounds.width) * rows.length))));
  };
  const current = hover == null ? null : rows[hover];

  return <div className="chart" ref={wrapper}>
    <ul className="legend" aria-label="Légende">
      {series.map(s => <li key={s.label}><span className="key-box" style={{ background: s.color }} />{s.label}</li>)}
      {strip && <li><span className="key-box strip-cell" />{strip.label}</li>}
    </ul>
    <svg width={width} height={height} role="img" aria-label={ariaLabel}>
      {ticks.map(t => <g key={t}>
        <line className="grid" x1={MARGIN.left} x2={MARGIN.left + plotW} y1={y(t)} y2={y(t)} />
        <text className="tick" x={MARGIN.left - 6} y={y(t)} dy="0.32em" textAnchor="end">{t}</text>
      </g>)}
      {rows.map(column)}
      {rows.map((r, i) => i % labelEvery === 0 || i === rows.length - 1
        ? <text key={day(r)} className="tick" x={cx(i)} y={height - 10} textAnchor="middle">{shortDay(day(r))}</text>
        : null)}
      {strip && <text className="tick" x={MARGIN.left - 6} y={stripY + STRIP / 2} dy="0.32em" textAnchor="end">{strip.mark}</text>}
      <rect x={MARGIN.left} y={MARGIN.top} width={plotW} height={height - MARGIN.top - 20} fill="transparent"
            onPointerMove={onPointer} onPointerLeave={() => setHover(null)} />
    </svg>
    {current && hover != null && <div className="tooltip" style={{ left: Math.min(cx(hover) + 14, width - 230) }}>
      <div className="tooltip-title">{day(current)}</div>
      {tooltip(current)}
    </div>}
    <details className="table-view">
      <summary>Voir le tableau</summary>
      <div className="scroll"><table>
        <thead><tr><th>Jour</th>{table.head.map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{rows.map(r => <tr key={day(r)}><td>{day(r)}</td>
          {table.cells(r).map((cell, k) => <td key={k} className="num">{cell}</td>)}</tr>)}</tbody>
      </table></div>
    </details>
  </div>;
}

/** One tooltip line: an optional color key, a bold value and its label. */
export function TipRow({ color, value, label }: { color?: string; value: ReactNode; label: string }) {
  return <div className="tooltip-row">
    {color && <span className="key-box" style={{ background: color }} />}
    <strong>{value}</strong><span>{label}</span>
  </div>;
}
