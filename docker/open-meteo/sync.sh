#!/usr/bin/env bash
# Fills the self-hosted Open-Meteo server (service open-meteo) from the Open-Meteo open-data
# bucket, for the DMA weather enrichment only: the models and variables the public API answers
# with (ERA5 for /v1/archive, MeteoFrance waves and currents for the marine best match), over the
# Danish waters. Then checks for new files every OPEN_METEO_REPEAT_MINUTES.
#
# The elevation model is fetched by latitude band: the server needs it to pick the grid cell and
# correct the temperature exactly as the public API does, and `sync copernicus_dem90` would pull
# the whole world (10 GB).
set -euo pipefail

BBOX="${OPEN_METEO_BBOX:-52,1.5,60.5,18.5}" # lat_min,lon_min,lat_max,lon_max: DMA bbox + 1 degree
PAST_DAYS="${OPEN_METEO_PAST_DAYS:-760}"     # back to the start of the backfill (2025-01-01)
REPEAT_MINUTES="${OPEN_METEO_REPEAT_MINUTES:-360}"
BUCKET=https://openmeteo.s3.amazonaws.com/data

MODELS=copernicus_era5,meteofrance_wave,meteofrance_currents
# Stored names: the API derives wind speed/direction from u/v and the current velocity/direction
# from ocean_u/ocean_v.
VARIABLES=wind_u_component_10m,wind_v_component_10m,wind_gusts_10m,pressure_msl,temperature_2m
VARIABLES+=,wave_height,wave_direction,wave_period,swell_wave_height,ocean_u_current,ocean_v_current

IFS=, read -r lat_min _ lat_max _ <<<"$BBOX"
dem=/app/data/copernicus_dem90/static
mkdir -p "$dem"
for lat in $(seq "${lat_min%.*}" "${lat_max%.*}"); do
  if [ ! -s "$dem/lat_$lat.om" ]; then
    echo "elevation model: lat_$lat.om"
    curl -fsS --retry 5 -o "$dem/lat_$lat.om.part" "$BUCKET/copernicus_dem90/static/lat_$lat.om"
    mv "$dem/lat_$lat.om.part" "$dem/lat_$lat.om"
  fi
done

exec ./openmeteo-api sync "$MODELS" "$VARIABLES" \
  --past-days "$PAST_DAYS" --bounding-box "$BBOX" --repeat-interval "$REPEAT_MINUTES"
