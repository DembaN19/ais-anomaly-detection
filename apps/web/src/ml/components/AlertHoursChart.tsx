import { fmtCount, fmtDecimal } from '../../analytics/format';
import type { AlertDay } from '../api';
import { StackedColumns, TipRow, type ColumnSeries } from './StackedColumns';

// Segment order is fixed: unexplained (series 1) sits on the baseline, weather (series 2) above.
const SERIES: [ColumnSeries, ColumnSeries] = [
  { label: 'Non expliquées', color: 'var(--series-1)' },
  { label: 'Expliquées par la météo', color: 'var(--series-2)' },
];

/**
 * Alert hours per day of one vessel (forest + sequence), stacked as unexplained and explained by
 * rough weather, with the day's rough-weather hours as a one-hue strip under each column.
 */
export function AlertHoursChart({ days }: { days: AlertDay[] }) {
  return <StackedColumns
    rows={days} day={d => d.day} series={SERIES} values={d => [d.unexplained, d.weather]}
    strip={{ label: 'Heures de gros temps (plus foncé = plus longtemps)', mark: '☁︎', intensity: d => d.roughHours == null ? null : d.roughHours / 24 }}
    ariaLabel="Heures d'alerte par jour, expliquées ou non par la météo"
    empty="Aucun score sur la période (pas de modèle épinglé ou navire absent)."
    tooltip={d => <>
      <TipRow color={SERIES[0].color} value={`${fmtCount(d.unexplained)} h`} label="non expliquées" />
      <TipRow color={SERIES[1].color} value={`${fmtCount(d.weather)} h`} label="expliquées par la météo" />
      <div className="tooltip-sep" />
      <TipRow value={`${fmtCount(d.forest)} h`} label="Isolation Forest" />
      <TipRow value={`${fmtCount(d.sequence)} h`} label="modèle de séquence" />
      <div className="tooltip-sep" />
      <TipRow value={d.roughHours == null ? '—' : `${fmtCount(d.roughHours)} h`} label="de gros temps" />
      <TipRow value={fmtDecimal(d.gusts)} label="m/s rafales max" />
      <TipRow value={fmtDecimal(d.waves)} label="m vagues max" />
    </>}
    table={{
      head: ['Non expliquées (h)', 'Météo (h)', 'Forêt (h)', 'Séquence (h)', 'Gros temps (h)', 'Rafales max (m/s)', 'Vagues max (m)'],
      cells: d => [d.unexplained, d.weather, d.forest, d.sequence, d.roughHours ?? '—', fmtDecimal(d.gusts), fmtDecimal(d.waves)],
    }}
  />;
}
