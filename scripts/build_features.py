import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


SQL = text("create table features.vessel_recent_features as select mmsi, avg(sog_knots) avg_speed_15m, max(sog_knots) max_speed_15m, count(*) positions_15m, min(observed_at) first_seen, max(observed_at) last_seen from serving.vessel_position_events where observed_at >= now() - interval '15 minutes' group by mmsi")


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--database-url', required=True)
    args = parser.parse_args()
    engine = create_async_engine(args.database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text('create schema if not exists features'))
            await conn.execute(text('drop table if exists features.vessel_recent_features'))
            await conn.execute(text("create table features.vessel_recent_features as select mmsi, avg(sog_knots) avg_speed_15m, max(sog_knots) max_speed_15m, count(*) positions_15m, min(observed_at) first_seen, max(observed_at) last_seen from serving.vessel_position_events where observed_at >= now() - interval '15 minutes' group by mmsi"))
        print('features.vessel_recent_features refreshed')
        return 0
    finally:
        await engine.dispose()


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
