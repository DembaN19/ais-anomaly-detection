import { useCallback, useEffect, useState } from 'react';
import { fmtCount, fmtPercent } from '../analytics/format';
import { GoldMlUnavailable, getGoldMl, type GoldMlData } from './api';
import { ListCards, ModelGuide, StatusStrip, TrendTile } from './components/Overview';
import { StackedColumns, TipRow, type ColumnSeries } from './components/StackedColumns';
import { VesselDrawer } from './components/VesselDrawer';
import { VesselList } from './components/VesselList';
import { alertVessels, listCards, weatherShare } from './overview';
import { VESSEL_CATEGORIES, VESSEL_ORDERS, type CategoryCounts, type KpiDaily, type VesselCategory, type VesselOrder } from './types';

const PERIODS = [7, 30, 90];

// Vessels in alert per day: those with an hour the weather does not explain sit on the baseline.
const ALERT_SERIES: [ColumnSeries, ColumnSeries] = [
  { label: 'Au moins une alerte hors météo', color: 'var(--series-1)' },
  { label: 'Alertes toutes expliquées par la météo', color: 'var(--series-2)' },
];

type Props = { onSelectVessel: (mmsi: number) => void };

/**
 * Gold ML tab (DMA history, Danish waters): every dimension in its own column. A high score
 * means "unusual", a match keeps its nature and review status; nothing says "illicit".
 */
