CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS serving;
CREATE SCHEMA IF NOT EXISTS raw;

CREATE TABLE IF NOT EXISTS serving.vessel_position_events (
    event_id uuid PRIMARY KEY,
    mmsi bigint NOT NULL,
    observed_at timestamptz NOT NULL,
    ingested_at timestamptz NOT NULL,
    latitude double precision NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude double precision NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    sog_knots double precision,
    cog_deg double precision,
    heading_deg integer,
    source varchar(80) NOT NULL,
    payload jsonb NOT NULL,
    zone_id varchar(80)
);
CREATE INDEX IF NOT EXISTS idx_position_events_mmsi_time ON serving.vessel_position_events(mmsi, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_position_events_time ON serving.vessel_position_events(observed_at DESC);

CREATE TABLE IF NOT EXISTS serving.vessel_current (
    mmsi bigint PRIMARY KEY,
    imo bigint,
    vessel_name varchar(120),
    latitude double precision NOT NULL,
    longitude double precision NOT NULL,
    sog_knots double precision,
    cog_deg double precision,
    heading_deg integer,
    vessel_type integer,
    destination varchar(120),
    eta timestamptz,
    observed_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    position geometry(Point, 4326) NOT NULL,
    zone_id varchar(80)
);
CREATE INDEX IF NOT EXISTS idx_vessel_current_position ON serving.vessel_current USING gist(position);
CREATE INDEX IF NOT EXISTS idx_vessel_current_observed ON serving.vessel_current(observed_at DESC);