export function MlView({ onSelectVessel }: Props) {
  const [order, setOrder] = useState<VesselOrder>('unexplained');
  const [days, setDays] = useState(30);
  const [category, setCategory] = useState<VesselCategory>('behaviour');
  const [data, setData] = useState<GoldMlData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const close = useCallback(() => setSelected(null), []);

  const load = useCallback(() => {
    getGoldMl(order, days, category)
      .then(result => { setData(result); setError(null); })
      .catch(err => setError(err instanceof GoldMlUnavailable ? err.message : `Erreur de chargement : ${err.message}`));
  }, [order, days, category]);

  useEffect(() => { load(); }, [load]);

  return <section className="analytics ml">
    <div className="ml-hero">
      <div>
        <span className="eyebrow">Gold ML · historique DMA, eaux danoises</span>
        <h1>Détection d'anomalies</h1>
        <p className="lede">Des signaux indépendants à croiser, jamais un verdict : un score élevé veut dire « inhabituel », pas « illicite ».</p>
      </div>
      <div className="filters" role="group" aria-label="Période">
        {PERIODS.map(p => <button key={p} className={p === days ? 'chip active' : 'chip'} onClick={() => setDays(p)}>{p} jours</button>)}
      </div>
    </div>

    {error && <div className="notice" role="status">{error}</div>}
    {!data && !error && <p className="empty">Chargement du Gold ML…</p>}

    {data && <>
      <StatusStrip status={data.status} />
      <Headline daily={data.daily} days={days} />

      <div className="dashboard">
        <article className="panel-card wide">
          <div className="card-head">
            <div><h2>Navires en alerte ML par jour</h2>
              <p className="sub">Forêt ou séquence, sur les navires notés · la part que la météo explique reste visible</p></div>
          </div>
          <StackedColumns
            rows={data.daily} day={d => d.day} series={ALERT_SERIES} values={alertVessels} height={240}
            ariaLabel="Navires en alerte ML par jour, avec ou sans alerte hors météo"
            empty="Aucun indicateur sur la période."
            tooltip={d => <DayTooltip d={d} />}
            table={{
              head: ['Observés', 'Notés', 'Alerte ML', 'hors météo', 'Coupures', 'STS gardés', 'STS exclus', 'Identité', 'Sauts'],
              cells: d => [d.vessels_observed, d.vessels_scored, d.vessels_with_ml_alert, d.vessels_with_unexplained_ml_alert ?? '—',
                d.dark_events, d.sts_candidates_kept, d.sts_candidates_excluded, d.identity_events, d.vessels_with_position_jump],
            }}
          />
        </article>

        <ModelGuide />

        <article className="panel-card wide">
          <div className="card-head">
            <div><h2>Navires à regarder</h2>
              <p className="sub">Une colonne par dimension · cliquer une ligne pour ouvrir les preuves</p></div>
            <label className="sort">Trier par
              <select value={order} onChange={e => setOrder(e.target.value as VesselOrder)}>
                {Object.entries(VESSEL_ORDERS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </label>
          </div>
          <CategoryTabs value={category} counts={data.counts} onChange={c => { setCategory(c); setSelected(null); }} />
          <p className="sub category-hint">{CATEGORY_HINTS[category]}</p>
          <div className="scroll tall"><VesselList rows={data.vessels} selected={selected} onOpen={setSelected} /></div>
        </article>

        <article className="panel-card wide">
          <h2>Correspondances avec les listes</h2>
          <p className="sub">Par nature, jamais additionnées : une sanction n'est ni un signalement tiers ni une détention. Toutes restent à revoir par un humain.</p>
          <ListCards cards={listCards(data.sanctions)} />
        </article>
      </div>
    </>}

    {selected !== null && <VesselDrawer mmsi={selected} onClose={close} onShowOnMap={onSelectVessel} />}
  </section>;
}

/** Four headline numbers of the last day, each with its trend over the period. */
function Headline({ daily, days }: { daily: KpiDaily[]; days: number }) {
  const latest = daily[daily.length - 1];
  if (!latest) return null;
  const weather = weatherShare(daily);
  const unexplained = latest.vessels_with_unexplained_ml_alert ?? latest.vessels_with_ml_alert;
  const share = (n: number | null | undefined, d: number) => (n == null || !d ? null : n / d);
  return <div className="trend-row">
    <TrendTile label={`Navires observés · ${latest.day}`} value={fmtCount(latest.vessels_observed)}
               hint={`${fmtCount(latest.vessels_scored)} notés par les modèles`}
               trend={daily.map(d => d.vessels_observed)} trendLabel={`Navires observés sur ${days} jours`} />
    <TrendTile label="En alerte ML hors météo" value={fmtPercent(share(unexplained, latest.vessels_scored))}
               hint={`${fmtCount(unexplained)} sur ${fmtCount(latest.vessels_scored)} navires notés`}
               trend={daily.map(d => share(d.vessels_with_unexplained_ml_alert ?? d.vessels_with_ml_alert, d.vessels_scored))}
               trendLabel={`Part en alerte hors météo sur ${days} jours`} />
    <TrendTile label="Heures d'alerte expliquées par la météo" value={fmtPercent(weather?.share ?? null)}
               hint={weather ? `${fmtCount(weather.explained)} h sur ${fmtCount(weather.total)} h · ${days} jours` : 'contexte météo absent'}
               trend={daily.map(d => share(d.ml_alert_hours_weather_explained, d.ml_alert_hours ?? 0))}
               trendLabel={`Part expliquée par la météo sur ${days} jours`} />
    <TrendTile label="Avec coupure AIS" value={fmtPercent(latest.share_with_dark_event)}
               hint={`${fmtCount(latest.vessels_with_dark_event)} sur ${fmtCount(latest.vessels_observed)} · couverture possible`}
               trend={daily.map(d => d.share_with_dark_event)} trendLabel={`Part avec coupure AIS sur ${days} jours`} />
  </div>;
}

function DayTooltip({ d }: { d: KpiDaily }) {
  const [unexplained, weatherOnly] = alertVessels(d);
  return <>
    <TipRow color={ALERT_SERIES[0].color} value={fmtCount(unexplained)} label="hors météo" />
    <TipRow color={ALERT_SERIES[1].color} value={fmtCount(weatherOnly)} label="expliqués par la météo" />
    <div className="tooltip-sep" />
    <TipRow value={fmtCount(d.vessels_scored)} label="navires notés" />
    <TipRow value={fmtCount(d.dark_events)} label="coupures AIS" />
    <TipRow value={fmtCount(d.sts_candidates_kept)} label="rencontres STS gardées" />
    <TipRow value={fmtCount(d.identity_events)} label="changements d'identité" />
  </>;
}

const CATEGORY_HINTS: Record<VesselCategory, string> = {
  behaviour: 'Alertes portées par le comportement du navire : vitesse, cap, coupures, trajectoire.',
  ais_quality: "Alertes portées par la qualité des messages AIS (messages invalides en continu) : un émetteur ou une saisie à corriger, pas un comportement.",
};

/** Behaviour / AIS data quality switch, each with its count of flagged vessels. */
function CategoryTabs({ value, counts, onChange }: { value: VesselCategory; counts: CategoryCounts; onChange: (c: VesselCategory) => void }) {
  return <div className="segmented" role="tablist" aria-label="Catégorie d'alerte">
    {(Object.keys(VESSEL_CATEGORIES) as VesselCategory[]).map(key =>
      <button key={key} role="tab" aria-selected={key === value} className={key === value ? 'seg-tab active' : 'seg-tab'} onClick={() => onChange(key)}>
        {VESSEL_CATEGORIES[key]}{counts[key] != null && <span className="count">{fmtCount(counts[key])}</span>}
      </button>)}
  </div>;
}
